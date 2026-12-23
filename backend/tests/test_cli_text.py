"""The terminal chat's text: wrapping, Markdown, diffs, and that nothing a model or file says can steer the terminal."""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cli_text import clean, cut, diff, fill, markdown, width, wrap  # noqa: E402


def text(lines):
    return ["".join(t for _s, t in ln).rstrip() for ln in lines]


def test_control_characters_never_reach_the_terminal():
    evil = "a\x1b[2Jb\x1b]0;title\x07c\x1b]52;c;ZXZpbA==\x1b\\d\x9b31me\x08\x7ff\u202eg\u200bh\rnext\ttab"
    got = clean(evil)
    assert got.startswith("abcd") and "next" in got
    assert not [c for c in got if ord(c) < 32 and c != "\n" or 0x7f <= ord(c) < 0xa0 or c in "\u202e\u200b"]
    assert clean(None) == "" and clean(7) == "7"


def test_wrap():
    assert text(wrap([("", "one two three four")], 9)) == ["one two", "three", "four"]
    assert text(wrap([("", "  indented\n\n    more")], 20)) == ["  indented", "", "    more"]
    assert text(wrap([("", "x" * 25)], 10)) == ["x" * 10, "x" * 10, "x" * 5]
    assert text(wrap([("", "aaa "), ("b", "bb"), ("", "bb ccc")], 8)) == ["aaa bbbb", "ccc"]
    assert text(wrap([("", "a b c d e f")], 8, [("", "- ")], [("", "  ")])) == ["- a b c", "  d e f"]
    assert all(width(ln) <= 9 for ln in wrap([("", "日本語のテキストはとても長い")], 9))
    assert width(cut([("", "abcdef")], 4)) == 4 and width(fill([("", "ab")], 6)) == 6


def test_markdown():
    assert text(markdown("**bold\nstill** `x`", 40)) == ["bold", "still x"]
    assert text(markdown("# Title\ntext\n- a\n  - b\n3. c\n- [x] done", 40)) == ["Title", "", "text", "• a", "  • b", "3. c", "✓ done"]
    assert "(https://bad.example/x)" in text(markdown("[good.example](https://bad.example/x)", 60))[0]
    out = text(markdown("```py\nif x:\n    y = 1", 30))                  # still being written
    assert out[0].startswith("╭─ py") and "│     y = 1" in out[2] and out[-1].startswith("╰")
    assert text(markdown("| a | b |\n|---|---|\n| 1 | 2 |", 40)) == ["a   │ b", "────┼────", "1   │ 2"]
    assert text(markdown("snake_case_name and 2 * 3 * 4", 60)) == ["snake_case_name and 2 * 3 * 4"]


def test_nothing_is_wider_than_the_screen():
    rnd = random.Random(1)
    bits = ["**", "`", "```\n", "```py\n", "| a | b |\n|---|---|\n| cc | ", "\n", "\n\n", "- ", "  1. ", "> ", "# ", "word ", "日本語", "🙂", "x" * 70, "[a](b)", "_", "*", "\t", "---\n", "|"]
    for _ in range(1500):
        s, n = "".join(rnd.choice(bits) for _ in range(rnd.randint(1, 25))), rnd.randint(20, 90)
        for ln in markdown(s, n):
            assert width(ln) <= n and "\n" not in "".join(t for _s, t in ln), (s, n)


def test_diff():
    rows, left = diff("--- a\n+++ b\n@@ -4,2 +4,2 @@\n same\n-old\n+new\n", 30)
    assert [r.split() for r in text(rows)] == [["4", "same"], ["5", "-", "old"], ["5", "+", "new"]] and left == 0
    assert diff("@@ -1 +1 @@\n" + "+x\n" * 9, 30, 4)[1] == 5


def test_what_the_terminal_answers():
    from cli_tui import answers
    windows_terminal = b"\x1b]11;rgb:0c0c/0c0c/0c0c\x1b\\\x1bP1$r0;48:2::1:2:3m\x1b\\\x1b[?61;4;6;7;14;21;22;23;24;28;32;42;52c"
    assert answers(windows_terminal) == (True, (12, 12, 12))
    assert answers(b"\x1b[?62;22c") == (False, None) and answers(b"") == (False, None) and answers(b"", True) == (True, None)
    assert answers(b"\x1b]11;rgb:ff/ff/ff\x07\x1bP1$r48;2;1;2;3m\x1b\\\x1b[?1c") == (True, (255, 255, 255))
    assert answers(b"\x1bP1$r0;48:5:16m\x1b\\\x1b[?1c")[0] is False              # rounded to one of its 256


def test_surfaces_differ_in_both_looks():
    from cli_tui import look
    for full in (True, False):
        st = look(full)
        bg = [st.get_attrs_for_style_str(f"class:{c}").bgcolor for c in ("screen", "panel", "user", "sel")]
        assert len(set(bg)) == 4 and not look(full, paint=False).get_attrs_for_style_str("class:screen").bgcolor
