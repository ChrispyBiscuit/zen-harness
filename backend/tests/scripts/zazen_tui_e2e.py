"""The full-screen terminal chat against the real backend (stub engine, spare port, throwaway data), driven with real keys:
what is typed goes in through a terminal input, what is checked is the screen it would draw."""
import asyncio
import json
import os
import shutil
import sys
import tempfile
import threading
import time

HERE = os.environ.get("ZH_BACKEND") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # backend/
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="zen_tui_")
PORT = int(os.environ.get("ZH_TUI_TEST_PORT") or 8778)
os.environ.update({"LWS_DATA_DIR": TMP, "LWS_PORT": str(PORT), "LWS_NO_TELEGRAM": "1", "LWS_NO_SCHEDULER": "1", "LWS_NO_INDEXER": "1",
                   "LWS_STARTUP_DIR": os.path.join(TMP, "Startup"), "LWS_MODELS_DIR": os.path.join(TMP, "models"), "ZAZEN_MOTION": "off"})
os.makedirs(os.path.join(TMP, "models"))
with open(os.path.join(TMP, "settings.json"), "w", encoding="utf-8") as f:
    json.dump({"agent": {"backend": "llama", "model": "stub"}, "headless": {"port": PORT}, "ui": {"notifications": False}}, f)
sys.stdout.reconfigure(encoding="utf-8")
import agentic  # noqa: E402

SAID, GOT = [], []


class Stub:
    def __init__(self, cfg, emit, conv_id="", host=None, **k):
        self.cfg, self.emit, self.reg, self.conv_id, self.host = cfg, emit, None, conv_id, host
        self.ctx = type("Ctx", (), {"emit": emit})()
        self.mcp, self.session_ok, self.history, self.summary = None, set(), [], ""
        self.should_stop, self.ask = (lambda: False), (lambda req: "deny")

    def prepare(self): self.reg = object()
    def import_state(self, st): pass
    def export_state(self): return {"stub": True}
    def close(self): pass
    def interject(self, text): SAID.append(text)
    def notify(self, text): pass

    def run(self, text, images=None):
        for word in [w for w in text.split() if w.startswith("WRITE")]:
            cid = f"call_{time.time_ns()}"
            cmd = f"touch {word}.txt"
            self.emit("tool_call", id=cid, name="powershell", kind="exec", desc=cmd, display={"type": "terminal", "shell": "bash", "command": cmd, "output": ""})
            got = self.ask({"id": cid, "name": "powershell", "kind": "exec", "desc": cmd, "warnings": ["careful \x1b[2Jhere"],
                            "rule": {"tool": "powershell", "pattern": "touch *"}, "rule_label": "touch *"})
            GOT.append(got)
            self.emit("tool_result", id=cid, text=f"decision {got}", ok=got != "deny",
                      display={"type": "terminal", "shell": "bash", "command": cmd, "output": "made it" if got != "deny" else "", "exit": 0})
        if "SUBTASK" in text:
            i = self.host.delegate("WRITEsub", "sub", "", self.conv_id)
            self.host.wait(i["id"], 30)
        self.emit("think_delta", text="Let me think about it.")
        for i in range(400 if "SLOW" in text else 3):
            if self.should_stop():
                self.emit("ans_delta", text="(stopped)")
                self.emit("answer_end", text="")
                return
            self.emit("ans_delta", text=f"word{i} ")
            time.sleep(0.03)
        self.emit("ans_delta", text=f"\n\n## Finished\n\nHeard **{text}**\x1b]0;evil\x07")
        self.emit("answer_end", text="")


agentic.AgentEngine = Stub
import web_backend as wb  # noqa: E402

ready = threading.Event()
threading.Thread(target=lambda: wb.serve(PORT, ready.set), daemon=True).start()
assert ready.wait(60), "the server did not start"

from prompt_toolkit.data_structures import Size  # noqa: E402
from prompt_toolkit.input import create_pipe_input  # noqa: E402
from prompt_toolkit.output import DummyOutput  # noqa: E402

import cli_tui  # noqa: E402


class Screen(DummyOutput):
    size = Size(rows=36, columns=100)

    def get_size(self):
        return self.size


def screen(ui):
    s = ui.app.renderer._last_screen
    return "\n".join("".join(s.data_buffer[y][x].char for x in range(Screen.size.columns)).rstrip() for y in range(Screen.size.rows)) if s else ""


