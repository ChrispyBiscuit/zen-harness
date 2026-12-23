"""The zazen command's table: every command has help that works, and docs/cli.md is what the table says."""
import os
import subprocess

import pytest

import cli_help
import zazen_cli

ROWS = cli_help.rows(zazen_cli.GROUPS)
DOC = os.path.join(os.path.dirname(zazen_cli.__file__), "..", "docs", "cli.md")


@pytest.mark.parametrize("path", [r[0] for r in ROWS])
def test_every_command_has_help(path, capsys):
    with pytest.raises(SystemExit) as e:
        zazen_cli.main([*path.split(), "--help"])
    assert e.value.code == 0
    assert f"usage: zazen {path}" in capsys.readouterr().out


def test_the_grammar_is_consistent():
    paths = {r[0] for r in ROWS}
    for path, fn, text, args, details, _ex in ROWS:
        flags = {n for names, _kw in args for n in names}
        assert text and not text.endswith("."), path
        if fn is None:                                     # a group: its default action exists and it takes no arguments
            assert f"{path} {details}" in paths and not args
        if path.endswith(" list"):
            assert "--json" in flags, path
        if path.endswith(" delete"):
            assert "--yes" in flags, path


def test_reference_page_is_current():
    if not os.path.isfile(DOC):
        pytest.skip("no docs here")
    assert open(DOC, encoding="utf-8").read() == cli_help.reference(zazen_cli.GROUPS), \
        "run: python zazen_cli.py help --markdown > ../docs/cli.md"


@pytest.mark.parametrize("typed, means", [
    ([], ["chat"]), (["models"], ["models", "list"]), (["chats", "-n", "5"], ["chats", "list", "-n", "5"]),
    (["model", "x"], ["models", "use", "x"]), (["roots", "add", "d"], ["folders", "add", "d"]), (["chats", "-h"], ["chats", "-h"]),
])
def test_what_may_be_left_out(typed, means):
    assert cli_help.normalize(typed, zazen_cli.GROUPS) == means


@pytest.mark.skipif(os.name == "nt", reason="needs bash")
def test_bash_completion():
    script = cli_help.completion("bash", zazen_cli.GROUPS)
    out = subprocess.run(["bash", "-c", script + "\nCOMP_WORDS=(zazen models in); COMP_CWORD=2; _zazen; echo ${COMPREPLY[@]}"],
                         capture_output=True, text=True).stdout
    assert out.strip() == "install"
