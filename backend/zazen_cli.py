"""The `zazen` command: Zazen from a terminal, on Linux and Windows. It talks to the running app and starts it if needed.

cli_tui.py: the full-screen chat. This file: the plain chat and run, setup, and control of the app itself. cli_manage.py: chats, models, settings and the rest.
cli_help.py: the table every command, its help and docs/cli.md come from. cli_core.py: what they share.
"""
import asyncio
import json
import os
import shutil
import signal
import sys
import time

import cli_core
import cli_help
import cli_manage
import cli_text
import osproc
import paths
from cli_core import (DENIED, FAILED, INTERRUPTED, NOT_RUNNING, OK, TTY, USAGE, Fail, bold, call, confirm, dim, ensure_up,
                      gib, green, health, port, red, short, wait_up, yellow)
from cli_manage import settings


# ---------------------------------------------------------------------------------------------------- chat
class Turn:
    """Prints one run as it happens: thinking and answer as they stream, a line per tool, the end of each command's output."""

    def __init__(self, conv, start, yes=False, as_json=False, thinking=True):
        self.conv, self.start, self.yes, self.as_json = conv, start, yes, as_json
        self.printed, self.done, self.asked = {}, set(), set()
        self.thinking, self.block, self.indent = thinking, None, False
        self.open_line = False
        self.failed = self.denied = False

    def line(self, text=""):
        if self.open_line:
            print()
            self.open_line = False
        print(text, flush=True)

    def note(self, text):
        """Something to know even when only the answer is printed."""
        self.line(text) if not self.as_json else print(text, file=sys.stderr, flush=True)

    def stream(self, i, part, text):
        """Print what is new in a message's thinking or answer. Thinking is dimmed and indented under a heading, so it can
        be told from the answer without colours too."""
        old = self.printed.get((i, part), "")
        if text == old or old.startswith(text):            # nothing new, or the app moved the end of it elsewhere
            return
        new, think = text[len(old):], part == "thinking"
        if not text.startswith(old):                       # the app replaced a draft with the checked answer
            new = text
            if not think:
                self.line(dim("— revised answer —"))
            self.block = None
        if self.block != (i, part):
            self.line()
            if think:
                print(dim("Thinking"))
            self.block, self.indent = (i, part), think
        if think:
            new = ("  " if self.indent else "") + new.replace("\n", "\n  ")
            self.indent = False
        sys.stdout.write(dim(new) if think else new)
        sys.stdout.flush()
        self.open_line = not new.endswith("\n")
        self.printed[(i, part)] = text

    def message(self, i, m):
        if i < self.start or m.get("role") != "assistant" or self.as_json:
            return
        kind = m.get("kind")
        if kind == "tool":
            self.tool(i, m.get("tool") or {})
            return
        if self.thinking and (m.get("thinking") or "").strip():
            self.stream(i, "thinking", m["thinking"])
        if kind in (None, "", "draft"):
            if (m.get("content") or "").strip():
                self.stream(i, "answer", m["content"])
            self.failed = self.failed or bool(m.get("error"))

    def tool(self, i, t):
        d = t.get("display") or {}
        name = (d.get("shell") or osproc.SHELL_TOOL) if t.get("name") == "powershell" else t.get("name")
        if t.get("result") is None or i in self.done or t.get("drafting"):
            return
        self.done.add(i)
        self.block = None
        what = d.get("command") or d.get("path") or t.get("desc") or ""
        mark = green("✓") if t.get("ok") else red("✗")
        self.line(f"{mark} {bold(str(name))} {dim(short(what, 120))}")
        out = str(d.get("output") or "").strip("\n") if d.get("type") in ("terminal", "python") else ""
        if not t.get("ok") and not out:
            out = str(t.get("result") or "")
        for ln in out.splitlines()[-6:]:
            print(dim("  │ " + ln[:200]))

    async def approvals(self, session, conv_id, messages):
        for m in messages:
            t = m.get("tool") or {}
            ap = t.get("approval") or {}
            cid = ap.get("call_id")
            if not t.get("awaiting") or not cid or cid in self.asked:
                continue
            self.asked.add(cid)
            if self.yes:
                decision = "once"
            elif not sys.stdin.isatty():
                self.note(yellow("Denied (nobody to ask; --yes approves everything): ") + short(t.get("desc"), 300))
                decision, self.denied = "deny", True
            else:
                self.line(yellow("Allow this?") + f"  {bold(str(t.get('name')))}")
                for ln in str(t.get("desc") or "").splitlines()[:40]:
                    print("    " + ln)
                for w in ap.get("warnings") or []:
                    print(red(f"    ! {w}"))
                keys = {"y": "once", "s": "session", "a": "always", "n": "deny"}
                if not ap.get("rule_label"):               # asked by another machine: its rules are its owner's
                    del keys["a"]
                q = "  [y] once  [s] this chat  " + (f"[a] always ({ap['rule_label']})  " if "a" in keys else "") + "[n] no: "
                got = ""
                while got[:1] not in keys:
                    got = (await asyncio.to_thread(input, q)).strip().lower() or "n"
                decision = keys[got[0]]
            async with session.post("/api/approve", json={"call_id": cid, "decision": decision}):
                pass


