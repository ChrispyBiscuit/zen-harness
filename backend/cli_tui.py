"""The full-screen chat in a terminal: what plain `zazen` opens. The app's window, in text: the same transcript, folding, cards,
approvals and colours. It only shows and sends; the chat itself runs in the app, so closing the terminal doesn't stop a task.
cli_text.py turns text into styled lines. The line-by-line chat for pipes and simple terminals is in zazen_cli.py."""
import asyncio
import json
import math
import os
import random
import re
import subprocess
import sys
import time

from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import Completer, Completion, PathCompleter
from prompt_toolkit.data_structures import Point
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition, has_completions
from prompt_toolkit.history import FileHistory, InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import (BufferControl, ConditionalContainer, FormattedTextControl, HSplit, Layout, UIContent, UIControl,
                                   VSplit, Window)
from prompt_toolkit.layout.processors import AfterInput, ConditionalProcessor
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.output.color_depth import ColorDepth
from prompt_toolkit.output.vt100 import Vt100_Output
from prompt_toolkit.styles import Style

import osproc
import paths
from cli_text import clean, cut, diff, fill, markdown, slow_model, width, wrap

OK_, WARN, BAD, INFO = "#4ac680", "#f1b04a", "#f75c61", "#5baae6"


def look(full=True, paint=True):
    """The app's dark theme (ui/src/index.css). full: the terminal shows every colour; otherwise greys and tints from the 256
    it has, as rounding the real ones would make different surfaces the same. paint: draw the background too, all of it."""
    BG, S1, S2, S3, LINE, FG, MUTED, FAINT = ("#0e0e10", "#161719", "#1c1e21", "#2a2c31", "#34363b", "#eaebed", "#a0a3aa", "#7d8088") if full \
        else ("#121212", "#1c1c1c", "#262626", "#3a3a3a", "#444444", "#eeeeee", "#a8a8a8", "#808080")
    add, gone = ("bg:#12251b ", "bg:#2a1518 ") if full else (f"bg:{S1} ", f"bg:{S1} ")
    return Style.from_dict({
        "": FG, "screen": f"bg:{BG} {FG}" if paint else FG, "text": FG, "strong": "bold", "muted": MUTED, "faint": FAINT, "line": LINE,
        "head": f"bold {FG}", "code": f"bg:{S2} {FG}", "link": f"underline {INFO}", "ok": OK_, "warn": WARN, "bad": BAD, "info": INFO,
        "user": f"bg:{S2} {FG}", "add": add + OK_, "del": gone + BAD, "scr": INFO,
        "hl.dim": FAINT, "hl.str": "#a5c9a1", "hl.num": "#d9b27c", "hl.key": "#8fb8e8", "hl.name": f"bold {FG}",
        "button": f"bg:{S3} {FG}", "button.on": f"bg:{FG} {BG} bold", "sel": f"bg:{S3} {FG}", "panel": f"bg:{S1}"})


def probe():
    """Ask the terminal: (does it show every colour?, its background as (r, g, b) or None). The last question is one every
    terminal answers, so a terminal that ignores the others costs no waiting."""
    full = os.name == "nt" or os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit")
    if os.name == "nt" or os.environ.get("TERM", "").startswith(("linux", "screen")):
        return full, None
    import select
    import termios
    import tty
    fd, got = sys.stdin.fileno(), b""
    was = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        os.write(sys.stdout.fileno(), b"\x1b]11;?\x1b\\\x1b[48;2;1;2;3m\x1bP$qm\x1b\\\x1b[0m\x1b[c")
        end = time.time() + 1
        while not re.search(rb"\x1b\[\?[\d;]*c", got) and time.time() < end:
            if select.select([fd], [], [], 0.05)[0]:
                more = os.read(fd, 4096)
                if not more:
                    break
                got += more
    except OSError:
        pass
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, was)
    return answers(got, full)


