"""Processes the agent starts close with the app, however the app ends (crash, taskkill /F, an update restart):
python.exe left running by a bg_start dev server or by a script a PowerShell command launched used to outlive Zazen
(atexit only runs on a clean exit). They join the app's job object (llama_local.bind_to_app)."""
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows job objects")

SLEEPER = "import os, sys, time\nopen(sys.argv[1], 'w').write(str(os.getpid()))\ntime.sleep(600)\n"

APP = textwrap.dedent("""
    import os, sys, time
    sys.path.insert(0, {backend!r})
    os.environ["LWS_DATA_DIR"] = {data!r}
    import agent_tools as at
    c = at.Ctx([{work!r}]); c.cwd = {work!r}
    r = at.Registry(c, enabled={{"powershell", "bg_start"}})
    py = sys.executable.replace("pythonw", "python")
    # a dev server the agent started, and a script a PowerShell command launched on its own (Start-Process)
    print(r.call("bg_start", {{"command": f"& '{{py}}' sleeper.py bg.pid", "name": "srv"}})[0][:300], flush=True)
    print(r.call("powershell", {{"command": f"Start-Process -WindowStyle Hidden -FilePath '{{py}}' "
                                           f"-ArgumentList 'sleeper.py','ps.pid' -WorkingDirectory '{{c.cwd}}'"}})[0][:300],
          flush=True)
    print("ready", flush=True)
    time.sleep(600)
""")


def _alive(pid):
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                         text=True).stdout
    return f'"{pid}"' in out


def test_agent_started_processes_die_when_the_app_is_killed(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "sleeper.py").write_text(SLEEPER, encoding="utf-8")
    app = tmp_path / "app.py"
    app.write_text(APP.format(backend=str(BACKEND), data=str(tmp_path / "data"), work=str(work)), encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(app)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    pids = {}
    try:
        deadline = time.time() + 90
        while time.time() < deadline and len(pids) < 2:
            for name in ("bg.pid", "ps.pid"):
                f = work / name
                if name not in pids and f.exists() and f.read_text().strip():
                    pids[name] = int(f.read_text())
            time.sleep(0.5)
        if len(pids) < 2:
            proc.kill()
            pytest.fail(f"children never started: {pids}\n{proc.stdout.read()}")
        assert all(_alive(p) for p in pids.values())
        subprocess.run(["taskkill", "/F", "/PID", str(proc.pid)], capture_output=True)   # a crash, not a clean exit
        proc.wait(timeout=30)
        deadline = time.time() + 15
        while time.time() < deadline and any(_alive(p) for p in pids.values()):
            time.sleep(0.5)
        assert not [n for n, p in pids.items() if _alive(p)], "outlived the app"
    finally:
        for p in pids.values():
            subprocess.run(["taskkill", "/F", "/PID", str(p)], capture_output=True)
        if proc.poll() is None:
            proc.kill()
