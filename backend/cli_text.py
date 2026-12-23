"""Chat text for the full-screen terminal chat (cli_tui.py): Markdown, code and diffs as styled, wrapped lines.
A line is a list of (style, text); styles are the classes cli_tui.py gives colours. No terminal is touched here."""
import re

from prompt_toolkit.utils import get_cwidth

_ESC = re.compile(r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])")
_CTRL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def clean(s):
    """Text from a model, a file or a command is never allowed to steer the terminal, or to hide or reorder what is shown."""
    return _CTRL.sub("", _ESC.sub("", str(s if s is not None else "")).replace("\r\n", "\n").replace("\r", "\n")).expandtabs(4)


def width(frags):
    return sum(get_cwidth(t) for _s, t in frags)


def cut(frags, n):
    """The first n columns; an ellipsis when something is left out."""
    if width(frags) <= n:
        return list(frags)
    out, left = [], max(0, n - 1)
    for s, t in frags:
        keep = ""
        for ch in t:
            w = get_cwidth(ch)
            if w > left:
                return out + [(s, keep + "…")] if n > 0 else []
            keep, left = keep + ch, left - w
        out.append((s, keep))
    return out


def fill(frags, n, style=""):
    """Exactly n columns."""
    frags = cut(frags, n)
    pad = n - width(frags)
    return frags + [(style, " " * pad)] if pad > 0 else frags


def wrap(frags, n, first=(), rest=()):
    """Word-wrap to n columns; `first` starts the first line, `rest` the others. Words longer than a line are broken."""
    n = max(8, n)
    lines, cur, room = [], list(first), n - width(first)
    fresh = indent = True

    def new(hard=False):
        nonlocal cur, room, fresh, indent
        while cur and cur[-1][1].isspace() and len(cur) > len(rest):
            cur.pop()
        lines.append(cur)
        cur, room, fresh, indent = list(rest), n - width(rest), True, hard
    parts = [(s, w) for s, t in frags for w in re.findall(r"\n| +|[^ \n]+", t)]
    i = 0
    while i < len(parts):
        s, w = parts[i]
        if w == "\n":
            new(True)
            i += 1
            continue
        if w.isspace():
            if (indent or not fresh) and get_cwidth(w) <= room:      # indentation is kept, the space at a break is not
                cur.append((s, w))
                room -= get_cwidth(w)
            i += 1
            continue
        j, word = i, 0                                     # a word can change style in the middle: **bold**,
        while j < len(parts) and not parts[j][1].isspace():
            word += get_cwidth(parts[j][1])
            j += 1
        if word > room and not fresh:
            new()
        for s, w in parts[i:j]:
            while get_cwidth(w) > room:
                k = used = 0
                while k < len(w) and used + get_cwidth(w[k]) <= room:
                    used += get_cwidth(w[k])
                    k += 1
                if k == 0 and fresh:
                    k = 1
                if k:
                    cur.append((s, w[:k]))
                w = w[k:]
                new()
            if w:
                cur.append((s, w))
                room -= get_cwidth(w)
                fresh = False
        i, indent = j, False
    lines.append(cur)
    return lines


_INLINE = re.compile(r"(`+)(.+?)\1|\*\*(.+?)\*\*|__(.+?)__|~~(.+?)~~|\[([^\]\n]+)\]\(<?([^)\s>]+)>?[^)]*\)"
                     r"|(?<![\w*])\*(?![\s*])([^*\n]+?)\*(?![\w*])|(?<![\w_])_(?![\s_])([^_\n]+?)_(?![\w_])|(https?://[^\s<>)\]]+)", re.S)


def inline(text, style="class:text"):
    out, at = [], 0
    for m in _INLINE.finditer(text):
        if m.start() > at:
            out.append((style, text[at:m.start()]))
        at = m.end()
        if m[2] is not None:
            out.append(("class:code", m[2]))
        elif m[3] or m[4]:
            out += inline(m[3] or m[4], style + " class:strong")
        elif m[5]:
            out += inline(m[5], style + " strike")
        elif m[6]:
            out += inline(m[6], style + " class:link")
            if m[7].startswith("http") and m[7] != m[6]:
                out.append(("class:faint", f" ({m[7]})"))      # where a link goes is always visible
        elif m[8] or m[9]:
            out += inline(m[8] or m[9], style + " italic")
        else:
            out.append((style + " class:link", m[10]))
    if at < len(text):
        out.append((style, text[at:]))
    return out


