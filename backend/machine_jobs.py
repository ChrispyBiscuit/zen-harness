"""Work sent from a parent to a paired child (plans/harness-network.md, phase 2). machines.py decides who may talk to whom;
this file is what they talk about.

  child    a job is an ordinary API run (harness_api: one at a time, queued) with its own chat on the child. The parent
           reads the run's events by number, so a broken connection is picked up where it stopped
  parent   a job is an ordinary chat here whose turn happens on the child: its events go through the same ConvWriter, so the
           transcript, approvals, Stop and `zazen` work as for a local chat

A job's id is made by the parent and written down on both sides before anything starts: asking twice never starts it twice.
"""
import asyncio
import json
import os
import re
import threading
import time
import uuid

import aiohttp
from aiohttp import web

import machine_files
import machines
from machines import NetError, Unreachable, clean_text, log

MAY = ("ask", "read-only", "trust")                        # what a parent may do on this child (set on the child)
MINUTES = 120                                              # a job's time limit unless the parent gives one
BEAT, DEAD = 4, 14                                         # seconds: the child's sign of life, and when we stop waiting for it
KEEP = 200
FINAL = ("done", "failed", "stopped", "cancelled")
# the events a child may write into a chat here; anything else is dropped
KINDS = {"status", "stats", "context", "ans_delta", "think_delta", "think_end", "think_retro", "think_unretro", "workers", "answer_retract",
         "factcheck", "playbook", "title", "interpretation", "plan_start", "plan_delta", "plan_end", "tool_draft",
         "tool_draft_delta", "tool_draft_end", "tool_call", "tool_output", "tool_result", "compacted", "files_changed",
         "turn_stats", "images", "answer_end", "failed"}


# ============================================================================ on the child
_jobs = None                                               # guarded by harness_api.LOCK, the run queue's own lock


def _path():
    return os.path.join(machines._dir(), "jobs.json")


def _load():
    """{job id: record}. What was unfinished when Zazen last stopped is over: say so instead of waiting for it."""
    global _jobs
    if _jobs is None:
        try:
            with open(_path(), encoding="utf-8") as f:
                _jobs = json.load(f)
        except (OSError, ValueError):
            _jobs = {}
        for j in _jobs.values():
            if j["status"] not in FINAL:
                j.update(status="failed", error="Zazen restarted on that machine while it was working on this")
    return _jobs


def _save():
    for k in list(_jobs)[:-KEEP]:
        if _jobs[k]["status"] in FINAL:
            del _jobs[k]
    machines._write(_path(), json.dumps(_jobs).encode())


def _api():
    import harness_api
    return harness_api


def pick_model(name):
    """The exact name of the model asked for: its name, its file name, or a part that fits only one."""
    names = [m["name"] for m in machines.own_models()]
    n = str(name).strip().lower()
    for fit in (lambda x: x.lower() == n, lambda x: os.path.basename(x).lower() == n, lambda x: n in os.path.basename(x).lower()):
        hits = [x for x in names if fit(x)]
        if len(hits) == 1:
            return hits[0]
    raise NetError(f"no single model here matches '{clean_text(name)[:60]}'. It has: "
                   + (", ".join(os.path.basename(x) for x in names) or "none"))