async def _turn(text, conv_id, yes=False, as_json=False, files=(), mode="agent", thinking=True, job=None):
    """Send a message (job: to a paired machine) and follow the run to its end. -> (chat id, answer, exit code)"""
    import aiohttp
    base = f"http://127.0.0.1:{port()}"
    async with aiohttp.ClientSession(base, timeout=aiohttp.ClientTimeout(total=None, sock_connect=10)) as s:
        async with s.ws_connect("/ws", heartbeat=25, max_msg_size=0) as ws:
            start = 0
            if conv_id:
                async with s.get(f"/api/conv/{conv_id}") as r:
                    if r.status != 200:
                        raise Fail(f"no chat with id {conv_id} (zazen chats lists them)")
                    start = len((await r.json())["messages"])
            async with s.post("/api/machines/send" if job else "/api/send", json={"text": text, **job} if job else {
                    "text": text, "conv_id": conv_id, "mode": mode, "attachments": [
                        {"name": os.path.basename(f), "path": f} for f in files]}) as r:
                b = await r.json()
                if r.status != 200:
                    raise Fail(b.get("error") or f"HTTP {r.status}")
            cid = b["conv_id"]
            t = Turn(cid, start, yes, as_json, thinking)
            stopped, idle = False, 0
            if os.name != "nt":
                # a closed SSH session or `timeout`: without this the task goes on alone and waits forever at its
                # next approval, because nobody is left to answer it
                for sig in (signal.SIGTERM, signal.SIGHUP):
                    asyncio.get_running_loop().add_signal_handler(sig, asyncio.current_task().cancel)
            try:
                while True:
                    try:
                        msg = await ws.receive(timeout=1.0)
                    except asyncio.TimeoutError:
                        msg = None
                    if msg is not None and msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING,
                                                        aiohttp.WSMsgType.ERROR):
                        raise Fail("the connection to Zazen closed (zazen logs shows why)")
                    ev = json.loads(msg.data) if msg is not None and msg.type == aiohttp.WSMsgType.TEXT else {}
                    if ev.get("t") == "msgs" and ev.get("conv") == cid:
                        for i, m in sorted((int(k), v) for k, v in ev["upd"].items()):
                            t.message(i, m)
                        await t.approvals(s, cid, ev["upd"].values())
                    elif ev.get("t") == "slow_model" and ev.get("conv") == cid:
                        print(yellow(cli_text.slow_model(ev)), file=sys.stderr, flush=True)
                    elif ev.get("t") == "approval" and ev.get("conv") != cid:
                        async with s.get(f"/api/conv/{ev['conv']}") as r:       # a sub-task of this chat asks
                            sub = await r.json() if r.status == 200 else {}
                        if sub.get("parent") == cid:
                            await t.approvals(s, ev["conv"], sub.get("messages") or [])
                    elif msg is None or ev.get("t") in ("threads", "thread_upd"):
                        async with s.get(f"/api/conv/{cid}") as r:
                            c = await r.json()
                        for i, m in enumerate(c["messages"]):
                            t.message(i, m)
                        await t.approvals(s, cid, c["messages"])
                        idle = 0 if c.get("running") else idle + 1
                        if idle >= 2 or (idle and msg is None):
                            break
            except (KeyboardInterrupt, asyncio.CancelledError):
                stopped = True
                async with s.post("/api/stop", json={"conv_id": cid}):
                    pass
            async with s.get(f"/api/conv/{cid}") as r:
                msgs = (await r.json())["messages"][start:]
            answer = next((m["content"] for m in reversed(msgs) if m.get("role") == "assistant" and m.get("content")
                           and m.get("kind") in (None, "")), "")
            if t.open_line:
                print()
            if stopped:
                t.note(yellow("Stopped."))
            return cid, answer, (INTERRUPTED if stopped else DENIED if t.denied else FAILED if t.failed or not answer
                                 else OK)


