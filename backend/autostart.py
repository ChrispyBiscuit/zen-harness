"""Start the tray service at sign-in: a shortcut in the current user's Startup folder.

Per-user, no admin rights, no registry or policy changes; it shows (and can be disabled) in Task Manager →
Startup apps, and deleting the one .lnk file removes it. LWS_STARTUP_DIR points tests at another folder.

Linux: a systemd service of the current user (~/.config/systemd/user/zazen.service) with "lingering" on, so it runs from
boot without anyone signed in. No root needed.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "Zazen Headless.lnk"
UNIT = "zazen.service"
LEGACY = ("Zen Headless.lnk", "Zen Headless Harness.lnk")    # earlier names: still honoured, replaced on refresh


def startup_dir():
    if os.name != "nt":
        return os.environ.get("LWS_STARTUP_DIR") or os.path.join(
            os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "systemd", "user")
    return os.environ.get("LWS_STARTUP_DIR") or os.path.join(
        os.environ.get("APPDATA", os.path.expanduser("~\\AppData\\Roaming")),
        "Microsoft", "Windows", "Start Menu", "Programs", "Startup")


def shortcut_path():
    if os.name != "nt":                      # what "enabled" is: this link
        return os.path.join(startup_dir(), "default.target.wants", UNIT)
    return os.path.join(startup_dir(), NAME)


def pythonw():
    w = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return w if os.path.exists(w) else sys.executable


# ---------------------------------------------------------------------------------------------------- Linux: systemd
def config_file():
    """The environment the service and the `zazen` command share (data folder, models folder, port)."""
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "zazen", "env")


def systemctl(*args, check=False):
    """systemctl --user, also from an SSH command or su session that has no user bus address set."""
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    try:
        r = subprocess.run(["systemctl", "--user", *args], env=env, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise OSError(f"systemd is not available here ({e}); run the server yourself: zazen serve")
    if check and r.returncode:
        raise OSError(f"systemctl --user {' '.join(args)}: {(r.stderr or r.stdout).strip()[:300]}")
    return r


def unit_text():
    import paths
    q = lambda p: '"' + p.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'
    py, app = q(sys.executable), paths.APP_DIR
    return f"""[Unit]
Description=Zazen (private AI agent, headless)
StartLimitIntervalSec=300
StartLimitBurst=12

[Service]
EnvironmentFile=-{config_file().replace("%", "%%")}
Environment=ZAZEN_SERVICE=1 PYTHONUNBUFFERED=1
WorkingDirectory={app.replace("%", "%%")}
# a new version that keeps failing to start is swapped back for the previous one
ExecStartPre=-{py} -c "import updater; updater.boot_guard()"
ExecStart={py} {q(os.path.join(app, "headless.py"))}
Restart=always
RestartSec=3
TimeoutStopSec=30
KillMode=mixed

[Install]
WantedBy=default.target
"""


def _register_unit():
    os.makedirs(startup_dir(), exist_ok=True)
    with open(os.path.join(startup_dir(), UNIT), "w", encoding="utf-8") as f:
        f.write(unit_text())
    if os.environ.get("LWS_STARTUP_DIR"):              # tests: the files only
        os.makedirs(os.path.dirname(shortcut_path()), exist_ok=True)
        if not os.path.lexists(shortcut_path()):
            os.symlink(os.path.join("..", UNIT), shortcut_path())
        return shortcut_path()
    systemctl("daemon-reload", check=True)
    systemctl("enable", UNIT, check=True)
    subprocess.run(["loginctl", "enable-linger"], capture_output=True, text=True, timeout=30)     # see lingering()
    return shortcut_path()


def lingering():
    """Does the service keep running with nobody signed in (and start at boot)?"""
    import getpass
    return os.path.exists(f"/var/lib/systemd/linger/{getpass.getuser()}")


def start_unit():
    """Start the installed service if there is one (the MCP bridge does, on demand). -> True when it was asked to."""
    if os.name == "nt" or os.environ.get("LWS_STARTUP_DIR") or not os.path.isfile(os.path.join(startup_dir(), UNIT)):
        return False
    try:
        return systemctl("start", UNIT).returncode == 0
    except OSError:
        return False


def is_registered():
    if os.name != "nt":
        return os.path.lexists(shortcut_path())
    return os.path.exists(shortcut_path()) or any(os.path.exists(os.path.join(startup_dir(), n)) for n in LEGACY)


def register():
    """Create (or refresh) the shortcut: pythonw.exe headless.py, started in this folder."""
    if os.name != "nt":
        return _register_unit()
    import paths
    icon = paths.resource("assets", "zen_harness.ico")
    cmd = paths.role_command("headless")
    vals = {"LNK": shortcut_path(), "TGT": cmd[0], "ARGS": " ".join(f'"{a}"' for a in cmd[1:]),
            "WD": paths.work_dir(), "ICO": icon if os.path.exists(icon) else ""}
    # values go through the environment, never into the script text (no quoting/injection issues)
    script = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:ZH_LNK);"
              "$s.TargetPath=$env:ZH_TGT;$s.Arguments=$env:ZH_ARGS;$s.WorkingDirectory=$env:ZH_WD;"
              "$s.Description='Zazen Headless (tray service)';"
              "if($env:ZH_ICO){$s.IconLocation=$env:ZH_ICO};$s.WindowStyle=7;$s.Save()")
    os.makedirs(startup_dir(), exist_ok=True)
    for n in LEGACY:
        try:
            os.remove(os.path.join(startup_dir(), n))
        except FileNotFoundError:
            pass
    env = {**os.environ, **{f"ZH_{k}": v for k, v in vals.items()}}
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                       capture_output=True, text=True, timeout=30, creationflags=0x08000000)
    if r.returncode != 0 or not is_registered():
        raise OSError(f"could not create the Startup shortcut: {(r.stderr or r.stdout).strip()[:300]}")
    return shortcut_path()


def unregister():
    if os.name != "nt":                          # not at boot any more; a running service keeps running
        if os.environ.get("LWS_STARTUP_DIR"):
            if is_registered():
                os.remove(shortcut_path())
        else:
            systemctl("disable", UNIT, check=True)
        return
    for n in (NAME, *LEGACY):
        try:
            os.remove(os.path.join(startup_dir(), n))
        except FileNotFoundError:
            pass


def stdio_command():
    """How an MCP client starts the stdio bridge."""
    import paths
    if os.name != "nt":                          # the installed command knows the data folder; a bare script doesn't
        z = os.path.expanduser("~/.local/bin/zazen")
        if os.path.exists(z):
            return {"command": z, "args": ["mcp"]}
    cmd = paths.role_command("mcp-stdio")
    return {"command": cmd[0], "args": cmd[1:]}
