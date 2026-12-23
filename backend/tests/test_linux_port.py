"""The Linux version: the bash tool's safety rules, prompt wording, the systemd unit, runtimes. The first half is
plain logic and runs on Windows too; what needs a real Linux (processes, the shell, the socket table) is skipped there."""
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import textwrap
import time
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
import osproc

linux = pytest.mark.skipif(os.name == "nt", reason="needs Linux")


def blocked(cmd):
    return any(re.search(p, cmd.lower()) for p in osproc.BLOCKED_POSIX)


# ------------------------------------------------------------------------------------------------ safety of commands
@pytest.mark.parametrize("cmd", [
    "ls -la", "cat a.txt | grep -n foo | head -5", "git status && git log --oneline", "ps aux", "df -h; free -h",
    "find . -name '*.py'", "ls missing 2>/dev/null", "git branch -a", "systemctl status nginx", "nvidia-smi",
    "nvidia-smi --query-gpu=name --format=csv", "python3 --version", "pip list", "ip addr", "sort a | uniq -c",
    "grep 'a;b' file", "date +%F", "ss -tlnp"])
def test_reading_commands_run_without_asking(cmd):
    assert osproc.is_safe_bash(cmd)


@pytest.mark.parametrize("cmd", [
    "", "rm a", "echo x > a", "echo x >> a", "cat a | tee b", "echo $(rm a)", "echo `rm a`", "ls; rm a", "ls & rm a",
    "ls\nrm a", "find . -delete", "find . -exec rm {} +", "sort -o a b", "sort -uo a b", "uniq a b", "date -s 10:00",
    "hostname evil", "PATH=/tmp ls", "sudo ls", "git push", "git -c core.pager=x log", "git diff --output=a",
    "git branch new", "python3 -c 'x'", "bash -v", "env ls", "xargs rm", "diff <(ls) b", "curl http://x", "ip -b f",
    "ip link set eth0 down", "journalctl --vacuum-size=1", "systemctl restart x", "nvidia-smi -r", "nvidia-smi -pl 80",
    "ss -K dst 1.2.3.4", "$CMD", "rg --pre sh x", "pip install x", "awk 'BEGIN{system(\"rm a\")}'", "sed -i s/a/b/ f"])
def test_anything_that_could_change_something_asks(cmd):
    assert not osproc.is_safe_bash(cmd)


@pytest.mark.parametrize("cmd", [
    "rm -rf /", "sudo rm -rf /*", "rm -fr ~", 'rm -rf "$HOME"', "rm -rf ${HOME}/", "rm --recursive /etc", "cd x && rm -r /usr/",
    "rm -rf --no-preserve-root /", "mkfs.ext4 /dev/sda1", "sudo -n dd if=/dev/zero of=/dev/sda", "echo x > /dev/sda",
    "sudo reboot", "shutdown -h now", "systemctl poweroff", "init 0", ":(){ :|:& };:", "sudo chmod -R 777 /",
    "chown -R me /etc", "sudo passwd root", "find / -delete", "if true; then rm -rf /; fi", "/bin/rm -rf /"])
def test_commands_that_wreck_the_machine_are_blocked(cmd):
    assert blocked(cmd)


@pytest.mark.parametrize("cmd", [
    "rm -rf build", "rm -rf /home/me/project/build", "rm -rf ./", "rm -rf /tmp/x", "rm -rf ~/project/dist",
    "dd if=a of=b", "echo x > /dev/null", "grep -r reboot .", "echo 'please reboot'", "git commit -m 'halt early'",
    "chmod -R u+w build", "find . -name '*.pyc' -delete", "cat shutdown.md", "python init 0"])
def test_ordinary_work_is_not_blocked(cmd):
    assert not blocked(cmd)


# ---------------------------------------------------------------------------------------------- what the model is told
def test_every_prompt_is_reworded_for_linux():
    import agentic
    left = re.compile(r"(?<!bash, not )powershell|Get-ChildItem|Get-Process|winver|msinfo32|Windows PC", re.I)
    for name in ("SYSTEM", "LEAN_SYSTEM", "BASIC_SYSTEM"):
        text = osproc.to_linux(getattr(agentic, name))
        assert not left.search(text), (name, left.search(text), text[max(0, left.search(text).start() - 80):][:200])
        assert "bash" in text or name != "SYSTEM"                    # the short ones have no shell to mention
        assert "bash, not bash" not in text


