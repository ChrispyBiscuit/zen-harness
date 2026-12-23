"""Jobs from a parent to a child, for real except for the model: two Zazen servers in their own processes, a stub engine, and a
link between them that this script can cut. Nothing may be lost, and nothing may start twice.
Three parts, side by side; `machine_jobs_e2e.py 1` runs one."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # backend/
TMP = tempfile.mkdtemp(prefix="zen_jobs_")
PART = sys.argv[1] if len(sys.argv) > 1 else ""
if not PART:
    both = [subprocess.Popen([sys.executable, os.path.abspath(__file__), p]) for p in ("1", "2", "3")]
    bad = [p.wait() for p in both]
    shutil.rmtree(TMP, ignore_errors=True)
    print("ALL OK" if not any(bad) else "FAILED")
    sys.exit(any(bad))
BASE = int(os.environ.get("ZH_JOBS_TEST_PORT") or 8770) + 10 * int(PART)
CHILD, LINK = BASE + 5, BASE + 6
STARTS = os.path.join(TMP, "starts.txt")
PROCS = {}
STUB = r'''
import os, time, agentic, agent_tools as at, machines
machines.Beacon._hear = lambda *a: None                     # only the address it was paired at: the link we can cut
class Stub:
    def __init__(self, cfg, emit, conv_id="", title="", host=None, subagent=False):
        self.cfg, self.emit, self.conv_id, self.host, self.extra = cfg, emit, conv_id, host, []
        ws = os.path.join(os.environ["LWS_DATA_DIR"], "ws", conv_id)
        os.makedirs(ws, exist_ok=True)
        self.ctx = type("Ctx", (), {"emit": emit, "workspace": ws})()
        self.reg, self.mcp, self.session_ok, self.history, self.summary = None, None, set(), [], ""
    def prepare(self): self.reg = object()
    def import_state(self, st): pass
    def export_state(self): return {"workspace": self.ctx.workspace}
    def close(self): pass
    def notify(self, text): pass
    def interject(self, text): self.extra.append(text)
    def run(self, text, images=None):
        open(os.environ["STARTS"], "a").write(text.split()[0] + "\n")
        out = []
        if "WRITE" in text:
            args = {"command": "Set-Content out.txt hi"}
            self.emit("tool_call", id="call_1", name="powershell", kind=at.EXEC, desc="write a file")
            dec = REAL._decision(self, {"kind": at.EXEC}, "powershell", args)
            if dec == "ask":
                rule = at.suggest_rule("powershell", args)
                dec = self.ask({"id": "call_1", "name": "powershell", "kind": at.EXEC, "desc": "write a file", "warnings": [],
                                "rule": rule, "rule_label": at.rule_label(rule)})
            self.emit("tool_result", id="call_1", text=dec, ok=dec != "deny")
            out.append("[write:%s]" % dec.split(":")[0])
        if "READ" in text:
            out.append("[read:%s images:%d]" % ("pelican" in text, len(images or [])))
        if "MAKE" in text:
            open(os.path.join(self.ctx.workspace, "made.txt"), "w").write("made there")
            open(os.path.join(self.ctx.workspace, "page.html"), "w").write("<script>1</script>")
            try:
                os.symlink(os.path.join(os.environ["LWS_DATA_DIR"], "settings.json"), os.path.join(self.ctx.workspace, "link.txt"))
            except OSError:
                pass                                          # Windows without the right to make links
        if "FILEOVER" in text:
            src = os.path.join(self.ctx.workspace, "in.txt")
            open(src, "w").write("pelican")
            free = self.host.helpers()
            i = self.host.delegate("READ MAKE COUNT 30 ", "far", "", self.conv_id, machine="auto", prefer="large", files=[src])
            time.sleep(0.8)
            assert len(free) == 1 and free[0].startswith("worker: ") and self.host.helpers() == [], (free, self.host.helpers())
            r = self.host.wait(i["id"], 30)
            far = [x for x in r["result"].splitlines() if x.endswith("made.txt")][0]
            dest = os.path.join(self.ctx.workspace, "back.txt")
            self.host.fetch_task_file(i["id"], far, dest)
            out.append("[files:%s %s]" % ("read:True" in r["result"], open(dest).read()))
        if "HANDOVER" in text:
            i = self.host.delegate("WRITE far", "far", "", self.conv_id, machine="worker")
            r = self.host.wait(i["id"], 30)
            out.append("[far:%s %s]" % (r["status"], r["result"]))
        if "DELEGATE" in text:
            i = self.host.delegate("WRITE sub", "sub", "", self.conv_id)
            out.append("[sub:%s]" % self.host.wait(i["id"], 30)["result"])
        if out:
            self.emit("ans_delta", text=" ".join(out) + " ")
        n = int(text.split("COUNT")[1].split()[0]) if "COUNT" in text else 3
        for i in range(n):
            if self.should_stop():
                self.emit("answer_end", text="(stopped)")
                return
            self.emit("ans_delta", text="w%d " % i)
            time.sleep(0.05)
        out.append("".join("w%d " % i for i in range(n)) + "model=%s" % self.cfg.get("model") + "".join(" heard:" + x for x in self.extra))
        self.emit("answer_end", text=" ".join(out))
REAL, agentic.AgentEngine = agentic.AgentEngine, Stub
import web_backend as wb; wb.RESIDENT = True; wb.serve()
'''


def env(name, i):
    d = os.path.join(TMP, name)
    os.makedirs(os.path.join(d, "models"), exist_ok=True)
    return dict(os.environ, LWS_DATA_DIR=d, LWS_PORT=str(BASE + i), LWS_NO_SCHEDULER="1", LWS_NO_INDEXER="1", LWS_NO_TELEGRAM="1",
                LWS_NET_BIND="127.0.0.1", LWS_STARTUP_DIR=os.path.join(d, "Startup"), LWS_MODELS_DIR=os.path.join(d, "models"),
                PYTHONIOENCODING="utf-8", STARTS=STARTS)


def boot(name, i):
    PROCS[name] = subprocess.Popen([sys.executable, "-c", STUB], cwd=HERE, env=env(name, i), stderr=subprocess.STDOUT,
                                   stdout=open(os.path.join(TMP, name + ".log"), "ab"))


def http(i, path, body=None, want=200):
    req = urllib.request.Request(f"http://127.0.0.1:{BASE + i}{path}", method="GET" if body is None else "POST",
                                 data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            code, out = r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        code, out = e.code, json.loads(e.read())
    assert want is None or code == want, (path, code, out)
    return out


def until(what, fn, secs=30):
    end = time.time() + secs
    while time.time() < end:
        try:
            v = fn()
            if v:
                return v
        except OSError:
            pass
        time.sleep(0.1)
    raise AssertionError(f"waited {secs} s for: {what}")


class Link:
    """A TCP relay to the child. cut(): every connection drops and new ones are refused, like a pulled cable."""

    def __init__(self):
        self.on, self.socks, self.hang = True, [], False
        self.srv = socket.create_server(("127.0.0.1", LINK))
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            a, _ = self.srv.accept()
            if not self.on:
                a.close()
                continue
            try:
                b = socket.create_connection(("127.0.0.1", CHILD), 5)
            except OSError:
                a.close()
                continue
            self.socks += [a, b]
            for x, y in ((a, b), (b, a)):
                threading.Thread(target=self.pump, args=(x, y), daemon=True).start()

    def pump(self, x, y):
        try:
            while True:
                d = x.recv(65536)
                if not d:
                    break
                while self.hang:                           # packets vanish, the connection looks alive
                    time.sleep(0.1)
                y.sendall(d)
        except OSError:
            pass
        for s in (x, y):
            try:
                s.close()
            except OSError:
                pass

    def cut(self):
        self.on = False
        for s in self.socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.socks = []


def send(text, **k):
    return http(0, "/api/machines/send", {"machine": "worker", "text": text, **k})["conv_id"]


def conv(cid, i=0):
    return http(i, f"/api/conv/{cid}")


def answer(cid):
    return [m for m in conv(cid)["messages"] if m["role"] == "assistant" and m.get("content") and not m.get("kind")]


def ended(cid, secs=40):
    until("the end of the job", lambda: not conv(cid)["running"], secs)
    return answer(cid)[-1]["content"]


def card(cid):
    return until("an approval card", lambda: next((m["tool"] for m in conv(cid)["messages"] if (m.get("tool") or {}).get("awaiting")), None))


def starts(word):
    return open(STARTS).read().split().count(word) if os.path.exists(STARTS) else 0


def has(text, part):
    assert part in text, f"{part!r} is not in {text!r}"


def words(n):
    return "".join(f"w{i} " for i in range(n))


def ok(name):
    print(f"PASS {PART} {time.time() - T0:5.1f}s  {name}", flush=True)


T0, code_ = time.time(), 1
try:
    w = env("worker", 1)["LWS_DATA_DIR"]
    for f in ("Alpha-2B-Q4_K_M.gguf", "Beta-9B-Q4_K_M.gguf"):
        open(os.path.join(w, "models", f), "wb").write(b"x")
    json.dump({"agent": {"model": "alpha", "model_overrides": {"alpha": {"model_file": "Alpha-2B-Q4_K_M.gguf"},
                                                                 "beta": {"model_file": "Beta-9B-Q4_K_M.gguf"}}}},
              open(os.path.join(w, "settings.json"), "w"))
    boot("boss", 0)
    boot("worker", 1)
    for i in (0, 1):
        until("the server", lambda: http(i, "/v1/health"), 60)
    link = Link()
    http(1, "/api/machines/role", {"role": "child", "name": "worker", "port": CHILD})
    http(0, "/api/machines/role", {"role": "parent", "name": "boss"})
    http(0, "/api/machines/pair", {"machine": f"127.0.0.1:{LINK}", "code": http(1, "/api/machines/code", {})["code"]})

    if PART == "3":
        def put(name, data):
            path = os.path.join(TMP, name)
            open(path, "wb").write(data)
            return {"name": name, "path": path}

        def fetch(c, path, want=200):
            return http(0, "/api/machines/fetch", {"conv_id": c, "path": path}, want)

        png = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000" "1f15c4890000000d49444154789c6360606060000000050001a5f645400000000049454e44ae426082")
        c = send("READ MAKE", attachments=[put("note.txt", b"the word is pelican"), put("dot.png", png)])
        has(ended(c), "[read:True images:1]")
        far = conv(c)["machine"]["chat"]
        q = [m for m in conv(c)["messages"] if m["role"] == "user"][0]
        assert [a["name"] for a in q["attachments"]] == ["note.txt", "dot.png"] and q["content"] == "READ MAKE"
        http(0, "/api/send", {"conv_id": c, "text": "READ more", "mode": "agent", "attachments": [put("b.txt", b"pelican 2")]})
        has(ended(c), "[read:True images:0]")
        ok("files go with a job, and with a later message")

        rows = http(0, "/api/machines/files", {"conv_id": c})["files"]
        names = {os.path.basename(r["path"].replace("\\", "/")) for r in rows}
        assert {"made.txt", "page.html", "note.txt"} <= names and "settings.json" not in names, names
        made = next(r["path"] for r in rows if r["path"].endswith("made.txt"))
        for p in (made, "made.txt"):
            got = fetch(c, p)["path"]
            assert open(got).read() == "made there" and "from_machines" in got
        page = fetch(c, "page.html")["path"]
        with urllib.request.urlopen(f"http://127.0.0.1:{BASE}/api/file?raw=1&path=" + urllib.parse.quote(page)) as r:
            assert r.headers["Content-Security-Policy"] == "sandbox"
        ok("files the child made are listed and copied here")

        child = os.path.join(TMP, "worker")
        outside = os.path.join(TMP, "outside.txt")
        open(outside, "w").write("private")
        ws = os.path.dirname(made)
        for p in (outside, os.path.join(child, "settings.json"), os.path.join(child, "network", "state.json"), "../../settings.json",
                  "..\\..\\settings.json", ws + "/../../settings.json", ws, ".", "", "link.txt", "made.txt\0", "nothing.txt"):
            e = fetch(c, p, 400)["error"]
            assert "no such file" in e or "bad request" in e, (p, e)
        mine = http(1, "/api/send", {"text": "own MAKE", "mode": "agent"})["conv_id"]
        until("the child's own chat", lambda: not conv(mine, 1)["running"])
        attack = f"""