def accept(b, parent):
    """Start a job, or answer about the one that already has this id."""
    import web_backend as wb
    api, jid = _api(), str(b.get("job"))
    if not re.fullmatch(r"[0-9a-f]{32}", jid):
        raise NetError("bad request")
    with _api().LOCK:
        j = _load().get(jid)
        if j:
            if j["run"] or j["status"] in FINAL:           # sent again because our answer was lost
                machine_files.drop(jid)
            return {k: j[k] for k in ("status", "chat", "model")}
        text = b.get("text")
        if not isinstance(text, str) or not text.strip():
            raise NetError("the task is empty")
        model = pick_model(b["model"]) if b.get("model") else ""
        conv = None
        if b.get("chat"):
            conv = wb.STORE.get(str(b["chat"]))
            if conv is None or (conv.get("job") or {}).get("parent") != parent["id"]:
                raise NetError("that chat is no longer on the other machine; start a new one")
        may = machines.load().get("may") or "ask"
        job = {"id": jid, "parent": parent["id"], "from": parent["name"], "model": model,
               "read_only": bool(b.get("read_only")) or may == "read-only", "trust": may == "trust",
               "minutes": max(1, min(int(b.get("minutes") or MINUTES), 24 * 60))}
        sent = machine_files.staged(jid, b.get("files") or [])
        title = clean_text(b.get("title") or text)[:48]
        if sent and conv is None:
            conv = wb.STORE.new_conv(title, mode="agent", source="api", job=job)
        _jobs[jid] = {"status": "queued", "chat": conv["id"] if conv else "", "model": model or _current_model(), "run": "",
                      "result": "", "error": "", "t": time.time()}
        _save()                                            # before it starts: a crash can lose it, never double it
    # reading a long document takes a while: not while holding the lock. stream() waits for "run" meanwhile
    block, images, shown = wb._attachment_block(conv["id"], [{"path": p} for p in sent]) if sent else ("", [], [])
    machine_files.drop(jid)
    with api.LOCK:
        if _jobs[jid]["status"] == "cancelled":
            return {k: _jobs[jid][k] for k in ("status", "chat", "model")}
        try:
            r = api.submit(text, conv["id"] if conv else None, title, job["read_only"], job=job,
                           files={"text": f"{text}\n\n{block}", "images": images, "shown": shown} if sent else None)
        except (ValueError, OverflowError, KeyError) as e:
            del _jobs[jid]
            _save()
            raise NetError(str(e))
        _jobs[jid]["run"] = r.id
        _save()
        return {k: _jobs[jid][k] for k in ("status", "chat", "model")}


def _current_model():
    import web_backend as wb
    return (wb.STORE.settings.get("agent") or {}).get("model") or ""


def changed(r):
    """harness_api: a job started or ended."""
    with _api().LOCK:
        j = _load().get(r.job["id"])
        if j:
            j.update(status=r.status, chat=r.conv_id or "", result=(r.result or "")[:400_000], error=r.error or "")
            _save()


def _run(jid):
    with _api().LOCK:
        j = _load().get(jid)
        return j, (_api().RUNS.get(j["run"]) if j else None)


def cancel(jid):
    if not re.fullmatch(r"[0-9a-f]{32}", jid):
        raise NetError("bad request")
    with _api().LOCK:
        j, r = _run(jid)
        if not j:                                          # it may still be on its way: then it must not start
            _jobs[jid] = {"status": "cancelled", "chat": "", "model": "", "run": "", "result": "", "error": "", "t": time.time()}
            _save()
        elif not r and j["status"] == "queued":            # its files are still being read
            j["status"] = "cancelled"
            _save()
        elif r and not r.finished:
            _api().cancel(r)
            if r.finished:
                changed(r)


def cancel_all():
    for r in list(_api().RUNS.values()):
        if r.job and not r.finished:
            cancel(r.job["id"])


def say(jid, text):
    """A message from the user to a job that is running."""
    import web_backend as wb
    _j, r = _run(jid)
    conv = wb.STORE.get(r.conv_id) if r and r.status == "running" else None
    if conv is None or not wb.HOST.running(conv["id"]):
        raise NetError("it isn't running")
    with wb.STORE.lock:
        conv["messages"].append({"role": "user", "content": text, "t": time.time(), "via": "machine", "interjection": True})
    wb.HOST.start_agent(conv, text)
    wb.STORE.touch(conv, meta=True)


def decide(cid, decision):
    import web_backend as wb
    with wb.HOST.lock:
        item = wb.HOST.approvals.get(cid)
    if not item or not _api().job_of(item[0].conv):        # only what a job asked, never this machine's own chats
        return False
    return wb.HOST.resolve(cid, decision if decision in ("once", "session") else "deny")