def test_the_history_shows_the_name_the_model_knows(monkeypatch):
    msgs = [{"role": "assistant", "tool_calls": [{"id": "1", "function": {"name": "powershell", "arguments": "{}"}},
                                                 {"id": "2", "function": {"name": "read_file", "arguments": "{}"}}]},
            {"role": "tool", "name": "powershell", "content": "ok"}]
    before = json.dumps(msgs)
    monkeypatch.setattr(osproc, "WINDOWS", True)
    assert osproc.wire_messages(msgs) is msgs
    monkeypatch.setattr(osproc, "WINDOWS", False)
    monkeypatch.setattr(osproc, "SHELL_TOOL", "bash")
    out = osproc.wire_messages(msgs)
    assert [t["function"]["name"] for t in out[0]["tool_calls"]] == ["bash", "read_file"] and out[1]["name"] == "bash"
    assert json.dumps(msgs) == before                      # the saved chat keeps the app's own name


# ---------------------------------------------------------------------------------------------------------- the command
def test_the_command_parses():
    import zazen_cli
    import cli_help
    p = cli_help.parser(zazen_cli.GROUPS)
    for argv in (["status"], ["run", "do", "it", "--yes"], ["setup", "--backend", "vulkan"], ["logs", "-f"], ["update"],
                 ["service", "on"], ["lan", "off"], ["roots", "add", "/x"], ["chat"], ["token", "--new"]):
        assert callable(p.parse_args(cli_help.normalize(argv, zazen_cli.GROUPS)).fn), argv


def test_the_terminal_prints_a_revised_answer_and_each_tool_once(capsys):
    import zazen_cli
    t = zazen_cli.Turn("c", 1)
    t.message(0, {"role": "assistant", "content": "an earlier answer"})
    t.message(1, {"role": "assistant", "content": "Hel"})
    t.message(1, {"role": "assistant", "content": "Hello"})
    tool = {"role": "assistant", "kind": "tool", "tool": {"name": "powershell", "result": "exit code 0\nhi", "ok": True,
                                                         "display": {"type": "terminal", "command": "echo hi", "output": "hi"}}}
    t.message(2, tool)
    t.message(2, tool)
    t.message(1, {"role": "assistant", "content": "Goodbye"})
    out = capsys.readouterr().out
    assert "earlier" not in out and out.count("Hello") == 1 and out.count("echo hi") == 1
    assert "revised answer" in out and "Goodbye" in out


# ------------------------------------------------------------------------------------------------------ needs a Linux
@linux
def test_the_unit_and_registration(tmp_path, monkeypatch):
    import autostart
    monkeypatch.setenv("LWS_STARTUP_DIR", str(tmp_path / "units"))
    assert not autostart.is_registered()
    autostart.register()
    assert autostart.is_registered()
    unit = (tmp_path / "units" / "zazen.service").read_text()
    assert "headless.py" in unit and "Environment=ZAZEN_SERVICE=1" in unit and "Restart=always" in unit
    if subprocess.run(["which", "systemd-analyze"], capture_output=True).returncode == 0:
        r = subprocess.run(["systemd-analyze", "--user", "verify", str(tmp_path / "units" / "zazen.service")],
                           capture_output=True, text=True)
        assert "zazen.service" not in r.stderr, r.stderr
    autostart.unregister()
    assert not autostart.is_registered()


@linux
def test_boot_guard_goes_back_after_three_failed_starts(tmp_path, monkeypatch):
    import updater
    monkeypatch.setenv("LWS_DATA_DIR", str(tmp_path))
    back = []
    monkeypatch.setattr(updater, "rollback", lambda reason: back.append(reason))
    assert not updater.boot_guard()                        # nothing to verify
    updater.save_state({"pending_verify": True})
    assert [updater.boot_guard() for _ in range(4)] == [False, False, False, True] and len(back) == 1


def _reg(tmp_path, *tools):
    import agent_tools as at
    c = at.Ctx([str(tmp_path)])
    c.cwd = str(tmp_path)
    return at.Registry(c, enabled=set(tools) or {"powershell", "bg_start"}), c


