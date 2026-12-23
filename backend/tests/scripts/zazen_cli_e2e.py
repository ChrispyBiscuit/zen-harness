"""The `zazen` terminal client against the real backend (stub engine, spare port, throwaway data): streamed answer,
a tool that needs approval (denied when nobody can answer, allowed with --yes), --json, continuing a chat."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # backend/
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="zen_cli_")
PORT = int(os.environ.get("ZH_CLI_TEST_PORT") or 8779)
os.environ.update({"LWS_DATA_DIR": TMP, "LWS_PORT": str(PORT), "LWS_NO_TELEGRAM": "1", "LWS_NO_SCHEDULER": "1",
                   "LWS_NO_INDEXER": "1", "LWS_STARTUP_DIR": os.path.join(TMP, "Startup")})
with open(os.path.join(TMP, "settings.json"), "w", encoding="utf-8") as f:
    json.dump({"agent": {"backend": "llama", "model": "stub"}, "headless": {"port": PORT},
               "ui": {"notifications": False}}, f)

sys.stdout.reconfigure(encoding="utf-8")
import agentic  # noqa: E402


class Stub:
    def __init__(self, cfg, emit, **k):
        self.cfg, self.emit, self.reg = cfg, emit, None
        self.ctx = type("Ctx", (), {"emit": emit})()
        self.mcp, self.session_ok, self.history, self.summary = None, set(), [], ""
        self.should_stop, self.ask = (lambda: False), (lambda req: "deny")

    def prepare(self): self.reg = object()
    def import_state(self, st): pass
    def export_state(self): return {"stub": True}
    def close(self): pass
    def interject(self, text): pass
    def notify(self, text): pass

    def run(self, text, images=None):
        if "WRITE" in text:
            cid = f"call_{time.time_ns()}"
            self.emit("tool_call", id=cid, name="powershell", kind="exec", desc="touch out.txt",
                      display={"type": "terminal", "command": "touch out.txt", "output": ""})
            req = {"id": cid, "name": "powershell", "kind": "exec", "desc": "touch out.txt", "warnings": [],
                   "rule": {"tool": "powershell", "pattern": "touch *"}, "rule_label": "touch *"}
            got = self.ask(req)
            self.emit("tool_result", id=cid, text=f"decision {got}", ok=got != "deny")
            text += f" [{got}]"
        if "SLOW" in text:
            time.sleep(5)
        for w in ("Let me ", "think.\n", "Step two."):
            self.emit("think_delta", text=w)
            time.sleep(0.05)
        for w in ("Done ", "with ", "it. "):
            self.emit("ans_delta", text=w)
            time.sleep(0.05)
        self.emit("answer_end", text=f"Done with it. Answer to: {text}")


agentic.AgentEngine = Stub
import web_backend as wb  # noqa: E402

ready = threading.Event()
threading.Thread(target=lambda: wb.serve(PORT, ready.set), daemon=True).start()
assert ready.wait(60), "the server did not start"


def zazen(*args, stdin="", want=0):
    r = subprocess.run([sys.executable, os.path.join(HERE, "zazen_cli.py"), *args], input=stdin, capture_output=True,
                       text=True, encoding="utf-8", timeout=60, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    print(f"$ zazen {' '.join(args)}  -> {r.returncode}\n{r.stdout}{r.stderr}")
    assert want is None or r.returncode == want, (args, r.returncode, want)
    return r


code = 1
try:
    r = zazen("run", "hello")
    assert r.returncode == 0 and "Answer to: hello" in r.stdout, r
    assert r.stdout.count("Answer to: hello") == 1
    assert r.stdout.count("Thinking\n  Let me think.\n  Step two.\n") == 1, r.stdout          # before the answer, indented
    assert r.stdout.index("Step two.") < r.stdout.index("Answer to: hello")
    assert "Step two" not in zazen("run", "--no-thinking", "hello").stdout + zazen("run", "-q", "hello").stdout
    r = zazen("run", "WRITE", "one", want=4)
    assert "Denied" in r.stdout and "[deny]" in r.stdout
    r = zazen("run", "--yes", "--json", "WRITE two")
    b = json.loads(r.stdout)
    assert b["ok"] and "[once]" in b["answer"], b
    r = zazen("run", "--chat", b["chat"], "-", stdin="third")
    assert "Answer to: third" in r.stdout and "WRITE two" not in r.stdout
    assert b["chat"] in zazen("chats").stdout
    assert zazen("run", "--chat", "nope", "x", want=1)
    assert zazen("status").returncode == 0
    assert len(zazen("token").stdout.strip()) > 20
    assert TMP in zazen("folders", "add", TMP).stdout and TMP not in zazen("folders", "remove", TMP).stdout
    # --- the managed things: every list as text and JSON, then one round trip each
    for noun in ("chats", "tasks", "schedule", "memory", "playbooks", "models", "folders", "config"):
        zazen(noun)
        json.loads(zazen(noun, "list", "--json").stdout)
    assert json.loads(zazen("status", "--json").stdout)["running"] is True
    cid = b["chat"]
    zazen("chats", "rename", cid[:12], "Renamed chat")
    assert "Renamed chat" in zazen("chats", "-s", "renamed").stdout and "third" in zazen("chats", "show", "renamed chat").stdout
    out = os.path.join(TMP, "out.zip")
    zazen("chats", "export", cid, "-o", out)
    assert os.path.getsize(out) > 100
    zazen("chats", "undo", cid, "--yes", want=1)                      # nothing changed any file
    zazen("chats", "delete", cid, want=2)                             # nobody to ask: needs --yes
    zazen("chats", "delete", cid, "--yes")
    assert cid not in zazen("chats").stdout
    zazen("config", "set", "agent.top_k", "33")
    assert zazen("config", "get", "agent.top_k").stdout.strip() == "33"
    zazen("config", "set", "agent.batch_execution.max_operations", "5")
    assert zazen("config", "get", "agent.batch_execution.max_parallel_reads").stdout.strip() == "4"   # its neighbours stay
    zazen("config", "set", "agent.top_k", "many", want=2)
    assert "agent.top_k" in zazen("config", "get", "agent.topk", want=1).stderr
    token = zazen("token").stdout.strip()
    assert token not in zazen("config", "list", "--json").stdout
    sid = zazen("schedule", "add", "daily 07:00", "look around", "--name", "Morning").stdout.split()[0]
    zazen("schedule", "pause", "morning")
    assert "paused" in zazen("schedule").stdout
    zazen("schedule", "delete", sid, "--yes")
    zazen("schedule", "add", "whenever", "x", want=1)
    note = os.path.join(TMP, "note.txt")
    open(note, "w").write("the attached words")
    assert zazen("run", "-q", "-f", note, "read it").stdout.count("Answer to") == 1
    zazen("run", "-f", os.path.join(TMP, "missing"), "x", want=2)
    # a task that waits for an approval can be answered from another terminal
    p = subprocess.Popen([sys.executable, "-c", "import sys, json, urllib.request as u; u.urlopen(u.Request("
                          "'http://127.0.0.1:%d/api/send' % int(sys.argv[1]), json.dumps({'text': 'WRITE wait', 'mode': 'agent'})"
                          ".encode(), {'Content-Type': 'application/json'})).read()", str(PORT)])
    p.wait(20)
    time.sleep(1)
    t = next(x for x in json.loads(zazen("tasks", "--json").stdout) if x["status"] == "needs approval")
    assert "Allowed" in zazen("tasks", "approve", t["id"], "--yes").stdout
    time.sleep(2)
    assert "[once]" in zazen("chats", "show", t["conv_id"]).stdout
    zazen("nonsense", want=2)
    assert "zazen models install" in zazen("help", "models", "install").stdout
    if os.name == "nt":
        os.environ["ZAZEN_SHIM_DIR"] = TMP
        zazen("path", "on")
        r = subprocess.run([os.path.join(TMP, "zazen.cmd"), "path"], capture_output=True, text=True, timeout=60) \
            if os.path.exists(os.path.join(HERE, "venv")) else None
        assert r is None or r.stdout.startswith("on:"), r
        zazen("path", "off")
        assert not os.path.exists(os.path.join(TMP, "zazen.cmd"))
    if os.name != "nt":                      # its terminal goes away: the task is stopped, not left waiting
        import signal
        stops, real = [], wb.HOST.stop
        wb.HOST.stop = lambda cid: (stops.append(cid), real(cid))[1]
        for sig in (signal.SIGTERM, signal.SIGHUP):
            p = subprocess.Popen([sys.executable, os.path.join(HERE, "zazen_cli.py"), "run", "SLOW"],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            time.sleep(3)
            p.send_signal(sig)
            out = p.communicate(timeout=20)[0]
            assert "Stopped." in out and p.returncode == 130, out
        assert len(stops) == 2, stops
    print("ALL OK")
    code = 0
except BaseException:
    import traceback
    traceback.print_exc()
finally:
    sys.stdout.flush()
    sys.stderr.flush()
    shutil.rmtree(TMP, ignore_errors=True)
    os._exit(code)