def bare(ui):
    """Cells the program leaves to the terminal's own colours: they show as patches in another shade."""
    s, look = ui.app.renderer._last_screen, ui.app.renderer._attrs_for_style
    return [(y, x) for y in range(Screen.size.rows) for x in range(Screen.size.columns)
            if x not in s.data_buffer[y] or not look[s.data_buffer[y][x].style].bgcolor]


def click(ui, keys, text):
    rows = screen(ui).split("\n")
    y = next(i for i, ln in enumerate(rows) if text in ln)
    at = f"{rows[y].index(text) + 2};{y + 1}"
    keys.send_text(f"\x1b[<0;{at}M\x1b[<0;{at}m")


async def sees(ui, text, secs=15, gone=False):
    end = time.time() + secs
    while time.time() < end:
        if (text in screen(ui)) != gone:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"{'still' if gone else 'never'} on screen: {text!r}\n{screen(ui)}")


T0 = time.time()


def ok(name):
    print(f"PASS {time.time() - T0:5.1f}s  {name}", flush=True)


async def main():
    with create_pipe_input() as keys:
        ui = cli_tui.UI(f"http://127.0.0.1:{PORT}", None, True, input=keys, output=Screen())
        task = asyncio.create_task(ui.run())
        await sees(ui, "What should we work on?")
        await sees(ui, "stub")
        assert not bare(ui), bare(ui)[:5]
        ok("opens with the welcome and the model, every cell painted")

        keys.send_text("hello there\r")
        await sees(ui, "Heard hello there")
        s = screen(ui)
        assert "Finished" in s and "##" not in s and "**" not in s and "evil" not in s and "\x1b" not in s, s
        ok("a message, a formatted answer, no escape codes from the model")

        keys.send_text("two\nlines\r")                       # Ctrl+J: a new line, not send
        await sees(ui, "Heard two")
        assert [m["content"] for m in ui.conv["messages"] if m["role"] == "user"] == ["hello there", "two\nlines"]
        ok("several lines in one message")

        keys.send_text("WRITE1\r")
        await sees(ui, "Allow this?")
        keys.send_text("y")                                   # typed on without looking: too early to count
        await asyncio.sleep(0.4)
        assert not GOT and "[2J" not in screen(ui)
        await asyncio.sleep(1)
        keys.send_text("y")
        await sees(ui, "Heard WRITE1")
        assert GOT == ["once"], GOT
        keys.send_text("WRITE2 WRITE3\r")
        await sees(ui, "touch WRITE2.txt")
        await sees(ui, "Allow this?")
        await asyncio.sleep(0.9)
        keys.send_text("\x1b[C\x1b[C\x1b[C\r")                  # right to Deny, Enter
        await asyncio.sleep(0.3)
        await sees(ui, "touch WRITE3.txt")
        await sees(ui, "Allow this?")
        await asyncio.sleep(0.9)
        assert not bare(ui)
        keys.send_text("n")
        await sees(ui, "Heard WRITE2")
        assert GOT == ["once", "deny", "deny"], GOT
        keys.send_text("WRITE4\r")
        await sees(ui, "touch WRITE4.txt")
        await sees(ui, "Allow this?")
        click(ui, keys, "Deny")                                # too early as well
        await asyncio.sleep(0.9)
        assert len(GOT) == 3
        click(ui, keys, "Deny")
        await sees(ui, "Heard WRITE4")
        assert GOT == ["once", "deny", "deny", "deny"], GOT
        ok("approvals by key, button and click; too early does nothing")

        keys.send_text("SUBTASK\r")
        await sees(ui, "asked by a sub-task")
        await asyncio.sleep(0.9)
        keys.send_text("y")
        await sees(ui, "Heard SUBTASK")
        assert GOT[-1] == "once"
        ok("a sub-task's approval is asked here")

        await asyncio.sleep(0.5)
        keys.send_text("SLOW one\r")
        await sees(ui, "word5")
        assert "Esc stop" in screen(ui)
        keys.send_text("and this\r")
        await sees(ui, "sent while it was working")
        assert SAID == ["and this"]
        keys.send_text("half")
        for rest in ("[<35;41;8M", "[<35;37;6M", "[A"):          # sequences a slow line delivered in two parts
            keys.send_text("\x1b")
            await asyncio.sleep(0.16)
            keys.send_text(rest)
            await asyncio.sleep(0.4)
        assert ui.running() and ui.input.text == "half", (ui.running(), ui.input.text)
        keys.send_text("\x7f" * 4 + "\x1b")
        await sees(ui, "(stopped)", 3)
        await sees(ui, "Esc stop", gone=True)
        ok("a message to a running task, and Esc stops it")

        before = screen(ui)
        keys.send_text("\x1b[5~\x1b[5~")
        await sees(ui, "End: newest")
        assert screen(ui) != before
        keys.send_text("\x1b[F")
        await sees(ui, "End: newest", gone=True)
        keys.send_text("\x05")                                # every step
        await asyncio.sleep(0.3)
        for _ in range(9):
            if "touch WRITE3.txt" in screen(ui):
                break
            keys.send_text("\x1b[5~")
            await asyncio.sleep(0.2)
        await sees(ui, "touch WRITE3.txt", 1)
        keys.send_text("\x05\x1b[F")
        await sees(ui, "End: newest", gone=True)
        ok("scrolling, and folding the steps")

        first = ui.cid
        keys.send_text("/new\r")
        await sees(ui, "What should we work on?")
        assert ui.cid is None
        keys.send_text("SLOW two\r")
        await sees(ui, "word3")
        second = ui.cid
        keys.send_text("\x0f")                                # Ctrl+O: the other chat, while this one works on
        await sees(ui, "type to filter")
        keys.send_text("hello\r")
        await sees(ui, "Heard SUBTASK")
        assert ui.cid == first
        keys.send_text("/chats\r")
        await sees(ui, "type to filter")
        await sees(ui, "running")
        assert not bare(ui)
        click(ui, keys, "New chat")
        await sees(ui, "What should we work on?")
        keys.send_text("/")
        await sees(ui, "start a new chat")
        assert not bare(ui)
        keys.send_text("\x7f/chats\r")
        await sees(ui, "type to filter")
        keys.send_text("SLOW two\r")
        await sees(ui, "Esc stop")
        assert ui.cid == second
        keys.send_text("\x1b")
        await sees(ui, "(stopped)")
        ok("new chats, and moving between them while one works")

        keys.send_text("/effort high\r")
        await sees(ui, "effort high")
        keys.send_text("/permissions\r")
        await sees(ui, "asks before writing files")
        keys.send_text("Read only\r")
        await sees(ui, "type to filter", gone=True)
        await sees(ui, "Read only")
        assert wb.STORE.settings["agent"]["plan_mode"] is True and wb.STORE.settings["agent"]["effort"] == "high"
        keys.send_text("/nonsense\r")
        await sees(ui, "isn't a command")
        keys.send_text("/help\r")
        await sees(ui, "What it does")
        keys.send_text("\x1b")
        await sees(ui, "What it does", gone=True)
        path = os.path.join(TMP, "note.txt")
        open(path, "w").write("hi")
        keys.send_text(f"/attach {path}\r")
        await sees(ui, "+ note.txt")
        keys.send_text("with a file\r")
        await sees(ui, "Heard")
        assert [m for m in ui.conv["messages"] if m["role"] == "user"][-1]["attachments"][0]["name"] == "note.txt"
        ok("commands, settings, help and files")

        for size in (Size(rows=12, columns=40), Size(rows=60, columns=220), Size(rows=36, columns=100)):
            Screen.size = size
            ui.app.renderer.reset()
            ui.app.invalidate()
            await asyncio.sleep(0.4)
            assert "ZAZEN" in screen(ui).replace(" ", ""), size
        ok("small and large terminals")

        keys.send_text("SLOW three\r")
        await asyncio.sleep(0.05)
        keys.send_text("\x04")                                # leave: the task goes on
        cid = await asyncio.wait_for(task, 10)
        assert wb.HOST.running(cid) and ui.running(), (cid, wb.HOST.running(cid))
        ok("leaving doesn't stop the task")
        wb.HOST.stop(cid) if hasattr(wb.HOST, "stop") else None


try:
    asyncio.run(asyncio.wait_for(main(), 150))
    print("ALL OK")
    code = 0
except BaseException:                                         # shown, then the server thread must not keep this alive
    import traceback
    traceback.print_exc()
    code = 1
shutil.rmtree(TMP, ignore_errors=True)
sys.stdout.flush()
os._exit(code)