async def stream(req, jid, since, allowed):
    """The job's events after `since`, one JSON object a line, then how it ended. Empty lines are signs of life."""
    import web_backend as wb
    j, r = _run(jid)
    if not j:
        raise NetError("that machine doesn't know this job")
    resp = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
    await resp.prepare(req)

    async def put(o):
        await resp.write((json.dumps(o, ensure_ascii=False, default=str) if o else "").encode() + b"\n")
    try:
        while r is None and j["status"] == "queued":
            await asyncio.sleep(0.5)
            await put(None)
            j, r = _run(jid)
        await put({"events": r is not None})
        beat, ahead, told = time.time(), None, False
        while r is not None:
            if r.conv_id and not told:
                told = True
                await put({"chat": r.conv_id})
            for e in r.take(since):
                since, d = e["seq"], e["data"]
                if e["kind"] == "approval" and d.get("id") not in wb.HOST.approvals:
                    continue                               # answered long ago: this is a replay
                if isinstance(d, dict) and d.get("image") is not None:
                    d = {**d, "image": True}               # the picture stays here; the card only says there is one
                await put({"seq": since, "kind": e["kind"], "data": d})
            if r.finished and since >= r.seq:
                break
            q = _api().ahead_of(r)
            if q != ahead:
                ahead = q
                await put({"queued": q})
            if time.time() - beat > BEAT:
                if not allowed():
                    return resp                            # unpaired while we were talking
                beat = time.time()
                await put(None)
            await asyncio.sleep(0.15)
        if r is not None:
            changed(r)
        j = _load()[jid]
        await put({"end": j["status"], "result": j["result"], "error": j["error"], "chat": j["chat"],
                   "files": await asyncio.to_thread(_made, j["chat"])})
        await resp.write_eof()
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    return resp


def _made(cid):
    try:
        return machine_files.made(machine_files._chat(cid), 40)
    except (NetError, OSError):
        return []


def add_routes(net, router):
    """The child's routes. machines.Network._guard has already checked who asks."""
    async def runs(req):
        return web.json_response(await asyncio.to_thread(accept, await req.json(), machines.load()["parent"]))

    async def events(req):
        me = (machines.load()["parent"] or {}).get("id")
        return await stream(req, req.match_info["job"], int(req.query.get("since") or 0),
                            lambda: (machines.load()["parent"] or {}).get("id") == me)

    async def stop(req):
        await asyncio.to_thread(cancel, req.match_info["job"])
        return web.json_response({"ok": True})

    async def message(req):
        await asyncio.to_thread(say, req.match_info["job"], str((await req.json())["text"]))
        return web.json_response({"ok": True})

    async def approval(req):
        b = await req.json()
        return web.json_response({"ok": decide(str(b["id"]), b["decision"])})
    router.add_post("/node/runs", runs)
    router.add_get("/node/runs/{job}/stream", events)
    router.add_post("/node/runs/{job}/cancel", stop)
    router.add_post("/node/runs/{job}/say", message)
    router.add_post("/node/approvals", approval)
    machine_files.add_routes(router)


# ============================================================================ on the parent
def send(text, machine, model="", read_only=False, minutes=None, title="", parent_chat=None):
    """A new chat here whose work is done by a child. -> the chat"""
    import web_backend as wb
    if machines.load()["role"] != "parent":
        raise NetError("this machine isn't a parent")
    text = str(text or "").strip()
    if not text:
        raise NetError("the task is empty")
    c = machines.child_named(machine)
    extra = {"parent": parent_chat} if parent_chat else {}
    conv = wb.STORE.new_conv((title or text)[:48], mode="agent", machine={
        "id": c["id"], "name": c["name"], "model": str(model or ""), "read_only": bool(read_only),
        "minutes": int(minutes or MINUTES), "chat": "", "job": None}, **extra)
    return conv


def say_here(conv, text, atts=()):
    """The user's message, with its files, in a chat that lives on another machine."""
    import web_backend as wb
    running = wb.HOST.running(conv["id"])
    if atts and running:
        raise NetError(f"{conv['machine']['name']} is working; send files when it has finished")
    shown = machine_files.attach(conv, list(atts))
    msg = {"role": "user", "content": text or "(see attached files)", "t": time.time(), **({"attachments": shown} if shown else {}),
           **({"interjection": True} if running else {})}
    with wb.STORE.lock:
        conv["messages"].append(msg)
        conv["updated"], conv["mode"] = time.time(), "agent"
    wb.STORE.touch(conv, meta=True)
    return start(conv, msg["content"], shown)