@linux
def test_the_shell_tool_is_bash(tmp_path):
    reg, _c = _reg(tmp_path)
    names = [s["function"]["name"] for s in reg.schemas()]
    assert "bash" in names and "powershell" not in names
    text = json.dumps(reg.schemas())
    assert "bash, not bash" not in text and "bash, not PowerShell" in text
    assert "PowerShell" not in text.replace("bash, not PowerShell", ""), text
    out, ok = reg.call("powershell", {"command": "echo one && cd / && false"})[:2]
    assert "one" in out and "exit code 1" in out and "__AGENT_CWD__" not in out
    assert "/" in reg.call("powershell", {"command": "pwd"})[0]              # cd sticks
    assert "exit code 7" in reg.call("powershell", {"command": "exit 7"})[0]
    with pytest.raises(Exception, match="blocked by the safety policy"):
        reg.call("powershell", {"command": "rm -rf /"})


@linux
def test_a_timeout_stops_what_the_command_started(tmp_path):
    reg, _c = _reg(tmp_path)
    t0 = time.time()
    reg.call("powershell", {"command": "sleep 300 & echo $! > pid; sleep 300", "timeout": 2})
    pid = int((tmp_path / "pid").read_text())
    if time.time() - t0 < 60 and osproc._start_time(pid):                    # still running: moved to the background
        import bg_tasks
        for p in list(getattr(bg_tasks.MANAGER, "procs", {}).values()):
            osproc.kill_tree(p.proc.pid)
        time.sleep(0.5)
    state = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] if os.path.exists(f"/proc/{pid}/stat") else "gone"
    assert state in ("gone", "Z")


@linux
def test_children_die_with_the_app_even_when_it_is_killed(tmp_path):
    app = tmp_path / "app.py"
    app.write_text(textwrap.dedent(f"""
        import subprocess, sys, time
        sys.path.insert(0, {str(BACKEND)!r})
        import osproc
        p = subprocess.Popen(["bash", "-c", "sleep 300 & echo $! > {tmp_path}/a; echo $$ > {tmp_path}/b; wait"], **osproc.group())
        osproc.bind_to_app(p)
        q = subprocess.Popen(["bash", "-c", "(sleep 300 & echo $! > {tmp_path}/c)"], **osproc.group())
        osproc.bind_to_app(q); q.wait()
        print("ready", flush=True); time.sleep(300)
    """))
    p = subprocess.Popen([sys.executable, str(app)], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "ready"
    time.sleep(0.5)
    pids = [int((tmp_path / n).read_text()) for n in "abc"]
    assert all(osproc._start_time(x) for x in pids)
    p.kill()
    p.wait()

    def running(x):
        try:
            return open(f"/proc/{x}/stat").read().rsplit(")", 1)[1].split()[0] != "Z"
        except OSError:
            return False
    end = time.time() + 10
    while time.time() < end and any(map(running, pids)):
        time.sleep(0.2)
    assert not any(map(running, pids))


@linux
def test_only_this_account_reaches_the_ui():
    import socket

    import harness_api
    srv = socket.create_server(("127.0.0.1", 0))
    cli = socket.create_connection(srv.getsockname())
    conn, peer = srv.accept()
    assert harness_api._peer_uid(*peer[:2]) == os.getuid()
    assert harness_api._peer_uid("127.0.0.1", 1) is None                      # nobody there: refused
    for s in (cli, conn, srv):
        s.close()


@linux
def test_runtimes_unpack_a_linux_archive(tmp_path):
    import runtimes
    assert set(runtimes.ASSETS) >= {"cpu", "vulkan"}
    assert all(len(h) == 64 for files in runtimes.ASSETS.values() for _f, _s, h in files)
    a = tmp_path / "x.tar.gz"
    with tarfile.open(a, "w:gz") as t:
        info = tarfile.TarInfo("build/bin/llama-server")
        info.size, info.mode = 2, 0o755
        t.addfile(info, io.BytesIO(b"hi"))
        evil = tarfile.TarInfo("../../evil")
        evil.size = 1
        t.addfile(evil, io.BytesIO(b"x"))
    try:
        runtimes._unpack(str(a), str(tmp_path / "out"))
    except Exception:
        pass
    assert not (tmp_path.parent / "evil").exists() and not (tmp_path / "evil").exists()


@linux
def test_no_browser_no_screen_tools_on_a_server(tmp_path):
    import agent_tools as at
    reg = at.Registry(at.Ctx([str(tmp_path)]))
    assert not [n for n in reg.by_name if n.startswith("screen") or n in ("mouse", "keyboard")]