_LEXERS = {}


def highlight(code, lang):
    """-> a list of lines. Colours by token kind; plain when the language is unknown."""
    try:
        from pygments.lexers import get_lexer_by_name
        from pygments.token import Token
        if lang not in _LEXERS:
            _LEXERS[lang] = get_lexer_by_name(lang, stripnl=False, ensurenl=False) if lang else None
        lexer = _LEXERS[lang]
        kinds = ((Token.Comment, "class:hl.dim"), (Token.Literal.String, "class:hl.str"), (Token.Literal.Number, "class:hl.num"),
                 (Token.Keyword, "class:hl.key"), (Token.Name.Function, "class:hl.name"), (Token.Name.Class, "class:hl.name"),
                 (Token.Name.Tag, "class:hl.key"), (Token.Name.Builtin, "class:hl.name"))
        toks = lexer.get_tokens(code) if lexer and len(code) < 60_000 else None
    except Exception:                                      # no such language, or a lexer that chokes on half a file
        _LEXERS[lang] = None
        toks = None
    lines = [[]]
    for kind, text in toks or [(None, code)]:
        style = next((s for k, s in kinds if kind in k), "class:text") if kind is not None else "class:text"
        for i, part in enumerate(text.split("\n")):
            if i:
                lines.append([])
            if part:
                lines[-1].append((style, part))
    return lines


def code_block(code, lang, n):
    out = [[("class:line", "╭─"), ("class:faint", f" {lang} " if lang else "─"), ("class:line", "─" * max(0, n - 3 - (get_cwidth(lang) + 2 if lang else 1)) + "╮")]]
    for ln in highlight(code.rstrip("\n"), lang.lower()):
        for w in _hard(ln, n - 4):                          # code keeps its spaces, so it is cut by column, not by word
            out.append([("class:line", "│ ")] + fill(w, n - 4) + [("class:line", " │")])
    return out + [[("class:line", "╰" + "─" * (n - 2) + "╯")]]


def _hard(frags, n):
    lines, cur, room = [], [], max(1, n)
    for s, t in frags:
        keep = ""
        for ch in t:
            w = get_cwidth(ch)
            if w > room:
                cur.append((s, keep))
                lines.append(cur)
                cur, keep, room = [], "", max(1, n)
            keep, room = keep + ch, room - w
        if keep:
            cur.append((s, keep))
    return lines + [cur]


def table(rows, n):
    cells = [[inline(c.strip()) for c in r] for r in rows]
    cols = max(len(r) for r in cells)
    for r in cells:
        r += [[] for _ in range(cols - len(r))]
    want = [max(3, *(width(r[c]) for r in cells)) for c in range(cols)]
    room = n - 3 * (cols - 1)
    if room < 4 * cols:                                    # too many columns to stand side by side: one under the other
        out = []
        for r in cells[1:]:
            for h, c in zip(cells[0], r):
                out += wrap(c, n, [("class:muted", "".join(t for _s, t in h) + ": ")], [("", "  ")])
            out.append([])
        return out[:-1]
    while sum(want) > room:
        want[want.index(max(want))] -= 1
    out = []
    for i, r in enumerate(cells):
        cols_ = [wrap([(s + (" class:strong" if i == 0 else ""), t) for s, t in c], w) if w >= 8 else _hard(c, w) for c, w in zip(r, want)]
        for k in range(max(map(len, cols_))):
            ln = []
            for c, (col, w) in enumerate(zip(cols_, want)):
                ln += ([("class:line", " │ ")] if c else []) + fill(col[k] if k < len(col) else [], w)
            out.append(ln)
        if i == 0:
            out.append([("class:line", "─┼─".join("─" * w for w in want))])
    return out


_BLOCK = re.compile(r"\s*(?:`{3}|~{3}|#{1,6}\s|\||>|[-*+]\s|\d{1,4}[.)]\s|([-*_])(\s*\1){2,}\s*$)")