def send_now(text, machine, atts=(), **k):
    import web_backend as wb
    conv = send(text, machine, **k)
    try:
        say_here(conv, str(text).strip(), atts)
    except NetError:
        with wb.STORE.lock:
            wb.STORE.convs.remove(conv)
        raise
    return conv


def start(conv, text, files=()):
    """Host.start_agent for a chat that lives on another machine."""
    import web_backend as wb
    m = conv["machine"]
    cur = wb.HOST.runs.get(conv["id"])
    if cur and cur.running():
        threading.Thread(target=_say, args=(cur, m, text), daemon=True).start()
        return "interjected"
    m["job"] = {"id": uuid.uuid4().hex, "start": len(conv["messages"]), "text": text, "files": list(files), "sent": False, "active": True}
    _go(conv)
    return "started"


def _go(conv):
    import web_backend as wb
    run = wb.Run(conv, "remote", lambda r: asyncio.run(Follow(r).go()))
    run.detach = False                                     # True: Zazen is closing; the child carries on
    wb.HOST.runs[conv["id"]] = run
    run.start()
    wb.STORE.touch(conv, meta=True)


def resume_all():
    """After a restart: pick up the jobs that were running."""
    import web_backend as wb
    for conv in list(wb.STORE.convs):
        if ((conv.get("machine") or {}).get("job") or {}).get("active") and not wb.HOST.running(conv["id"]):
            _go(conv)


def _say(run, m, text):
    try:
        asyncio.run(machines.NET.call(_child(m), "POST", f"/node/runs/{m['job']['id']}/say", {"text": text}))
    except NetError as e:
        run.writer.event("status", {"text": f"Your message didn't reach {m['name']}: {e}"})


def _child(m):
    c = next((c for c in machines.load()["children"] if c["id"] == m["id"]), None)
    if not c:
        raise NetError(f"{m['name']} is no longer paired with this machine")
    return c