def send(*a, **k):
    return asyncio.run(_turn(*a, **k))


def _thinking(a):
    return not a.no_thinking and os.environ.get("ZAZEN_THINKING", "1").lower() not in ("0", "off", "no", "false")


def cmd_chat(a):
    ensure_up()
    thinking = _thinking(a)
    cid = cli_manage._chat(a.chat)["id"] if a.chat else None
    if not a.plain:
        import cli_tui
        if cli_tui.usable():
            cid, working = cli_tui.main(cli_core.port(), cid, thinking)
            if cid:
                print(dim(f"{'Still working. ' if working else ''}Continue this chat: zazen chat {cid[:8]}"))
            return
    try:
        import readline  # noqa: F401  (line editing and history)
    except ImportError:
        pass
    print(f"{bold('Zazen')}  {dim('/help, /new, /quit, Ctrl+C stops a task')}")
    while True:
        try:
            text = input(cli_core._c("36", "\n› ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if text in ("/quit", "/exit", "/q"):
            break
        if text in ("/help", "/?"):
            print("/new  start a new chat\n/thinking  show or hide the model's thinking\n/compact  shorten a long chat's memory\n/quit  leave\nCtrl+C  stop the current task\n"
                  "Other commands work outside the chat: zazen help")
            continue
        if text == "/thinking":
            thinking = not thinking
            print(dim(f"Thinking is {'shown' if thinking else 'hidden'}."))
        elif text == "/new":
            cid = None
            print(dim("New chat."))
        elif text:
            try:
                cid, _ans, _bad = send(text, cid, thinking=thinking)
            except Fail as e:
                print(red(str(e)))
    if cid:
        print(dim(f"Continue this chat: zazen chat {cid}"))


def cmd_run(a):
    text = " ".join(a.task).strip()
    if not text or text == "-":
        if sys.stdin.isatty():
            raise Fail('nothing to do: zazen run "your task"', USAGE)
        text = sys.stdin.read().strip()
    if not text:
        raise Fail('nothing to do: zazen run "your task"', USAGE)
    files = [os.path.abspath(os.path.expanduser(f)) for f in a.file]
    for f in files:
        if not os.path.isfile(f):
            raise Fail(f"no file {f}", USAGE)
    ensure_up()
    chat = cli_manage._chat(a.chat)["id"] if a.chat else None
    cid, answer, code = send(text, chat, yes=a.yes, as_json=a.json or a.quiet, files=files, mode=a.mode,
                             thinking=_thinking(a))
    if a.json:
        print(json.dumps({"chat": cid, "answer": answer, "ok": code == OK}, ensure_ascii=False))
    elif a.quiet:
        print(answer)
    else:
        print(dim(f"\n(chat {cid})"), file=sys.stderr)
    return code


# ---------------------------------------------------------------------------------------------------- setup, status
def cmd_setup(a):
    ensure_up()
    r = call("GET", "/api/hardware", timeout=120)
    g = r.get("gpu")
    print(f"Graphics card: {g['name'] + ', ' + gib(g['vram_mib']) if g else 'none found'}   RAM: {gib(r['ram_mib'])}")
    print(r["plan"].get("note", ""))
    need = [d for d in r["downloads"]]
    if a.wiki and not r["wiki"]["installed"]:
        need.append({"name": "offline Wikipedia", "mib": r["wiki"]["mib"]})
    if (r.get("job") or {}).get("status") != "running":
        if need:
            total = sum(d["mib"] for d in need)
            free = shutil.disk_usage(paths.data_dir()).free // 1048576
            print("To download: " + ", ".join(f"{d['name']} ({gib(d['mib'])})" for d in need))
            if free < total * 1.15:
                raise Fail(f"not enough disk space: {gib(total)} to download, {gib(free)} free in {paths.data_dir()}")
            confirm("Download now?", a.yes)
        call("POST", "/api/hardware/setup", {"wiki": bool(a.wiki), **({"backend": a.backend} if a.backend else {})})
    last = ""
    try:
        while True:
            j = call("GET", "/api/hardware/setup")["job"]
            if j.get("status") != "running":
                break
            step, done, total = j.get("step") or "", j.get("done") or 0, j.get("total") or 0
            text = f"{step}: {done / total:.0%} of {gib(total // 1048576)}" if total else f"{step}…"
            if TTY:
                print(f"\r\033[K{text}", end="", flush=True)
            elif step != last:
                print(text, flush=True)
            last = step
            time.sleep(1)
    except KeyboardInterrupt:
        call("POST", "/api/hardware/cancel", {})
        print("\nStopped. Run zazen setup again to continue where it left off.")
        return 1
    print("\r\033[K" if TTY else "", end="")
    if j.get("status") != "done":
        raise Fail(j.get("error") or f"setup {j.get('status')}")
    print(green("Ready.") + f" Runtime: {j.get('backend')}{' on ' + j['device'] if j.get('device') else ''}. "
          + "Try: zazen run \"what can you do on this machine?\"")
    for n in j.get("notes") or []:
        print(dim("  " + n))


def _starts():
    import autostart
    if not autostart.is_registered():
        return "does not start by itself"
    return "starts at boot" if os.name != "nt" and autostart.lingering() else "starts when you sign in"


def cmd_status(a):
    up = health()
    if not up:
        print(json.dumps({"running": False, "port": port()}) if a.json else
              f"Zazen:   {red('not running')}  (port {port()}, {_starts()})")
        return NOT_RUNNING
    st = call("GET", "/api/headless/status")
    ag = call("GET", "/api/state")["settings"].get("agent") or {}
    if a.json:
        print(json.dumps({"running": True, "port": port(), "busy": bool(st.get("busy")), "task": st.get("busy_title") or "",
                          "queued": st.get("queued") or 0, "model": ag.get("model") or "", "lan": bool(st.get("lan")),
                          "folders": ag.get("roots") or [], "data": paths.data_dir()}, ensure_ascii=False, indent=2))
        return OK
    print(f"Zazen:   {green('running')}  (port {port()}, {_starts()})")
    print(f"Now:     {'working on: ' + (st.get('busy_title') or 'a task') if st.get('busy') else 'idle'}"
          + (f", {st['queued']} queued" if st.get("queued") else ""))
    print(f"Model:   {ag.get('model') or 'none yet (zazen setup)'}")
    print(f"API/MCP: {'this computer and the network' if st.get('lan') else 'this computer only'}")
    print(f"Folders: {', '.join(ag.get('roots') or [])}")
    print(f"Data:    {paths.data_dir()}")
    return OK


def cmd_doctor(a):
    import autostart
    import hardware
    import runtimes
    bad, found, nt = 0, [], os.name == "nt"

    def row(ok, name, text, fix=""):
        nonlocal bad
        bad += ok is False
        found.append({"check": name, "ok": ok, "result": text, "fix": fix if not ok else ""})
        if a.json:
            return
        mark = green("ok  ") if ok else red("FAIL") if ok is False else yellow("note")
        print(f"{mark} {name:<16} {text}" + (f"\n     → {fix}" if fix and not ok else ""))
    row(True, "System", f"{osproc.os_name()}, Python {sys.version.split()[0]}")
    up = health()
    row(up, "Service", f"answers on port {port()}" if up else f"no answer on port {port()}", "zazen start, then zazen logs")
    try:
        on, linger = autostart.is_registered(), nt or autostart.lingering()
        row(True if on and linger else None, "Starts itself", ("at sign-in" if nt else "at boot") if on and linger else
            "only while you are signed in" if on else "no",
            f"sudo loginctl enable-linger {os.environ.get('USER', '$USER')}" if on else "zazen service on")
    except Exception as e:
        row(None, "Starts itself", str(e))
    g = hardware.primary({})
    row(bool(g) or None, "Graphics card", f"{g['name']}, {gib(g['vram_mib'])} ({g['driver'] or 'driver ok'})" if g
        else "none found: the model would run on the CPU, very slowly", "check the graphics driver" + ("" if nt else ": nvidia-smi, or vulkaninfo --summary"))
    order = hardware.backend_order(g, {})
    have = [b for b in order if b in runtimes.ASSETS and runtimes.installed(b)]
    if have:
        devs = runtimes.devices(runtimes.runtime_dir(have[0]), refresh=True)
        row(bool(devs) or have[0] == "cpu", "Runtime", f"{have[0]}: " + (", ".join(d["name"] for d in devs) or "CPU"),
            "the runtime doesn't see the card: update the driver, or zazen setup --backend vulkan")
    else:
        row(None, "Runtime", "not downloaded yet", "zazen setup")
    ggufs = [f for f in os.listdir(paths.models_dir()) if f.endswith(".gguf")] if os.path.isdir(paths.models_dir()) else []
    row(bool(ggufs) or None, "Model", ", ".join(ggufs) or "none downloaded", "zazen setup")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = pw.chromium.launch(channel="msedge" if nt else "chromium", headless=True)
            v = b.version
            b.close()
        row(True, "Browser", f"{'Edge' if nt else 'Chromium'} {v}")
    except Exception as e:
        row(None, "Browser", "does not start: " + short(str(e).splitlines()[0], 100), "install Microsoft Edge" if nt else
            f"{sys.executable} -m playwright install chromium && sudo {sys.executable} -m playwright install-deps chromium")
    for name, exe, what, fix, win in (
            ("git", "git", "undo points, git tools, updates", "sudo apt install git", "winget install Git.Git"),
            ("Node.js", "node", "checks JavaScript; needed to install updates", "sudo apt install nodejs npm",
             "winget install OpenJS.NodeJS.LTS"),
            ("LibreOffice", "soffice", "old Office files and Office previews", "sudo apt install libreoffice-nogui", "")):
        p = shutil.which(exe)
        if p or not nt or win:                             # Windows uses Microsoft Office when it is there
            row(bool(p) or None, name, p or f"not installed ({what})", win if nt else fix)
    if not nt:
        own = paths.agent_venv()
        row(bool(own) or None, "Agent's Python", own or "none: it will use the system Python, which refuses pip installs",
            f"python3 -m venv {paths.data('pyenv')}")
    if a.json:
        print(json.dumps(found, ensure_ascii=False, indent=2))
    return FAILED if bad else OK


# ---------------------------------------------------------------------------------------------------- service control
def cmd_start(a):
    ensure_up()
    print(green("Zazen is running."))


def _not_busy(force, what):
    if health() and not force and call("GET", "/api/build").get("busy"):
        raise Fail(f"a task is running and would be cut off. Wait, stop it (zazen tasks), or: zazen {what} --force")


def _stop_windows():
    """Ask the app to close, like the tray's Quit, and wait until it has."""
    if health():
        call("POST", "/api/shutdown", {"service": True, "force": True})
        end = time.time() + 30
        while health():
            if time.time() > end:
                raise Fail("it is still running after 30 seconds. See: zazen logs")
            time.sleep(0.5)


def cmd_stop(a):
    import autostart
    _not_busy(a.force, "stop")
    if os.name == "nt":
        _stop_windows()
    else:
        autostart.systemctl("stop", autostart.UNIT, check=True)
    print("Stopped.")


def cmd_restart(a):
    import autostart
    _not_busy(a.force, "restart")
    if os.name == "nt":
        _stop_windows()
        ensure_up()
    else:
        autostart.systemctl("reset-failed", autostart.UNIT)
        autostart.systemctl("restart", autostart.UNIT, check=True)
        if not wait_up():
            raise Fail("it doesn't answer after the restart. See: zazen logs")
    print(green("Zazen is running."))


def cmd_logs(a):
    log = os.path.join(paths.logs_dir(), "headless_service.log")
    if os.name != "nt" and (a.journal or not os.path.exists(log)):
        os.execvp("journalctl", ["journalctl", "--user", "-u", "zazen", "-n", str(a.lines), *(["-f"] if a.follow else [])])
    if not os.path.exists(log):
        raise Fail(f"no log yet ({log})")
    with open(log, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
        sys.stdout.write("".join(lines[-a.lines:] if a.lines > 0 else []))
        sys.stdout.flush()
        while a.follow:
            ln = f.readline()
            if ln:
                sys.stdout.write(ln)
                sys.stdout.flush()
                continue
            time.sleep(0.5)
            if os.path.exists(log) and os.path.getsize(log) < f.tell():      # rotated: start over
                f.seek(0)


def cmd_service(a):
    import autostart
    nt = os.name == "nt"
    if a.what is None:
        print("on" if autostart.is_registered() else "off")
    elif a.what == "on":
        autostart.register()                       # first: the server may not be running yet
        if not nt:
            autostart.systemctl("start", autostart.UNIT, check=True)
            if not wait_up():
                raise Fail("the service was started but doesn't answer. See: zazen logs --journal")
        ensure_up()
        settings({"headless": {"autostart": True}})
        stays = nt or autostart.lingering()
        print(green("Zazen runs in the background") + (" and starts when you sign in." if nt else " and starts at boot."
                                                       if stays else "."))
        if not stays:
            print(yellow("It stops when you sign out until you allow it to stay: ")
                  + f"sudo loginctl enable-linger {os.environ.get('USER', '$USER')}")
    else:
        if health():
            settings({"headless": {"autostart": False}})
        elif autostart.is_registered():
            autostart.unregister()
        print("Zazen no longer starts by itself. It keeps running until: zazen stop")


def cmd_lan(a):
    ensure_up()
    if a.what is None:
        print("on" if call("GET", "/api/headless/status").get("lan") else "off")
        return
    _not_busy(a.force, f"lan {a.what}")
    settings({"headless": {"lan": a.what == "on"}})
    if a.what == "on":
        print(yellow("The API and MCP answer other devices that have the token. The traffic isn't encrypted: use it "
                     "only on a network you trust."))
    cmd_restart(a)


def cmd_token(a):
    ensure_up()
    if a.new:
        print(call("POST", "/api/headless/token", {})["token"])
    else:
        print((call("GET", "/api/state")["settings"].get("headless") or {}).get("token") or "")


def cmd_web(a):
    import socket
    ensure_up()
    if os.name == "nt":
        print(f"http://127.0.0.1:{port()}   (only this computer can open it)")
        return
    user, host, p = os.environ.get("USER", "you"), socket.gethostname(), port()
    print(f"""The full app runs here on http://127.0.0.1:{p} and answers only this computer.
From another computer, open a tunnel (use the same port number on both sides):

    ssh -N -L {p}:127.0.0.1:{p} {user}@{host}

then open http://127.0.0.1:{p} in its browser.""")


def cmd_mcp(a):
    import harness_mcp
    harness_mcp.stdio_main()


def cmd_serve(a):
    if os.name != "nt":
        os.execv(sys.executable, [sys.executable, os.path.join(paths.APP_DIR, "headless.py")])
    if health():
        raise Fail(f"Zazen is already running on port {port()}")
    import web_backend
    web_backend.RESIDENT = True
    web_backend.NOTIFIER = web_backend.queue_note
    web_backend.serve()


def cmd_update(a):
    ensure_up()
    if a.rollback:
        r = call("POST", "/api/update/rollback", {}, timeout=300)
    else:
        st = call("POST", "/api/update/check", {}, timeout=300)
        if not st.get("available"):
            print(f"Up to date ({st.get('installed_short')}).")
            return
        print(f"New version {st['latest_short']} (installed: {st['installed_short']}):")
        for c in (st.get("commits") or [])[:15]:
            print("  - " + short(c.get("subject") or c.get("title") or str(c) if isinstance(c, dict) else c, 100))
        if a.check:
            return
        print("Downloading, building and testing it. The current version keeps running until it passes…")
        r = call("POST", "/api/update/apply", {}, timeout=3600)
    for n in r.get("notes") or []:
        print(dim("  " + str(n)))
    time.sleep(3)
    if not wait_up(120):
        raise Fail("the new version doesn't answer yet. It is swapped back by itself after a few failed starts; "
                   "see: zazen logs --journal")
    print(green("Installed. Zazen is running."))


def cmd_version(a):
    import help_api
    print(f"Zazen {help_api.version()}")


def _shim():
    """Windows: the small file that makes `zazen` a command. This folder is on every user's PATH since Windows 10."""
    return os.path.join(os.environ.get("ZAZEN_SHIM_DIR") or os.path.join(os.environ["LOCALAPPDATA"], "Microsoft", "WindowsApps"),
                        "zazen.cmd")


def _shim_target():
    if paths.FROZEN:
        return os.path.join(paths.EXE_DIR, "zazen.exe")
    return os.path.join(paths.APP_DIR, "zazen.cmd")


def cmd_path(a):
    if os.name != "nt":
        raise Fail("this is for Windows; on Linux the installer puts zazen in ~/.local/bin", USAGE)
    p, target = _shim(), _shim_target()
    have = open(p, encoding="oem").read() if os.path.exists(p) else ""
    if a.what is None:
        print(f"on: {p}" if target.lower() in have.lower() else f"on, for another copy of Zazen: {p}" if have else "off")
    elif a.what == "on":
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="oem", newline="\r\n") as f:
            f.write(f'@echo off\n"{target}" %*\n')
        print("Done: open a new terminal and type zazen help")
    elif have and target.lower() not in have.lower():
        raise Fail(f"{p} belongs to another copy of Zazen; it was left alone")
    else:
        if have:
            os.remove(p)
        print("Off.")


def cmd_help(a):
    if a.markdown:
        sys.stdout.buffer.write(cli_help.reference(GROUPS).encode("utf-8"))      # LF on Windows too
        return
    if not a.command:
        print(cli_help.overview(GROUPS))
        return
    cli_help.parser(GROUPS).parse_args([*a.command, "--help"])


def cmd_completion(a):
    print(cli_help.completion(a.shell, GROUPS))


GROUPS = cli_help.table(sys.modules[__name__], cli_manage)


def main(argv=None):
    for f in (sys.stdout, sys.stderr):                     # an odd locale must not end a chat over a ✓
        if hasattr(f, "reconfigure"):
            f.reconfigure(errors="replace", **({} if f.isatty() or os.name != "nt" else {"encoding": "utf-8"}))
    if os.name == "nt" and TTY:
        os.system("")                                      # turns on colours in the old console window
    argv = sys.argv[1:] if argv is None else argv
    try:
        a = cli_help.parser(GROUPS).parse_args(cli_help.normalize(argv, GROUPS))
        if a.version:
            return cmd_version(a)
        return a.fn(a) or OK
    except (Fail, OSError) as e:
        print(red(f"zazen: {e}"), file=sys.stderr)
        return getattr(e, "code", FAILED)
    except KeyboardInterrupt:
        print()
        return INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