import asyncio, hashlib, json, machines, aiohttp
from machines import NET, NetError
async def main():
    child = machines.load()["children"][0]
    out = []
    async def go(s, host, port):
        async def req(method, path, data=None):
            async with s.request(method, f"https://{{host}}:{{port}}" + path, data=data) as r:
                out.append((method, path[:60], r.status, (await r.read())[:80].decode("utf-8", "replace")))
        h = hashlib.sha256(b"abc").hexdigest()
        j = "a" * 32
        await req("GET", "/node/chats/{mine}/files")
        await req("GET", "/node/chats/{mine}/file?path=made.txt")
        await req("PUT", f"/node/files/{{j}}/0?name=x&size=3&sha256={{h}}", b"abd")
        await req("PUT", f"/node/files/{{j}}/0?name=x&size=2&sha256={{h}}", b"abc")
        await req("PUT", f"/node/files/{{j}}/0?name=x&size=-1&sha256={{h}}", b"abc")
        await req("PUT", f"/node/files/{{j}}/0?name=x&size=999999999999&sha256={{h}}", b"abc")
        await req("PUT", f"/node/files/{{j}}/99?name=x&size=3&sha256={{h}}", b"abc")
        await req("PUT", f"/node/files/..%2f..%2fevil/0?name=x&size=3&sha256={{h}}", b"abc")
        await req("PUT", f"/node/files/{{j}}/0?name=x&size=3&sha256=../../x", b"abc")
        n = len(out)
        await req("PUT", f"/node/files/{{j}}/1?name=..%2f..%2f..%2fevil.txt&size=3&sha256={{h}}", b"abc")
        await req("PUT", f"/node/files/{{j}}/2?name=..%5c..%5cevil.txt&size=3&sha256={{h}}", b"abc")
        assert all(x[2] in (400, 404) for x in out[:n]) and all(x[2] == 200 for x in out[n:]), out
    await NET.each(child, go)