class Follow:
    """One job, from sending it to its end, across lost connections and restarts on this side."""

    def __init__(self, run):
        self.run, self.conv, self.w = run, run.conv, run.writer
        self.m, self.job = run.conv["machine"], run.conv["machine"]["job"]
        self.name, self.seq, self.over = self.m["name"], 0, False
        self.replay = self.job["sent"]                     # we restarted: write its messages again from the start
        self.asking = {}                                   # approval id here -> its task
        self.answered = set()                              # approvals that were settled over there

    def status(self, text):
        self.w.event("status", {"text": text})

    async def go(self):
        import web_backend as wb
        stopper = asyncio.create_task(self.stop())
        work = asyncio.create_task(self.work())
        try:
            await asyncio.wait({stopper, work}, return_when=asyncio.FIRST_COMPLETED)
            if not work.done():
                work.cancel()
            try:
                await work
            except asyncio.CancelledError:
                pass
            except NetError as e:
                self.w.event("failed", {"text": f"{self.name}: {e}"})
        finally:
            self.over = True
            stopper.cancel()
            for cid, t in self.asking.items():             # nobody waits for these answers any more
                while not t.done():
                    self.settle(cid)
                    await asyncio.sleep(0.05)
            if not self.run.detach:
                self.job["active"] = False
                if not self.w.final:
                    self.w.event("answer_end", {"text": "(stopped)"})
            wb.STORE.touch(self.conv, meta=True)

    async def stop(self):
        """Wait for Stop, then tell the child. Returning ends the job here."""
        while not self.run.stop_evt.is_set():
            await asyncio.sleep(0.2)
        if self.run.detach:
            return
        if not self.job["sent"] and not self.job.get("tried"):
            return                                         # it never left this machine
        self.status(f"Stopping on {self.name}…")
        end = time.time() + 20
        while time.time() < end:
            try:
                await machines.NET.call(_child(self.m), "POST", f"/node/runs/{self.job['id']}/cancel", {})
                await asyncio.sleep(max(3, end - time.time()))   # its own last words end the job; this is the fallback
                return
            except Unreachable:
                await asyncio.sleep(1)
            except NetError:
                return
        machines.update(lambda s: s.setdefault("cancel", []).append({"child": self.m["id"], "job": self.job["id"], "t": time.time()}))
        self.w.event("failed", {"text": f"{self.name} doesn't answer, so it may still be working on this. "
                                        "It will be stopped when it can be reached again."})

    async def work(self):
        import web_backend as wb
        first = time.time()
        await asyncio.to_thread(wb.STORE.save_convs)       # the job's id is on disk before it is sent
        lost = 0
        while True:
            try:
                if not self.job["sent"]:
                    files = await machine_files.put(_child(self.m), self.job["id"], self.job.get("files") or [], self.status)
                    self.status(f"Sending to {self.name}…")
                    a = await machines.NET.call(_child(self.m), "POST", "/node/runs", {
                        "job": self.job["id"], "text": self.job["text"], "chat": self.m["chat"], "model": self.m["model"],
                        "read_only": self.m["read_only"], "minutes": self.m["minutes"], "title": self.conv.get("title"), "files": files}, timeout=30)
                    self.job["sent"], self.m["ran"] = True, clean_text(a.get("model"))[:120]
                    wb.STORE.touch(self.conv, meta=True)
                child = await asyncio.to_thread(_child, self.m)
                if await machines.NET.each(child, self.follow):
                    return
                lost = 0
            except Unreachable as e:
                if not self.job["sent"]:
                    self.job["tried"] = self.job.get("tried") or e.sent
                    if not self.job["tried"] and time.time() - first > 12:
                        raise
                    self.status(f"Can't reach {self.name}; trying again…")
                else:
                    self.status(f"Lost the connection to {self.name}. It keeps working; reconnecting…")
            lost = min(lost + 1, 5)
            await asyncio.sleep(lost)

    async def follow(self, session, host, port):
        """Read events until the job ends (-> True) or the connection does (Unreachable)."""
        url = f"https://{host}:{port}/node/runs/{self.job['id']}/stream?since={self.seq}"
        try:
            async with session.get(url, allow_redirects=False,
                                   timeout=aiohttp.ClientTimeout(total=None, sock_connect=4, sock_read=DEAD)) as r:
                if r.status != 200:
                    try:
                        why = json.loads(await r.content.read(4096))["error"]
                    except (ValueError, KeyError, TypeError):
                        why = f"HTTP {r.status}"
                    raise NetError(clean_text(why))
                buf, was_lost = b"", True
                async for part in r.content.iter_any():
                    buf += part
                    if len(buf) > 64 * 1024 * 1024:
                        raise NetError("sent something too large")
                    *lines, buf = buf.split(b"\n")
                    if was_lost:
                        was_lost = False
                        self.status(f"Connected to {self.name}")
                    for ln in lines:
                        if ln.strip() and self.line(json.loads(ln)):
                            return True
                    await asyncio.sleep(0)
        except machines.CONNECTION_ERRORS as e:
            raise machines.unreachable(e, host, port)
        except ValueError:
            raise NetError("sent something that isn't readable")
        raise Unreachable("the connection ended")

    def line(self, o):
        if not isinstance(o, dict):
            return False
        if "events" in o:
            if o["events"] and self.replay:
                self.rewind()
            self.replay = False
        elif "queued" in o:
            n = o["queued"]
            if n is not None:
                self.status(f"Waiting: {self.name} is busy" + (f", {int(n)} ahead" if n else ""))
        elif "end" in o:
            self.end(o)
            return True
        elif "chat" in o:
            self.m["chat"] = clean_text(o["chat"])[:64]
        elif isinstance(o.get("data"), dict) and isinstance(o.get("seq"), int) and o["seq"] > self.seq:
            self.seq = o["seq"]
            self.event(str(o.get("kind")), o["data"])
        return False

    def rewind(self):
        """All of its events come again: drop what they wrote before, keep what the user wrote."""
        import web_backend as wb
        with wb.STORE.lock:
            ms, n = self.conv["messages"], self.job["start"]
            ms[n:] = [m for m in ms[n:] if m.get("role") == "user"]

    def event(self, kind, d):
        if "id" in d:
            d = {**d, "id": f"{self.job['id'][:8]}:{clean_text(d['id'])}"}      # its ids and ours never meet
        if kind == "approval":
            self.asking[d["id"]] = asyncio.create_task(self.ask(d))
        elif kind == "approval_end":
            if d.get("id") in self.asking:
                self.closing = asyncio.create_task(self.close(d["id"]))
        elif kind in KINDS:
            if kind == "files_changed":
                d = {**d, "reverts": []}                   # Undo works on files here; these are over there
            try:
                self.w.event(kind, d)
            except (TypeError, ValueError, KeyError, AttributeError) as e:
                log(f"{self.name} sent an odd '{kind}' event: {type(e).__name__}")

    async def ask(self, d):
        """The usual approval card, answered here and used there."""
        import web_backend as wb
        far = d["id"].split(":", 1)[1]
        req = {"id": d["id"], "name": clean_text(d.get("name")), "kind": clean_text(d.get("kind")), "machine": self.name,
               "desc": str(d.get("desc") or "")[:20000], "warnings": [clean_text(x) for x in d.get("warnings") or []][:6]}
        decision = await asyncio.to_thread(wb.HOST._ask, self.run, req)
        while d["id"] not in self.answered and not self.over and not self.run.stop_evt.is_set():
            try:
                await machines.NET.call(_child(self.m), "POST", "/node/approvals", {"id": far, "decision": decision})
                return
            except Unreachable:
                await asyncio.sleep(1)
            except NetError as e:
                log(f"{self.name} didn't take the answer: {e}")
                return

    async def close(self, cid):
        while not self.asking[cid].done():                 # its card may only just be opening
            self.settle(cid)
            await asyncio.sleep(0.2)

    def settle(self, cid):
        import web_backend as wb
        if cid in self.asking:
            self.answered.add(cid)
            wb.HOST.resolve(cid, "once")                   # only closes the card: ask() sends nothing now

    def end(self, o):
        self.m["chat"] = clean_text(o.get("chat"))[:64] or self.m["chat"]
        err, res = clean_text(o.get("error")), str(o.get("result") or "")
        if o["end"] == "failed" or (err and o["end"] in ("cancelled", "stopped")):
            if not self.w.final.startswith("⚠"):
                self.w.event("failed", {"text": err or f"it failed on {self.name}"})
        elif not self.w.final:
            self.w.event("answer_end", {"text": res if o["end"] == "done" and res else "(stopped)"})
        names = [clean_text(f.get("path")) for f in o.get("files") or [] if isinstance(f, dict)][:40]
        if names and self.conv.get("task_id") and self.w.final != "(stopped)":     # the agent that sent it reads this
            self.w.final += (f"\n\n(This ran on {self.name} with {self.m.get('ran') or 'its model'}. Its files there, newest first; "
                             "copy one here with fetch_task_file:\n" + "\n".join(names) + ")")


async def late_cancels():
    """Stops that couldn't be delivered: keep trying while Zazen runs, for a day."""
    while True:
        await asyncio.sleep(10)
        for c in list(machines.load().get("cancel") or []):
            done = time.time() - c["t"] > 86400
            try:
                await machines.NET.call(_child({"id": c["child"], "name": "it"}), "POST",
                                        f"/node/runs/{c['job']}/cancel", {})
                done = True
            except Unreachable:
                pass
            except NetError:                               # no longer paired: it stopped by itself
                done = True
            if done:
                machines.update(lambda s, c=c: s.update(cancel=[x for x in s.get("cancel") or [] if x["job"] != c["job"]]))


def running():
    """The jobs this parent is following, for the Machines panel."""
    import web_backend as wb
    waiting = wb.HOST.waiting_convs()
    return [{"chat": r.conv["id"], "title": r.conv.get("title") or "", "machine": r.conv["machine"]["id"],
             "status": r.writer.status, "waiting": r.conv["id"] in waiting}
            for r in list(wb.HOST.runs.values()) if r.kind == "remote" and r.running()]