def markdown(text, n):
    """-> lines. Handles a message that is still being written: an open code block is drawn as far as it goes."""
    out, src, i = [], clean(text).split("\n"), 0

    def gap():
        if out and out[-1]:
            out.append([])
    while i < len(src):
        ln = src[i]
        s = ln.strip()
        fence = re.match(r"\s*(`{3,}|~{3,})\s*([\w+#.-]*)", ln)
        if fence:
            body, i = [], i + 1
            while i < len(src) and not re.match(r"\s*" + re.escape(fence[1][0]) + "{%d,}\\s*$" % len(fence[1]), src[i]):
                body.append(src[i])
                i += 1
            gap()
            out += code_block("\n".join(body), fence[2], n) + [[]]
            i += 1
            continue
        if not s:
            gap()
        elif re.fullmatch(r"([-*_])(\s*\1){2,}", s):
            gap()
            out += [[("class:line", "─" * n)], []]
        elif re.match(r"#{1,6}\s", s):
            level = len(s) - len(s.lstrip("#"))
            gap()
            out += wrap(inline(s.lstrip("# ").rstrip("# "), "class:head" if level < 3 else "class:text class:strong"), n) + [[]]
        elif s.startswith("|") and i + 1 < len(src) and re.fullmatch(r"\|?[\s:|-]*-[\s:|-]*", src[i + 1].strip()):
            rows = []
            while i < len(src) and src[i].strip().startswith("|"):
                rows.append(re.split(r"(?<!\\)\|", src[i].strip().strip("|")))
                i += 1
            gap()
            out += table([rows[0], *rows[2:]], n) + [[]]
            continue
        elif s.startswith(">"):
            out += wrap(inline(s.lstrip("> "), "class:muted"), n, [("class:line", "│ ")], [("class:line", "│ ")])
        else:
            m = re.match(r"(\s*)([-*+]|\d{1,4}[.)])\s+(.*)", ln)
            if m:
                pad = " " * min(12, len(m[1]))
                mark = "•" if m[2] in "-*+" else m[2]
                body, box = m[3], re.match(r"\[([ xX])\]\s+(.*)", m[3])
                if box:
                    mark, body = ("✓" if box[1] != " " else "○"), box[2]
                out += wrap(inline(body), n, [("", pad), ("class:muted", mark + " ")], [("", pad + " " * (get_cwidth(mark) + 1))])
            else:
                para = [s]                                 # the lines of a paragraph belong together: **bold** may run over a break
                while i + 1 < len(src) and src[i + 1].strip() and not _BLOCK.match(src[i + 1]):
                    i += 1
                    para.append(src[i].strip())
                pad = [("", "  ")] if ln.startswith("  ") and out and out[-1] else []
                out += wrap(inline("\n".join(para)), n, pad, pad)
        i += 1
    while out and not out[-1]:
        out.pop()
    return out


def diff(text, n, limit=None):
    """A unified diff: line number, sign, text. -> (lines, how many are left out)"""
    rows, a, b = [], 0, 0
    for ln in clean(text).split("\n"):
        if ln.startswith(("---", "+++")) and not rows:
            continue
        hunk = re.match(r"@@ -(\d+)\S* \+(\d+)", ln)
        if hunk:
            a, b = int(hunk[1]), int(hunk[2])
            if rows:
                rows.append(("class:faint", "", "⋯", ""))
        elif ln.startswith("+"):
            rows.append(("class:add", b, "+", ln[1:]))
            b += 1
        elif ln.startswith("-"):
            rows.append(("class:del", a, "-", ln[1:]))
            a += 1
        elif ln:
            rows.append(("class:muted", b, " ", ln[1:]))
            a, b = a + 1, b + 1
    out = [fill([("class:faint " + (st if st in ("class:add", "class:del") else ""), f"{no:>5} "), (st, sign + " " + body)], n, st)
           for st, no, sign, body in rows[:limit]]
    return out, max(0, len(rows) - len(out))


def slow_model(e, brief=False):
    """One sentence for the "slow_model" event: the model doesn't fit in the free graphics memory."""
    gb = lambda mib: f"{(mib or 0) / 1024:.1f} GB"
    if brief:                       # the status row: one line
        return ("Slow replies: the model is larger than the graphics card's memory" if e.get("reason") != "memory" else
                f"Slow replies: {gb(e.get('free_mib'))} graphics memory free, {gb(e.get('need_mib'))} needed")
    if e.get("reason") != "memory":
        return "Replies will be much slower: this model is larger than the graphics card's memory, so part of it runs on the processor."
    top = [p["name"] for p in e.get("programs") or [] if p["name"] != "Windows desktop"][:3]
    return (f"Replies will be much slower: the model needs {gb(e.get('need_mib'))} of graphics memory and only "
            f"{gb(e.get('free_mib'))} is free." + (f" Close programs ({', '.join(top)}), then run: zazen restart" if top else ""))