asyncio.run(main())
"""
        r = subprocess.run([sys.executable, "-c", attack], cwd=HERE, env=env("boss", 0), capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
        inbox = os.path.join(child, "network", "inbox", "a" * 32)
        left = sorted(os.path.relpath(os.path.join(d, f), inbox) for d, _x, fs in os.walk(inbox) for f in fs)
        assert len(left) == 2 and all("evil.txt" in f for f in left), left
        assert not [f for d, _x, fs in os.walk(TMP) for f in fs if "evil" in f and "inbox" not in d]
        ok("nothing else on the child can be read, nor written outside its inbox")

        big = put("big.bin", os.urandom(1 << 20) * 60)
        threading.Timer(0.4, link.cut).start()
        c = send("bigjob", attachments=[big])
        time.sleep(3)
        cut_in_time = not starts("bigjob")
        link.on = True
        has(ended(c, 60), "w0")
        far = conv(conv(c)["machine"]["chat"], 1)["messages"][0]["attachments"][0]["path"]
        assert open(far, "rb").read() == open(big["path"], "rb").read() and starts("bigjob") == 1
        ok(f"a large file over a broken link arrives whole{'' if cut_in_time else ' (sent before the cut)'}")

        c = http(0, "/api/machines/send", {"machine": "auto", "text": "autojob"})
        assert c["machine"] == "worker" and "worker" in c["why"]
        ended(c["conv_id"])
        assert "no paired machine has a model like" in http(0, "/api/machines/send", {"machine": "auto", "text": "x", "model": "zzz"}, 400)["error"]
        c = http(0, "/api/send", {"text": "FILEOVER", "mode": "agent"})["conv_id"]
        has(ended(c), "[files:True made there]")
        ok("choosing a machine, and the agent sending and fetching files")

        cli = lambda *a: subprocess.run([sys.executable, "zazen_cli.py", *a], cwd=HERE, env=env("boss", 0), capture_output=True, text=True,
                                        encoding="utf-8", timeout=60)
        r = cli("machines", "send", "auto", "--json", "-f", put("cli.txt", b"pelican")["path"], "READ MAKE cli")
        d = json.loads(r.stdout.strip().splitlines()[-1])
        has(d["answer"], "read:True")
        has(cli("machines", "files", d["chat"]).stdout, "made.txt")
        r = cli("machines", "fetch", d["chat"], "made.txt", TMP)
        assert open(os.path.join(TMP, "made.txt")).read() == "made there", r.stderr
        assert cli("machines", "fetch", d["chat"], "nope.txt", TMP).returncode
        ok("the same from the terminal")
    if PART == "1":
        c = send("plain")
        assert ended(c) == words(3) + "model=alpha" and conv(c)["machine"]["name"] == "worker"
        assert not http(0, "/v1/health")["busy"]
        http(0, "/api/send", {"conv_id": c, "text": "again", "mode": "agent"})
        assert ended(c).startswith("w0") and len(answer(c)) == 2
        far = conv(c)["machine"]["chat"]
        assert [m["content"] for m in conv(far, 1)["messages"] if m["role"] == "user"] == ["plain", "again"]
        ok("a job, and a second message in the same chat on the child")

        c = send("modeljob", model="BET")
        assert "model=beta" in ended(c) and conv(c)["machine"]["ran"] == "beta"
        c = send("nomodel", model="gamma")
        assert "no single model here matches" in ended(c) and starts("nomodel") == 0
        ok("the job's model is used; an unknown one is refused with the list")

        c = send("allow WRITE")
        t = card(c)
        assert t["approval"].get("rule_label") is None and http(0, "/api/tasks") is not None
        http(0, "/api/approve", {"call_id": t["approval"]["call_id"], "decision": "once"})
        has(ended(c), "[write:once]")
        c = send("refuse WRITE")
        http(0, "/api/approve", {"call_id": card(c)["approval"]["call_id"], "decision": "deny"})
        has(ended(c), "[write:deny]")
        c = send("sub DELEGATE")
        http(0, "/api/approve", {"call_id": card(c)["approval"]["call_id"], "decision": "once"})
        has(ended(c), "[sub:[write:once]")
        c = send("there WRITE")                                  # someone at the child answers first: the card here closes
        card(c)
        http(1, "/api/approve", {"call_id": "call_1", "decision": "once"})
        has(ended(c), "[write:once]")
        assert "on worker" in http(0, "/api/revert", {"conv_id": c, "index": 1}, want=400)["error"]
        ok("approvals are answered at the parent (also a sub-task's), or at the child")

        # this side's agent hands a sub-task to the child: it is a normal sub-task, and its approval is asked here
        c = http(0, "/api/send", {"text": "HANDOVER", "mode": "agent"})["conv_id"]
        t = until("the sub-task", lambda: next((x for x in http(0, "/api/tasks")["tasks"] if x["status"] == "needs approval"), None))
        http(0, "/api/approve", {"call_id": card(t["conv_id"])["approval"]["call_id"], "decision": "once"})
        has(ended(c), "[far:done [write:once] w0")
        ok("the parent's agent delegates to the child")

        c = send("ro WRITE", read_only=True)
        has(ended(c), "[write:refuse]")
        http(1, "/api/machines/may", {"may": "read-only"})
        assert "[write:refuse]" in ended(send("ro2 WRITE"))
        http(1, "/api/machines/may", {"may": "trust"})
        assert "[write:auto]" in ended(send("trust WRITE"))
        http(1, "/api/machines/may", {"may": "ask"})
        ok("read-only and trust, set on the child")

        c = send("cutme COUNT120")
        until("some output", lambda: "w20 " in (answer(c) or [{"content": ""}])[-1]["content"])
        link.cut()
        until("the notice", lambda: "reconnecting" in conv(c)["status"])
        time.sleep(1.5)
        link.on = True
        assert ended(c) == words(120) + "model=alpha" and len(answer(c)) == 1 and starts("cutme") == 1
        ok("a cut link in the middle: nothing lost, nothing twice")

        c = send("say COUNT80")
        until("some output", lambda: answer(c))
        http(0, "/api/send", {"conv_id": c, "text": "hello", "mode": "agent"})
        assert ended(c).endswith("heard:hello")
        ok("a message to a running job")
    elif PART == "2":
        a = send("first COUNT60")
        until("some output", lambda: answer(a))
        b = send("second")
        until("the queue", lambda: "Waiting" in conv(b)["status"])
        http(0, "/api/stop", {"conv_id": b})
        assert ended(b) == "(stopped)" and starts("second") == 0
        http(0, "/api/stop", {"conv_id": a})
        assert "w59" not in ended(a)
        until("the child to be idle", lambda: not http(1, "/v1/health")["busy"], 5)
        ok("stop: one that waits and one that runs")

        # the parent restarts in the middle, while the job waits for an approval and then while it writes
        c = send("restart WRITE COUNT100")
        card(c)
        http(0, "/api/send", {"conv_id": c, "text": "note", "mode": "agent"})
        time.sleep(2)                                            # the chat is saved within 1.5 s
        PROCS["boss"].kill()
        PROCS["boss"].wait()
        boot("boss", 0)
        until("the parent", lambda: http(0, "/v1/health"), 60)
        http(0, "/api/approve", {"call_id": card(c)["approval"]["call_id"], "decision": "once"})
        last = ended(c)
        assert last == "[write:once] " + words(100) + "model=alpha heard:note" and len(answer(c)) == 1 and starts("restart") == 1, last
        assert sum(m.get("kind") == "tool" for m in conv(c)["messages"]) == 1
        ok("the parent restarts in the middle and picks the job up")

        # sent, but the answer never came back: the same job is asked for again and is not started twice
        link.hang = True
        c = send("ghost COUNT5")
        time.sleep(1)
        link.cut()
        link.hang = False
        time.sleep(1)
        link.on = True
        assert ended(c).startswith(words(5)) and starts("ghost") == 1
        ok("an answer that never came back: still started once")

        # Stop while the child can't be reached: it is stopped later
        c = send("orphan COUNT900")
        until("some output", lambda: answer(c))
        link.cut()
        http(0, "/api/stop", {"conv_id": c})
        assert "doesn't answer" in ended(c, 40) and http(1, "/v1/health")["busy"]
        link.on = True
        until("the late stop", lambda: not http(1, "/v1/health")["busy"], 20)
        ok("stop without a connection reaches the child later")

        # the child restarts in the middle: the job is over and says so
        c = send("crash COUNT900")
        until("some output", lambda: answer(c))
        PROCS["worker"].kill()
        PROCS["worker"].wait()
        boot("worker", 1)
        assert "restarted" in ended(c, 60) and starts("crash") == 1
        ok("the child restarts in the middle: the job says so and isn't repeated")

        until("the child", lambda: http(1, "/v1/health"), 60)
        c = send("bye COUNT900")
        until("some output", lambda: answer(c))
        http(1, "/api/machines/leave", {})
        until("the child's work to stop", lambda: not http(1, "/v1/health")["busy"], 15)
        last = ended(c)
        assert "w899" not in last
        assert "no longer paired" in ended(send("after"), 40) and starts("after") == 0
        ok("leaving the parent ends its work")
    code_ = 0
finally:
    for p in PROCS.values():
        p.kill()
        p.wait()
    if code_:
        for n in PROCS:
            print(f"--- {n}\n" + open(os.path.join(TMP, n + ".log"), encoding="utf-8", errors="replace").read()[-3500:])
    shutil.rmtree(TMP, ignore_errors=True)
sys.exit(code_)