def answers(got, full=False):
    bg = re.search(rb"\]11;rgba?:([0-9a-fA-F]+)/([0-9a-fA-F]+)/([0-9a-fA-F]+)", got)
    return (full or bool(re.search(rb"48[:;]2[:;]+1[:;]2[:;]3", got)),
            tuple(int(x, 16) * 255 // (16 ** len(x) - 1) for x in bg.groups()) if bg else None)


COMMANDS = [("/new", "start a new chat"), ("/chats", "open another chat"), ("/model", "choose the model"),
            ("/effort", "how much it may think"), ("/permissions", "what it may do without asking"), ("/attach", "send a file along: /attach PATH"),
            ("/stop", "stop the current task"), ("/copy", "copy the last answer"), ("/details", "show or fold every step"),
            ("/thinking", "show or fold the thinking"), ("/compact", "shorten this chat's memory"), ("/help", "keys and commands"),
            ("/quit", "leave; a running task goes on")]
EFFORT = [("auto", "it decides per request (recommended)"), ("minimal", "no thinking: fastest"), ("low", "up to ~1k thinking tokens per step"),
          ("medium", "up to ~4k thinking tokens per step"), ("high", "up to ~12k thinking tokens per step"), ("max", "thinks hard on every step: slowest")]
TIERS = [("read", "Read only", "looks and plans; every change and command is refused"),
         ("ask", "Ask first", "asks before writing files or running commands"),
         ("edits", "Auto-edit", "edits files in your folders without asking; asks before commands"),
         ("auto", "Auto", "files and commands run without asking"),
         ("bypass", "Bypass", "never asks; commands blocked as damaging are still refused")]
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
GLYPHS = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghkmnpqrstuvwxyz0123456789@%&?ΔΘΛΞΣΦΨΩλμπψ"
STILL = os.environ.get("ZAZEN_MOTION", "").lower() in ("off", "0", "no", "false")
GUARD = 0.7      # seconds without a key before a new approval card listens: someone typing must not approve by accident
SPLIT = 0.15     # over a slow line an Esc sequence can arrive in two parts: what follows an Esc this fast belongs to it
MOUSE = re.compile(r"\[<\d+;\d+;\d+[Mm]")
OPENED, CLOSED = "  ▾", "  ▸"
HELP = """## Keys

| Key | What it does |
|---|---|
| Enter | send; while a task runs, your message reaches it at its next step |
| Alt+Enter or Ctrl+J | new line |
| Esc | stop the task |
| PgUp, PgDn, mouse wheel | scroll |
| Ctrl+O | open another chat |
| Ctrl+E | show or fold the steps |
| Ctrl+T | show or fold the thinking |
| Ctrl+D | leave; a running task goes on |

Click a line with ▸ to open just that one; buttons and lists can be clicked too. To select text with the mouse, hold Shift.

## Commands

""" + "\n".join(f"- `{c}` {d}" for c, d in COMMANDS) + "\n\nEverything else Zazen can do from a terminal: `zazen help`."


def enso(cols=26, rows=11):
    """The app's mark: one brush stroke, open at the upper right, drawn with braille dots."""
    w, h, dots = cols * 2, rows * 4, {}
    cx, cy, r = w / 2, h / 2, h / 2 - 3
    for i in range(1500):
        f = i / 1500
        a = math.radians(-50 - 318 * f)                    # against the clock from the opening
        thick = 0.5 + 3.4 * math.sin(math.pi * min(1, f * 1.06)) ** 0.7 * (1 - 0.35 * f)
        for k in range(8):
            d = r + (k / 7 - 0.5) * thick
            x, y = int(cx + d * math.cos(a)), int(cy - d * math.sin(a))
            if 0 <= x < w and 0 <= y < h:
                bit = (0x01, 0x02, 0x04, 0x40)[y % 4] if x % 2 == 0 else (0x08, 0x10, 0x20, 0x80)[y % 4]
                dots[y // 4, x // 2] = dots.get((y // 4, x // 2), 0) | bit
    return ["".join(chr(0x2800 + dots[y, x]) if (y, x) in dots else " " for x in range(cols)) for y in range(rows)]


def span(sec):
    s = int(sec)
    return f"{s}s" if s < 60 else f"{s // 60}m {s % 60:02d}s" if s < 3600 else f"{s // 3600}h {s % 3600 // 60}m"


def base(p):
    return re.split(r"[\\/]", str(p or "").rstrip("\\/"))[-1]


def one(s):
    return " ".join(clean(s).split())


def turns(msgs, live):
    """A question, the work done for it, the answer and what follows it; split as in the app (Transcript.tsx, toTurns)."""
    out, user, items = [], None, []

    def close(running):
        plain = [i for i, (_n, m) in enumerate(items) if m.get("role") != "user" and not m.get("kind") and (m.get("content") or m.get("error"))]
        at = plain[-1] if plain and not running else None
        if user or items:
            after = [] if at is None else [e for e in items[at + 1:] if e[1].get("kind") in ("changes", "task_done", "factcheck")]
            out.append((user, [e for i, e in enumerate(items) if i != at and e not in after], None if at is None else items[at], after))
    for n, m in enumerate(msgs):
        if m.get("role") == "user" and not m.get("interjection"):
            close(False)
            user, items = (n, m), []
        else:
            items.append((n, m))
    close(live)
    return out


class Commands(Completer):
    files = PathCompleter(expanduser=True)

    def get_completions(self, doc, event):
        text = doc.text_before_cursor
        if text.startswith("/attach "):
            yield from self.files.get_completions(Document(text[8:]), event)
        elif re.fullmatch(r"/\w*", text):
            for c, d in COMMANDS:
                if c.startswith(text):
                    yield Completion(c, -len(text), display_meta=d)


class Transcript(UIControl):
    """The chat. It scrolls itself: only the lines on screen are handed to the terminal."""

    def __init__(self, ui):
        self.ui, self.top, self.follow, self.lines, self.height = ui, 0, True, [], 1

    def create_content(self, w, h):
        self.height = h = h or 1
        self.lines = self.ui.render(w)
        last = max(0, len(self.lines) - h)
        self.top = last if self.follow else min(self.top, last)
        self.follow = self.top >= last
        seen = self.lines[self.top:self.top + h]
        return UIContent(lambda i: seen[i][0] if i < len(seen) else [], line_count=h, show_cursor=False)

    def scroll(self, by):
        self.follow = False
        self.top = max(0, min(self.top + by, max(0, len(self.lines) - self.height)))

    def mouse_handler(self, e):
        if e.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
            self.scroll(-3 if e.event_type == MouseEventType.SCROLL_UP else 3)
        elif e.event_type == MouseEventType.MOUSE_UP:
            i = self.top + e.position.y
            key = self.lines[i][1] if i < len(self.lines) else None
            if not key:
                return NotImplemented
            self.follow = False
            self.ui.open ^= {key}
        else:
            return NotImplemented


class Clicks(FormattedTextControl):
    """Text with places to click: spots() -> [(line, from column, to column, what to do)]. The wheel scrolls the chat."""

    def __init__(self, text, ui, spots):
        super().__init__(text)
        self.ui, self.spots = ui, spots

    def mouse_handler(self, e):
        if e.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
            return self.ui.view.mouse_handler(e)
        if e.event_type == MouseEventType.MOUSE_UP:
            for row, a, b, do in self.spots():
                if row == e.position.y and a <= e.position.x < b:
                    return do()
        return NotImplemented


class Picker:
    """A list to choose from, filtered as you type."""

    def __init__(self, title, rows, pick, now=None):
        self.title, self.rows, self.pick = title, rows, pick                     # rows: (value, text, detail)
        self.at = next((i for i, r in enumerate(rows) if r[0] == now), 0)
        self.now = now

    def hits(self, q):
        q = q.lower()
        return [r for r in self.rows if q in f"{r[1]} {r[2]}".lower()]


class UI:
    def __init__(self, base_url, chat=None, thinking=True, input=None, output=None, full=True, paint=True):
        self.base, self.cid = base_url, chat
        self.conv, self.threads, self.settings, self.models = None, [], {}, []
        self.status, self.tps, self.ctx = {}, {}, {}
        self.open, self.details, self.thinking = set(), False, thinking
        self.cache, self.toast, self.toast_until, self.atts = {}, "", 0, []
        self.cards, self.decided, self.choice, self.quiet_from = [], set(), 0, 0
        self.picker, self.help, self.up, self.why, self.draft, self.sending = None, False, False, "", None, False
        self.started, self.quit_at = time.time(), 0
        self.session, self.busy = None, set()
        self.esc, self.half, self.spots = None, 0, []
        self.view = Transcript(self)
        try:
            hist = FileHistory(paths.data("cli_history.txt"))
        except OSError:
            hist = InMemoryHistory()
        self.input = Buffer(multiline=True, completer=Commands(), complete_while_typing=True, history=hist, on_text_changed=self.unsplit)
        self.filter = Buffer(multiline=False, on_text_changed=self.filtered)
        self.app = Application(layout=self.layout(), key_bindings=self.keys(), style=look(full, paint),
                               color_depth=ColorDepth.from_env() or (ColorDepth.DEPTH_24_BIT if full else None), full_screen=True, mouse_support=True,
                               input=input, output=output, min_redraw_interval=0.04, enable_page_navigation_bindings=False)
        self.app.ttimeoutlen = self.app.timeoutlen = 0.1    # Esc works at once
        if isinstance(self.app.output, Vt100_Output):       # clicks and the wheel, not every movement of the mouse
            raw = self.app.output.write_raw
            self.app.output.enable_mouse_support = lambda: raw("\x1b[?1000h\x1b[?1006h")
            self.app.output.disable_mouse_support = lambda: raw("\x1b[?1006l\x1b[?1003l\x1b[?1000l")

    # ------------------------------------------------------------------------------------------------ what is shown
    def row(self):
        return next((t for t in self.threads if t["id"] == self.cid), {})

    def running(self):
        return bool(self.row().get("running") or (self.conv or {}).get("running")) if self.cid else self.sending

    def agent(self):
        return self.settings.get("agent") or {}

    def layout(self):
        W = lambda fn, **k: Window(FormattedTextControl(fn), **k)
        idle = Condition(lambda: not self.cards and not self.picker)
        prompt = ConditionalProcessor(AfterInput(lambda: [("class:faint", self.placeholder())]), Condition(lambda: not self.input.text))
        box = lambda left, right: W(lambda: [("class:line", left + "─" * max(0, self.cols() - 2) + right)], height=1)
        tall = lambda: min(8, max(1, self.input_rows()))
        side = lambda ch: W(lambda: [("class:line", (ch + "\n") * tall())], width=2, height=tall)
        composer = HSplit([
            box("╭", "╮"),
            VSplit([side("│ "), W(lambda: [("class:info" if self.running() else "class:text", "› ")], width=2, height=tall),
                    Window(BufferControl(self.input, input_processors=[prompt]), wrap_lines=True, dont_extend_height=True,
                           height=tall), side(" │")]),
            box("╰", "╯"),
            W(self.composer_info, height=1)])
        self.w_input = composer.children[1].children[2]
        self.w_filter = Window(BufferControl(self.filter, input_processors=[ConditionalProcessor(
            AfterInput([("class:faint", "type to filter")]), Condition(lambda: not self.filter.text))]), height=1, style="class:panel")
        pick = HSplit([W(self.picker_head, height=1, style="class:panel"),
                       VSplit([Window(width=2, char=" ", style="class:panel"), self.w_filter]),
                       Window(Clicks(self.picker_rows, self, lambda: self.spots), height=lambda: min(14, max(1, len(self.picker.rows) if self.picker else 1)), style="class:panel"),
                       W(lambda: [("class:faint", "  Enter choose   Esc close")], height=1, style="class:panel")])
        body = HSplit([
            W(self.header, height=1), W(lambda: [("class:line", "─" * self.cols())], height=1),
            VSplit([Window(width=2), Window(self.view), Window(width=2)]),
            ConditionalContainer(W(self.activity, height=1), Condition(lambda: self.running() or time.time() < self.toast_until)),
            ConditionalContainer(Window(Clicks(self.menu_rows, self, lambda: self.spots), height=lambda: len(self.menu()), style="class:panel"),
                                 idle & Condition(lambda: bool(self.menu()))),
            ConditionalContainer(composer, idle),
            ConditionalContainer(Window(Clicks(self.card, self, lambda: self.spots), dont_extend_height=True, height=lambda: self.card_height()),
                                 Condition(lambda: self.cards and not self.picker)),
            ConditionalContainer(pick, Condition(lambda: bool(self.picker))),
            W(self.footer, height=1)], style="class:screen")
        return Layout(body, focused_element=self.w_input)

    def cols(self):
        return self.app.output.get_size().columns if hasattr(self, "app") else 80

    def input_rows(self):
        n = max(10, self.cols() - 7)
        return sum(1 + max(0, width([("", ln)])) // n for ln in self.input.text.split("\n"))

    def placeholder(self):
        far = ((self.conv or {}).get("machine") or {}).get("name")
        return "Add a message; the agent reads it at its next step" if self.running() else f"Continue this on {far}…" if far \
            else "Ask a follow-up, or give the next task" if self.cid else "Give the agent a task…  (/ for commands)"

    def bar(self, left, right, gap=2):
        n = self.cols() - gap
        left = cut(left, n - width(right) - 1) if n - width(right) > 12 else cut(left, n)
        room = n - width(left) - width(right)
        return left + ([("", " " * room)] + right if room > 0 else [])

    def header(self):
        far = (self.conv or {}).get("machine") or {}
        title = one(self.row().get("title") or (self.conv or {}).get("title") or "New chat") if self.cid else "New chat"
        return self.bar([("class:text", "  ◯ "), ("class:muted", "Z A Z E N"), ("class:faint", "  /  "), ("class:head", title)],
                        [("class:info", one(" · ".join(x for x in (far.get("name"), far.get("ran")) if x)))] if far else [])

    def activity(self):
        if time.time() < self.toast_until:
            return [("class:warn", "  " + self.toast)]
        text = "" if self.cards else one(self.status.get(self.cid) or "")
        spin = "●" if STILL else SPIN[int(time.time() * 10) % len(SPIN)]
        word = "Waiting for you" if self.cards else "Meditating"
        return cut([("class:warn" if self.cards else "class:info", f"  {spin} "), ("class:muted", word), ("class:faint", f" · {text}" if text else "")], self.cols() - 2)

    def composer_info(self):
        a = self.agent()
        tier = "read" if a.get("plan_mode") else str(a.get("permissions") or "ask")
        name = next((t[1] for t in TIERS if t[0] == tier), tier)
        left = [("class:muted", f"  Agent   effort {a.get('effort') or 'auto'}   "),
                ("class:warn" if tier == "auto" else "class:bad" if tier == "bypass" else "class:muted", name)]
        if self.atts:
            left = [("class:info", "  + " + ", ".join(base(p) for p in self.atts) + "  "), ("class:faint", "/attach again to remove")]
        return self.bar(left, [("class:faint", "Enter send   Alt+Enter new line" if not self.running() else "Enter add   Esc stop")])

    def footer(self):
        far = (self.conv or {}).get("machine") or {}
        out = [("class:muted", "  " + one(far.get("ran") or far.get("name") or base(self.agent().get("model")) or "no model yet: zazen setup"))]
        c = self.ctx.get(self.cid) or (self.conv or {}).get("ctx") or {}
        if c.get("max"):
            f = min(1, c.get("used", 0) / c["max"])
            n = round(f * 10)
            out += [("", "  "), ("class:warn" if f > .8 else "class:info", "━" * n), ("class:line", "━" * (10 - n)), ("class:faint", f" {f:.0%} of {c['max'] // 1024}k")]
        if not self.up:
            out += [("class:bad", "  reconnecting…" if self.started + 3 < time.time() else "")]
        if self.running():
            if self.tps.get(self.cid):
                out += [("class:faint", "   "), ("class:text", f"{self.tps[self.cid]:.1f}"), ("class:faint", " tok/s")]
            if self.row().get("run_started"):
                out += [("class:faint", "   " + span(max(0, time.time() - self.row()["run_started"])))]
        elsewhere = sum(1 for t in self.threads if t.get("waiting") and t["id"] != self.cid and t.get("parent") != self.cid)
        right = [("class:warn", f"{elsewhere} other chat{'s' * (elsewhere > 1)} waiting  ")] if elsewhere else []
        return self.bar(out, right + ([("class:faint", "↓ End: newest   ")] if not self.view.follow else []) + [("class:faint", "^O chats   ^E steps   /help")])

    def render(self, w):
        """The whole chat as [(line, key of what a click opens)]. A message is laid out again only when it changed."""
        if self.help:
            return [(ln, None) for ln in [[], *markdown(HELP, w), []]]
        if not self.conv or not self.conv.get("messages"):
            return self.welcome(w)
        out, seen = [], set()
        msgs, live = self.conv["messages"], self.running()
        groups = turns(msgs, live)
        for g, (user, work, answer, after) in enumerate(groups):
            now = live and g == len(groups) - 1
            if user:
                out += self.block(user, w, seen, "user")
            if work:
                key = f"run{user[0] if user else 0}"
                shown = (key in self.open) != (now or self.details)
                out.append((self.work_line(work, answer, now, shown, w), key))
                if shown:
                    for e in work:
                        for ln, k in self.block(e, w - 4, seen, "work", now and e is work[-1]):
                            out.append(([("class:line", "  │ ")] + ln, k))
                out.append(([], None))
            if answer:
                out += self.block(answer, w, seen, "answer")
            for e in after:
                out += self.block(e, w, seen, "after")
        self.cache = {k: v for k, v in self.cache.items() if k in seen}
        return out

    def welcome(self, w):
        h = self.view.height
        art = enso() if h > 17 and w > 40 else []
        lines = [[("class:muted", ln)] for ln in art] + [[], [("class:head", "What should we work on?")], [],
                                                       [("class:faint", "/ commands    ^O chats    ^D leave")]]
        if self.why:
            lines += [[], *[[("class:bad", ln)] for ln in self.why.splitlines()]]
        return [([], None)] * max(0, (h - len(lines)) // 2) + [([("", " " * max(0, (w - width(ln)) // 2))] + ln if ln else [], None) for ln in lines]

    def work_line(self, work, answer, now, shown, w):
        st = (answer[1].get("stats") if answer else None) or {}
        tools = [m for _n, m in work if m.get("kind") == "tool"]
        failed = sum(1 for m in tools if (m.get("tool") or {}).get("ok") is False)
        steps, calls = st.get("steps") or sum(1 for _n, m in work if m.get("role") != "user" and not m.get("kind")), st.get("tool_calls") or len(tools)
        bad = bool(answer and (answer[1].get("error") or (answer[1].get("content") or "").strip() == "(stopped)"))
        head = "Working" if now else f"Worked {span(st['seconds'])}" if st.get("seconds") is not None else "Worked" if calls or not steps else "Thought it through"
        text = " · ".join([head] + [f"{n} {what}{'s' * (n != 1)}" for n, what in ((steps, "step"), (calls, "tool")) if n])
        mark, tone = ("●", "info") if now else ("✗", "bad") if bad else ("✓", "warn" if failed else "ok")
        return cut([(f"class:{tone}", mark + " "), ("class:muted", text)] + ([("class:warn", f"  {failed} failed")] if failed else [])
                   + [("class:faint", OPENED if shown else CLOSED)], w)

    def block(self, entry, w, seen, where, last=False):
        n, m = entry
        key = f"m{n}"
        flags = (where, last, key in self.open, self.details, self.thinking)
        slot = (n, where)
        seen.add(slot)
        old = self.cache.get(slot)
        streaming = bool(m.get("streaming")) and last
        if old and old[0] is m and old[1] == w and old[2] == flags and not streaming:
            return old[3]
        lines = self.message(n, m, w, where, key, streaming)
        self.cache[slot] = (m, w, flags, lines)
        return lines

    def message(self, n, m, w, where, key, live):
        P = lambda lines, k=None: [(ln, k) for ln in lines]
        kind, text = m.get("kind"), m.get("content") or ""
        if m.get("role") == "user":
            names = "  ".join("+ " + base(a.get("name")) for a in m.get("attachments") or [])
            body = wrap([("class:user", clean(text))], min(w - 8, 100))
            size = max([width(ln) for ln in body] + [width([("", names)])]) + 4
            pad = [("", " " * max(0, w - size))]
            late = "sent while it was working"
            out = [[("", " " * max(0, w - len(late))), ("class:faint", late)]] if m.get("interjection") else []
            out += [pad + [("class:user", "  ")] + fill([("class:user class:info", names)], size - 2, "class:user")] if names else []
            return P(out + [pad + [("class:user", "  ")] + fill(ln, size - 2, "class:user") for ln in body] + [[]])
        if kind == "tool":
            return self.tool(m.get("tool") or {}, w, key)
        out = []
        think = clean(m.get("thinking")).strip()
        if think:
            busy = live and not text.strip()
            shown = (key in self.open) != (self.thinking and (busy or self.details))
            out.append(([("class:info" if busy else "class:faint", "∴ "), ("class:muted", "Thinking" if busy else "Reasoning"), ("class:faint", OPENED if shown else CLOSED)], key))
            if shown:
                body = wrap([("class:faint", think)], w, [("class:line", "│ ")], [("class:line", "│ ")])
                out += P(body[-10:] if busy else body)     # while it thinks, the newest lines are what matters
            out.append(([], None))
        if kind in ("draft", "plan", "interpretation", "factcheck", "changes", "task_done") or kind and not text:
            return out + self.note(m, kind, w, key)
        if text.strip():
            tail = ""
            if live and not STILL and len(text) > 8 and text[-4:].isalnum():      # the app's decode effect: letters settle as they arrive
                text, tail = text[:-4], "".join(random.choice(GLYPHS) for _ in range(4))
            style = "class:bad" if m.get("error") else ""
            lines = markdown(text, w)
            if tail:
                lines[-1] = cut(lines[-1] + [("class:scr", tail)], w)
            if style:
                lines = [[(style, t) for _s, t in ln] for ln in lines]
            elif where == "work":
                lines = [[(s.replace("class:text", "class:muted"), t) for s, t in ln] for ln in lines]
            out += P(lines) + [([], None)]
        return out

    def note(self, m, kind, w, key):
        """The cards that are neither text nor a tool: one line, and more on a click."""
        text, shown, more = m.get("content") or "", key in self.open, []
        if kind == "changes":
            files = m.get("files") or {}
            head = f"{len(files)} file{'s' * (len(files) != 1)} changed" + (" (undone)" if m.get("undone") else "")
            rows = [[("class:faint", "  " + str(how)[:8].ljust(9)), ("class:text", clean(p))] for p, how in files.items()]
            return [([("class:muted", "± " + head)], None)] + [(cut(r, w), None) for r in rows[:12]] + [([], None)]
        if kind == "factcheck":
            items = m.get("items") or []
            good = sum(1 for i in items if i.get("ok"))
            head, tone = f"Fact check · {m.get('ok', good)} of {m.get('total', len(items))} verified", "ok" if good == len(items) else "warn"
            more = [("✓ " if i.get("ok") else "✗ ") + str(i.get("claim")) for i in items]
        elif kind == "interpretation":
            head, tone = "Understood as  " + one(text), "muted"
            more = [text, *(m.get("constraints") or []), *(m.get("conditions") or []), str(m.get("ambiguity") or "")]
        elif kind == "plan":
            head, tone, more = "Planning the approach" if m.get("streaming") else "Approach", "muted", [text]
        elif kind == "draft":
            head, tone, more = "Draft answer, revised after checks", "muted", [text]
        elif kind == "task_done":
            head, tone, more = "Task finished: " + one(m.get("title") or text), "ok", [text]
        else:
            return []
        out = [(cut([(f"class:{tone}", "◇ "), ("class:muted", head)], w - 3) + ([("class:faint", OPENED if shown else CLOSED)] if any(more) else []), key)]
        if shown:
            out += [(ln, None) for t in more if t for ln in markdown(t, w)]
        return out + [([], None)]

    def tool(self, t, w, key):
        d = t.get("display") or {}
        ty, name, wait = d.get("type"), t.get("name") or "", t.get("result") is None
        opened = (key in self.open) != self.details
        what, right, body = "", "", []
        label = name.replace("_", " ")
        if name == "powershell" or ty in ("terminal", "bg"):
            label, what = d.get("shell") or osproc.SHELL_TOOL, d.get("command") or t.get("desc")
            right = f"exit {d['exit']}" if d.get("exit") not in (None, 0) else ""
        elif ty == "diff":
            label, what = ("New file" if d.get("created") else "Edit") if d.get("pending") or wait else ("Created" if d.get("created") else "Edited"), base(d.get("path"))
            right = f"+{d.get('added') or 0} −{d.get('removed') or 0}"
        elif ty in ("file", "document", "image"):
            label, what = "Read", base(d.get("path"))
            right = f"lines {d.get('start')}–{d.get('end')} of {d.get('total')}" if ty == "file" else ""
        elif ty == "table":
            label, what = "Query", d.get("sql")
        elif ty == "browser":
            label, what = "Browser", f"{d.get('action')} {d.get('detail') or d.get('url') or ''}"
        elif ty == "draft":
            label, what = "Writing", f"{base(d.get('target')) or label}  {d.get('chars') or 0:,} characters"
        elif ty == "python":
            label, what = "Python", (d.get("code") or "").strip().split("\n")[0]
        else:
            what = t.get("desc") or ""
        mark, tone = ("!", "warn") if t.get("awaiting") else (("●", "info") if wait else ("✓", "ok") if t.get("ok") else ("✗", "bad"))
        head = [(f"class:{tone}", mark + " "), ("class:text class:strong", one(label)), ("class:muted", " " + one(what) if one(what) else "")]
        tail = [("class:faint", f"  {right}  " if right else "  ") if ty != "diff" else ("class:muted", f"  {right}  "), ("class:faint", (OPENED if opened else CLOSED).strip())]
        out = [(cut(head, w - width(tail)) + tail, key)]
        inner = w - 2
        if ty == "diff" and (d.get("diff") or "").strip():
            rows, left = diff(d["diff"], inner, 400 if opened else 40 if t.get("awaiting") else 12)
            body = rows + ([[("class:faint", f"… {left} more lines")]] if left else [])
        else:
            text = clean(d.get("output") if ty in ("terminal", "python") else "").strip("\n") or ("" if t.get("ok") or wait else clean(t.get("result")).strip())
            if opened:
                src = [clean(d["code"])] if ty == "python" and d.get("code") else [clean(d["command"])] if ty == "terminal" and ("\n" in (d.get("command") or "") or width(head) > w - width(tail)) else []
                body = [ln for s in src for ln in wrap([("class:text", s)], inner)]
                text = text or clean(t.get("result")).strip("\n")
            rows = [ln for s in text.split("\n") for ln in wrap([("class:muted", s)], inner)] if text else []
            keep = 400 if opened else 6
            body += ([[("class:faint", f"… {len(rows) - keep} lines above")]] if len(rows) > keep else []) + rows[-keep:]
        return out + [([("class:line", "  ")] + ln, None) for ln in body] + [([], None)]

    # ------------------------------------------------------------------------------------------------ approvals
    def buttons(self, t):
        rule = (t.get("approval") or {}).get("rule_label")
        return [("once", "Allow once", "y"), ("session", "Allow for this chat", "s")] + ([("always", f"Always: {one(rule)[:40]}", "a")] if rule else []) + [("deny", "Deny", "n")]

    def card_lines(self):
        cid, t = self.cards[0]
        w = self.cols() - 4
        d, ap = t.get("display") or {}, t.get("approval") or {}
        name = (d.get("shell") or osproc.SHELL_TOOL) if t.get("name") == "powershell" else str(t.get("name")).replace("_", " ")
        out = [[("class:warn", "! "), ("class:head", "Allow this?  "), ("class:text", one(name))] + ([("class:muted", "  asked by a sub-task")] if cid != self.cid else [])]
        rows = [ln for s in clean(d.get("command") or t.get("desc")).strip().split("\n") for ln in wrap([("class:text", s)], w - 2)]
        room = max(4, self.app.output.get_size().rows // 2 - 6)
        out += [[("", "  ")] + ln for ln in rows[:room]] + ([[("class:warn", f"  … {len(rows) - room} more lines: scroll up, or Ctrl+E, to read all of it")]] if len(rows) > room else [])
        for warn in ap.get("warnings") or []:
            out += [ln for ln in wrap([("class:warn", clean(warn))], w, [("", "  ")], [("", "  ")])]
        out.append([])
        ready, bar, self.spots = self.ready(), [], []
        for i, (v, label, k) in enumerate(self.buttons(t)):
            on = i == self.choice and ready
            b = [("class:button.on" if on else "class:button", f"{'›' if on else ' '}{label} "), ("class:faint", f" {k}   ")]
            if width(bar) + width(b) > w:
                out.append(bar)
                bar = []
            x = width(bar) + 2                             # the frame: one line above, two columns to the left
            self.spots.append((len(out) + 1, x, x + width(b[:1]), lambda v=v: self.app_task(self.decide(v)) if self.ready() else None))
            bar += b
        return out + [bar] + ([[("class:faint", f"{len(self.cards) - 1} more waiting")]] if len(self.cards) > 1 else [])

    def card(self):
        w = self.cols() - 4
        frags = [("class:warn", "╭" + "─" * (w + 2) + "╮\n")]
        for ln in self.card_lines():
            frags += [("class:warn", "│")] + [("class:panel " + s, x) for s, x in [("", " "), *fill(ln, w), ("", " ")]] + [("class:warn", "│\n")]
        return frags + [("class:warn", "╰" + "─" * (w + 2) + "╯")]

    def card_height(self):
        return len(self.card_lines()) + 2 if self.cards else 0

    def ready(self):
        return time.time() - self.quiet_from > GUARD

    def set_cards(self, cid, msgs):
        """The approvals a chat (this one or one of its sub-tasks) waits for now."""
        had = bool(self.cards)
        rest = [c for c in self.cards if c[0] != cid]
        mine = [(cid, m["tool"]) for m in msgs if (m.get("tool") or {}).get("awaiting") and ((m["tool"].get("approval") or {}).get("call_id"))
                and m["tool"]["approval"]["call_id"] not in self.decided]
        first = self.cards[0][1]["approval"]["call_id"] if had else None
        self.cards = sorted(rest + mine, key=lambda c: c[1]["approval"]["call_id"] != first)       # the one on screen stays
        if self.cards and self.cards[0][1]["approval"]["call_id"] != first:
            self.choice, self.quiet_from = 0, time.time()
            if not had and not self.picker:
                self.app.output.bell()

    async def decide(self, decision):
        if not self.cards:
            return
        _cid, t = self.cards.pop(0)
        call = t["approval"]["call_id"]
        self.decided.add(call)
        self.choice, self.quiet_from = 0, time.time()
        try:
            await self.post("/api/approve", {"call_id": call, "decision": decision})
        except Exception as e:
            self.decided.discard(call)
            self.say(f"That didn't arrive: {e}")
            await self.load(self.cid)

    # ------------------------------------------------------------------------------------------------ keys
    def on_esc(self, act):
        """Act on Esc, unless more follows so fast that it was the first part of a longer sequence."""
        async def later():
            await asyncio.sleep(SPLIT)
            self.esc = None
            act()
            self.app.invalidate()
        self.no_esc()
        self.esc = self.app.create_background_task(later())

    def no_esc(self):
        if self.esc:
            self.esc.cancel()
            self.esc = None

    def unsplit(self, buf):
        """The rest of a split sequence arrives as if typed: it doesn't belong in the text, nor was its Esc a real one."""
        at = buf.cursor_position
        head, tail = buf.text[:at], buf.text[at:]
        clean_ = MOUSE.sub("", head)
        if self.esc and re.search(r"\[[<\d;?]*$", head):
            self.no_esc()
            self.half = time.time()
        elif time.time() - self.half < 1:
            clean_ = re.sub(r"\[[<\d;?]*[A-Za-z~]$", "", clean_)
        if clean_ != head:
            self.half = 0
            buf.set_document(Document(clean_ + tail, len(clean_)), bypass_readonly=True)

    def filtered(self, buf):
        self.unsplit(buf)
        if self.picker:
            self.picker.at = 0

    def keys(self):
        kb = KeyBindings()
        card = Condition(lambda: bool(self.cards) and not self.picker)
        pick = Condition(lambda: bool(self.picker))
        write = ~card & ~pick
        run = self.app_task

        @kb.add("enter", filter=write)
        def _(e):
            b = self.input
            if b.complete_state and b.complete_state.current_completion and not b.text.startswith("/attach "):
                b.apply_completion(b.complete_state.current_completion)
            elif re.fullmatch(r"/\w+", b.text) and b.complete_state and b.complete_state.completions and b.text not in dict(COMMANDS):
                b.apply_completion(b.complete_state.completions[0])
            text = b.text.strip()
            if text or self.atts:
                b.append_to_history()
                b.reset()
                run(self.submit(text))

        @kb.add("escape", "enter", filter=write)
        @kb.add("c-j", filter=write)
        def _(e):
            self.input.insert_text("\n")

        @kb.add("tab", filter=write & has_completions)
        def _(e):
            self.input.complete_next()

        @kb.add("up", filter=write & ~has_completions)
        def _(e):
            self.input.auto_up()

        @kb.add("down", filter=write & ~has_completions)
        def _(e):
            self.input.auto_down()

        def leave():
            if self.picker:
                self.close_picker()
            elif self.cards:
                if self.ready():
                    run(self.stop())
            elif self.input.complete_state:
                self.input.cancel_completion()
            elif self.help:
                self.help = False
            elif self.running():
                run(self.stop())

        @kb.add("escape")
        def _(e):
            self.on_esc(leave)

        @kb.add("c-c")
        def _(e):
            if self.picker:
                self.close_picker()
            elif self.input.text and not self.cards:
                self.input.reset()
            elif self.running():
                run(self.stop())
            elif time.time() - self.quit_at < 2:
                e.app.exit()
            else:
                self.quit_at = time.time()
                self.say("Ctrl+C again to leave")

        @kb.add("c-d")
        def _(e):
            if not self.input.text or self.cards:
                e.app.exit()

        @kb.add("pageup")
        def _(e):
            self.view.scroll(-max(1, self.view.height - 2))

        @kb.add("pagedown")
        def _(e):
            self.view.scroll(max(1, self.view.height - 2))

        @kb.add("c-home")
        def _(e):
            self.view.scroll(-10 ** 9)

        @kb.add("c-end")
        @kb.add("end", filter=Condition(lambda: not self.input.text))
        def _(e):
            self.view.follow = True

        @kb.add("c-e")
        def _(e):
            self.details = not self.details
            self.open = {k for k in self.open if not k.startswith(("run", "m"))}

        @kb.add("c-t")
        def _(e):
            self.thinking = not self.thinking
            self.say(f"Thinking is {'shown while it is written' if self.thinking else 'folded'}")

        @kb.add("c-o", filter=~pick)
        def _(e):
            self.pick_chat()

        @kb.add("c-l")
        def _(e):
            e.app.renderer.clear()

        # ---- approval card. Every key restarts the quiet time until the card is ready
        def armed():
            if self.ready():
                return True
            self.quiet_from = time.time()
            return False

        @kb.add("<any>", filter=card)
        def _(e):
            if self.esc:
                self.no_esc()
            hit = next((v for v, _l, k in self.buttons(self.cards[0][1]) if k == e.data.lower()), None)
            if armed() and hit:
                run(self.decide(hit))

        @kb.add("enter", filter=card)
        def _(e):
            if armed():
                run(self.decide(self.buttons(self.cards[0][1])[self.choice][0]))

        @kb.add("left", filter=card)
        @kb.add("s-tab", filter=card)
        def _(e):
            self.choice = (self.choice - 1) % len(self.buttons(self.cards[0][1]))

        @kb.add("right", filter=card)
        @kb.add("tab", filter=card)
        def _(e):
            self.choice = (self.choice + 1) % len(self.buttons(self.cards[0][1]))

        @kb.add("up", filter=card)
        def _(e):
            self.view.scroll(-1)

        @kb.add("down", filter=card)
        def _(e):
            self.view.scroll(1)

        # ---- a list to choose from
        @kb.add("up", filter=pick)
        def _(e):
            self.picker.at = max(0, self.picker.at - 1)

        @kb.add("down", filter=pick)
        def _(e):
            self.picker.at = min(max(0, len(self.picker.hits(self.filter.text)) - 1), self.picker.at + 1)

        @kb.add("enter", filter=pick)
        def _(e):
            self.take(self.picker.at)
        return kb

    # ------------------------------------------------------------------------------------------------ lists
    def menu(self):
        """What the text typed so far can be completed to: (its place, completion), the part of the list that fits."""
        st = self.input.complete_state
        if not st or not st.completions:
            return []
        first = max(0, min((st.complete_index or 0) - 4, len(st.completions) - 8))
        return list(enumerate(st.completions))[first:first + 8]

    def menu_rows(self):
        st, out, self.spots = self.input.complete_state, [], []
        rows = self.menu()
        wide = max([width([("", one(c.display_text))]) for _i, c in rows] or [0])
        for y, (i, c) in enumerate(rows):
            s = "class:sel" if i == st.complete_index else ""
            ln = fill([(s, "    "), (s + " class:text", one(c.display_text))], wide + 7, s) + [(s + " class:muted", one(c.display_meta_text))]
            out += fill(ln, self.cols(), s) + [("", "\n")]
            self.spots.append((y, 0, self.cols(), lambda c=c: self.input.apply_completion(c)))
        return out[:-1]

    def take(self, at):
        p, hits = self.picker, self.picker.hits(self.filter.text)
        self.close_picker()
        if hits:
            self.app_task(p.pick(hits[min(at, len(hits) - 1)][0]))

    def picker_head(self):
        return [("class:head", f"  {self.picker.title}")] if self.picker else []

    def picker_rows(self):
        if not self.picker:
            return []
        hits, w, out = self.picker.hits(self.filter.text), self.cols(), []
        self.spots = [(i, 0, w, lambda i=i: self.take(first + i)) for i in range(min(14, len(hits)))]
        first = max(0, min(self.picker.at - 7, len(hits) - 14))
        for i, (v, text, detail) in enumerate(hits[first:first + 14], first):
            st = "class:sel" if i == self.picker.at else ""
            ln = [(st + " class:info", "  ● " if v == self.picker.now else "    "), (st + " class:text", one(text)), (st + " class:muted", "  " + one(detail))]
            out += fill(ln, w, st) + [("", "\n")]
        return out[:-1] or [("class:faint", "    nothing matches")]

    def choose(self, title, rows, pick, now=None):
        self.filter.reset()
        self.picker = Picker(title, rows, pick, now)
        self.app.layout.focus(self.w_filter)

    def close_picker(self):
        self.picker, self.quiet_from = None, time.time()
        self.app.layout.focus(self.w_input)

    def pick_chat(self):
        def ago(t):
            s = max(0, time.time() - (t or 0))
            return "now" if s < 60 else f"{s // 60:.0f} min ago" if s < 3600 else f"{s // 3600:.0f} h ago" if s < 86400 else f"{s // 86400:.0f} days ago"
        rows = [(t["id"], t["title"], " · ".join(x for x in ("needs approval" if t.get("waiting") else "running" if t.get("running") else ago(t.get("updated")), t.get("machine")) if x))
                for t in self.threads if not t.get("parent")]
        self.choose("Chats", [("", "New chat", ""), *rows], self.show, self.cid or "")

    # ------------------------------------------------------------------------------------------------ talking to the app
    def app_task(self, coro):
        async def guarded():
            try:
                await coro
            except Exception as e:
                self.say(str(e) or type(e).__name__)
            self.app.invalidate()
        t = asyncio.get_running_loop().create_task(guarded())
        self.busy.add(t)                                   # finished before the program ends: leaving must not lose a message
        t.add_done_callback(self.busy.discard)

    def say(self, text, secs=4):
        self.toast, self.toast_until = one(text), time.time() + secs
        self.app.invalidate()

    async def get(self, path):
        async with self.session.get(path) as r:
            b = await r.json()
            if r.status != 200:
                raise RuntimeError(b.get("error") or f"HTTP {r.status}")
            return b

    async def post(self, path, body):
        async with self.session.post(path, json=body) as r:
            b = await r.json()
            if r.status != 200:
                raise RuntimeError(b.get("error") or f"HTTP {r.status}")
            return b

    async def show(self, cid):
        self.help, self.cards, self.open, self.cache, self.view.follow = False, [], set(), {}, True
        self.cid, self.conv = cid or None, None
        if cid:
            await self.load(cid)

    async def load(self, cid):
        if not cid:
            return
        c = await self.get(f"/api/conv/{cid}")
        if cid != self.cid:
            return                                         # another chat was opened meanwhile
        self.conv = c
        self.set_cards(cid, c["messages"])
        for t in self.threads:
            if t.get("parent") == cid and t.get("waiting"):
                await self.sub(t["id"])

    async def sub(self, cid):
        c = await self.get(f"/api/conv/{cid}")
        if c.get("parent") == self.cid:
            self.set_cards(cid, c["messages"])

    async def refresh(self):
        s = await self.get("/api/state")
        self.settings, self.threads, self.models = s["settings"], s["threads"], s["models"]

    async def submit(self, text):
        word, _, rest = text.partition(" ")
        if word in dict(COMMANDS) or word in ("/exit", "/q", "/?", "/resume"):
            return await self.command(word, rest.strip())
        if re.fullmatch(r"/[a-z]+", text) and text != "/comfort":
            return self.say(f"{text} isn't a command; /help lists them")
        self.help, self.view.follow = False, True
        atts, self.atts, self.sending = self.atts, [], True
        try:
            r = await self.post("/api/send", {"text": text, "conv_id": self.cid, "mode": "agent",
                                              "attachments": [{"name": base(p), "path": p} for p in atts]})
        except Exception:
            self.atts = atts                               # nothing typed is lost
            if not self.input.text:
                self.input.text = text
            raise
        finally:
            self.sending = False
        if r["conv_id"] != self.cid:
            await self.show(r["conv_id"])
        elif not self.up:
            await self.load(self.cid)

    async def stop(self):
        if self.cid and self.running():
            await self.post("/api/stop", {"conv_id": self.cid})
            self.say("Stopping…", 2)

    async def save(self, **agent):
        async with self.session.put("/api/settings", json={"agent": agent}) as r:
            b = await r.json()
        if r.status != 200 or b.get("warning"):
            raise RuntimeError(b.get("warning") or b.get("error") or f"HTTP {r.status}")
        self.settings = b["settings"]

    async def command(self, word, rest):
        a = self.agent()
        if word in ("/quit", "/exit", "/q"):
            self.app.exit()
        elif word == "/new":
            await self.show(None)
        elif word in ("/chats", "/resume"):
            self.pick_chat()
        elif word in ("/help", "/?"):
            self.help, self.view.follow, self.view.top = True, False, 0
        elif word == "/stop":
            await self.stop() if self.running() else self.say("Nothing is running")
        elif word == "/details":
            self.details = not self.details
        elif word == "/thinking":
            self.thinking = not self.thinking
            self.say(f"Thinking is {'shown while it is written' if self.thinking else 'folded'}")
        elif word == "/compact":
            if not self.cid:
                return self.say("This chat is empty")
            await self.post("/api/send", {"text": "/compact", "conv_id": self.cid, "mode": "agent"})
        elif word == "/copy":
            text = next((m["content"] for m in reversed((self.conv or {}).get("messages") or []) if m.get("role") == "assistant" and not m.get("kind") and m.get("content")), "")
            if text:
                copy(self.app.output, text)
            self.say("Copied the last answer" if text else "There is no answer yet")
        elif word == "/attach":
            p = os.path.abspath(os.path.expanduser(rest.strip("\"' "))) if rest else ""
            if not rest:
                self.input.insert_text("/attach ")
            elif not os.path.isfile(p):
                self.say(f"No file {p}")
            else:
                self.atts = [x for x in self.atts if x != p] if p in self.atts else self.atts + [p]
        elif word == "/model":
            async def use(name):
                if name not in self.models:
                    raise RuntimeError(f"No model named {name}")
                await self.save(model=name, backend="llama")
                self.say(f"Model: {base(name)}")
            await use(rest) if rest else self.choose("Model", [(m, base(m), "") for m in self.models], use, a.get("model"))
        elif word == "/effort":
            async def effort(v):
                if v not in dict(EFFORT):
                    raise RuntimeError("Effort is " + ", ".join(dict(EFFORT)))
                await self.save(effort=v)
            await effort(rest) if rest else self.choose("Effort", [(v, v, d) for v, d in EFFORT], effort, a.get("effort") or "auto")
        elif word == "/permissions":
            async def tier(v):
                if v not in [t[0] for t in TIERS]:
                    raise RuntimeError("Permissions are " + ", ".join(t[0] for t in TIERS))
                await self.save(**({"plan_mode": True} if v == "read" else {"plan_mode": False, "permissions": v}))
            now = "read" if a.get("plan_mode") else str(a.get("permissions") or "ask")
            await tier(rest) if rest else self.choose("Permissions, for all of this app's chats", TIERS, tier, now)

    async def event(self, e):
        kind, cid = e.get("t"), e.get("conv")
        if kind == "msgs" and cid == self.cid and self.conv:
            msgs = self.conv["messages"][:e["len"]]
            for i, m in sorted((int(k), v) for k, v in e["upd"].items()):
                if i > len(msgs):
                    return await self.load(cid)            # something was missed
                msgs[i:i + 1] = [m]
            self.conv["messages"] = msgs
            self.set_cards(cid, msgs)
        elif kind == "threads":
            self.threads = e["threads"]
            self.synced()
        elif kind == "thread_upd":
            new = {t["id"]: t for t in e["threads"]}
            self.threads = [new.pop(t["id"], t) for t in self.threads]
            self.threads = [*new.values(), *self.threads]
            self.synced()
        elif kind == "status":
            self.status[cid] = e.get("text")
        elif kind == "slow_model":
            if not self.cid or cid == self.cid:
                self.say(slow_model(e, brief=True), 30)
        elif kind == "tps":
            self.tps[cid] = e.get("tps") or 0
        elif kind == "ctx":
            self.ctx[cid] = e
        elif kind == "settings":
            self.settings = e["settings"]
        elif kind == "run_end":
            self.status[cid] = ""
            if cid == self.cid:
                await self.load(cid)
        elif kind == "approval" and cid != self.cid and self.cid:
            await self.sub(cid)

    def synced(self):
        row = self.row()
        if self.conv and row:
            self.conv["running"] = row.get("running")
            if self.conv.get("machine") and row.get("ran"):
                self.conv["machine"]["ran"] = row["ran"]
        gone = {t["id"] for t in self.threads if not t.get("waiting")}
        self.cards = [c for c in self.cards if c[0] == self.cid or c[0] not in gone]        # answered somewhere else

    async def feed(self):
        import aiohttp
        while True:
            try:
                async with self.session.ws_connect("/ws", heartbeat=25, max_msg_size=0) as ws:
                    await self.refresh()
                    await self.load(self.cid)
                    self.up = True
                    self.app.invalidate()
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            await self.event(json.loads(msg.data))
                            self.app.invalidate()
            except (aiohttp.ClientError, OSError, RuntimeError, asyncio.TimeoutError, ValueError) as e:
                self.why = "" if self.up else str(e)
            self.up = False
            self.app.invalidate()
            await asyncio.sleep(1.5)

    async def tick(self):
        """Moves the spinner and the clock, and arms a new approval card. Quiet when nothing changes."""
        was = 0
        while True:
            await asyncio.sleep(0.1 if not STILL else 0.5)
            now = self.running() or self.toast_until > time.time() or bool(self.cards)
            if now or was:
                self.app.invalidate()
            was = now

    async def run(self):
        import aiohttp
        if os.name != "nt":                                # ended from outside: still give the terminal back in order
            import signal
            asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, lambda: self.app.exit() if self.app.is_running else None)
        async with aiohttp.ClientSession(self.base, timeout=aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None)) as self.session:
            await self.app.run_async(pre_run=lambda: (self.app.create_background_task(self.feed()), self.app.create_background_task(self.tick())))
            if self.busy:
                await asyncio.wait(set(self.busy), timeout=10)
            try:
                await asyncio.wait_for(self.refresh(), 5)      # is the task still running?
            except (aiohttp.ClientError, OSError, RuntimeError, asyncio.TimeoutError, ValueError):
                pass
        return self.cid


def copy(output, text):
    """To the clipboard: Windows' own, or through the terminal (OSC 52), which also works over SSH."""
    if os.name == "nt":
        subprocess.run(["clip"], input=text.encode("utf-16-le"), creationflags=0x08000000, check=False)
        return
    import base64
    output.write_raw(f"\x1b]52;c;{base64.b64encode(text.encode()).decode()}\x07")
    output.flush()


def usable():
    """A terminal this can draw on; otherwise the line-by-line chat is used."""
    try:
        size = os.get_terminal_size()
    except OSError:
        return False
    return sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("TERM", "") != "dumb" and size.columns >= 40 and size.lines >= 12


def main(port, chat=None, thinking=True):
    full, bg = probe()
    ui = UI(f"http://127.0.0.1:{port}", chat, thinking, full=full, paint=not bg or max(bg) > 0x18)     # near black already: leave it
    cid = asyncio.run(ui.run())
    return cid, bool(cid) and ui.running()
