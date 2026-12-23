"""What differs between Windows and Linux when the app starts, tracks and stops processes, in one place.

  NO_WINDOW / DETACHED   creation flags (0 off Windows, where subprocess refuses any other value)
  group()                Popen arguments that give a command its own process group off Windows, so kill_tree() can
                         reach a program it left in the background
  detached()             Popen arguments for a process that must outlive this one
  kill_tree(pid)         stop a process and everything it started
  bind_to_app(proc)      a child dies with this app however the app ends (Windows: llama_local's job object;
                         Linux: a small watcher process that notices the app is gone)
  bash_script(...)       the agent's shell command as a bash script (Linux)
  for_model(text)        prompt text written for Windows and PowerShell, reworded for the system it runs on

Standard library only; psutil is used when it is there.
"""
import os
import re
import signal
import subprocess
import sys
import threading

WINDOWS = os.name == "nt"
NO_WINDOW = 0x08000000 if WINDOWS else 0                                    # CREATE_NO_WINDOW
DETACHED = (0x00000008 | 0x00000200 | 0x08000000) if WINDOWS else 0        # detached, own process group, no window
EXE = ".exe" if WINDOWS else ""
LLAMA_SERVER = "llama-server" + EXE
# what the model calls the shell tool. Inside the app it is always "powershell" (rules, checks and saved chats use
# that name); Registry.schemas and wire_messages translate at the edge.
SHELL_TOOL = "powershell" if WINDOWS else "bash"
SHELL_LABEL = "PowerShell" if WINDOWS else "bash"


def group():
    return {} if WINDOWS else {"start_new_session": True}


def detached():
    return {"creationflags": DETACHED} if WINDOWS else {"start_new_session": True}


# ---------------------------------------------------------------------------------------------- stopping processes
def kill_tree(pid):
    """Stop pid, its children, and (off Windows) the process group it leads: `server &` in a script is re-parented
    when the script ends, so walking children alone would miss it."""
    pid = int(pid)
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=10,
                       creationflags=NO_WINDOW)
        return
    procs = []
    try:
        import psutil
        root = psutil.Process(pid)
        procs = root.children(recursive=True) + [root]
    except Exception:
        pass
    try:                                   # only a group this process leads, never the app's own
        if pid != os.getpgrp():
            os.killpg(pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    for p in procs:
        try:
            p.kill()                       # psutil checks the creation time: a reused pid is left alone
        except Exception:
            pass
    if not procs:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


# The watcher reads "pid starttime" lines from the app. When the app ends, for whatever reason, the pipe closes: it
# then kills what is left of each process and group. (PR_SET_PDEATHSIG is no use here: it fires when the *thread*
# that started the child ends, and agent runs live on short-lived threads.)
_WATCHER = r"""
import os, signal, sys
signal.signal(signal.SIGINT, signal.SIG_IGN); signal.signal(signal.SIGTERM, signal.SIG_IGN)
def stat(pid):
    try:
        with open('/proc/%d/stat' % pid) as f: return f.read().rsplit(')', 1)[1].split()
    except (OSError, IndexError): return None
def tree(roots):
    kids = {}
    for d in os.listdir('/proc'):
        if d.isdigit():
            s = stat(int(d))
            if s: kids.setdefault(int(s[1]), []).append(int(d))
    out, todo = [], list(roots)
    while todo:
        p = todo.pop(); out.append(p); todo += kids.get(p, [])
    return out
seen = {}
for line in sys.stdin:
    try: pid, start = line.split(); seen[int(pid)] = start
    except ValueError: pass
live = [p for p, start in seen.items() if (stat(p) or [None] * 20)[19] == start]
for p in tree(live):
    try: os.kill(p, signal.SIGKILL)
    except OSError: pass
for d in os.listdir('/proc'):
    if d.isdigit():
        s = stat(int(d))
        # a leftover member of a session one of our commands led (its session id is that command's pid)
        if s and int(s[3]) in seen and int(s[19]) >= int(seen[int(s[3])]):
            try: os.kill(int(d), signal.SIGKILL)
            except OSError: pass
"""
_watch = {"proc": None, "pid": None}
_watch_lock = threading.Lock()


def _start_time(pid):
    try:
        with open(f"/proc/{int(pid)}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def watch_child(proc):
    """Linux half of bind_to_app: tell the watcher about this child (starting the watcher on first use)."""
    start = _start_time(proc.pid)
    if start is None:
        return
    with _watch_lock:
        w = _watch["proc"]
        if w is None or w.poll() is not None or _watch["pid"] != os.getpid():
            w = subprocess.Popen([sys.executable, "-I", "-S", "-c", _WATCHER], stdin=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                                 cwd="/", text=True)
            _watch.update(proc=w, pid=os.getpid())
        try:
            w.stdin.write(f"{proc.pid} {start}\n")
            w.stdin.flush()
        except OSError:
            _watch["proc"] = None


def bind_to_app(proc):
    try:
        if WINDOWS:
            import llama_local
            llama_local.bind_to_job(proc)
        else:
            watch_child(proc)
    except Exception:
        pass


# ------------------------------------------------------------------------------------------------- the agent's shell
def bash():
    import shutil
    return shutil.which("bash") or "/bin/bash"


def bash_script(command, cwd_mark=None):
    """The command as a script. cwd_mark: print it and the final folder at the end (cd sticks between calls), on
    every way out of the script, and keep the command's own exit code."""
    if not cwd_mark:
        return command + "\n"
    return (f"__zen_end() {{ local ec=$?; printf '\\n%s%s\\n' '{cwd_mark}' \"$PWD\"; exit $ec; }}\n"
            f"trap __zen_end EXIT\n{command}\n")


# commands that can wreck the machine, at the start of a statement (after sudo/env/nohup…)
_AT = r"(?:^|[;&|({\n]|\bthen\b|\bdo\b|\belse\b)\s*(?:(?:sudo|doas|nohup|command|exec|time|env)\s+(?:-\S+\s+|\w+=\S*\s+)*)*(?:/\S*/)?"
_ROOTISH = r"(?:/|/\*|~/?|~/\*|\$\{?home\}?/?\*?|/(?:bin|boot|dev|etc|home|lib|lib64|opt|proc|root|sbin|srv|sys|usr|var)/?\*?)"
BLOCKED_POSIX = [
    _AT + r"rm\s+(?=[^;&|\n]*(?:-\w*[rf]|--recursive|--force|--no-preserve-root))[^;&|\n]*?\s[\"']?" + _ROOTISH + r"[\"']?\s*(?:$|[;&|\n)}])",
    _AT + r"(?:mkfs(?:\.\w+)?|wipefs|fdisk|sfdisk|cfdisk|gdisk|sgdisk|parted|blkdiscard|mkswap|cryptsetup|lvremove|vgremove|pvremove)\b",
    _AT + r"(?:shutdown|reboot|poweroff|halt|telinit)\b", _AT + r"init\s+[0-6]\b",
    _AT + r"systemctl\s+(?:-\S+\s+)*(?:poweroff|reboot|halt|kexec|suspend|hibernate|rescue|emergency|isolate)\b",
    _AT + r"dd\b[^;&|\n]*\bof=/dev/(?!null|zero|stdout|stderr)", r">\s*/dev/(?:sd|nvme|vd|xvd|hd|mmcblk|mapper/|dm-)",
    _AT + r"(?:useradd|userdel|usermod|adduser|deluser|groupdel|passwd|chpasswd|visudo)\b",
    _AT + r"(?:chmod|chown|chgrp)\s+(?=[^;&|\n]*(?:-\w*r|--recursive))[^;&|\n]*\s" + _ROOTISH + r"\s*(?:$|[;&|\n)}])",
    r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:", _AT + r"shred\b[^;&|\n]*/dev/",
    _AT + r"find\s+" + _ROOTISH + r"\s[^;&|\n]*-delete\b",
]

# commands that only read, whatever their arguments (checked further below when some options write)
_READ_ONLY = {
    "ls", "dir", "cat", "head", "tail", "less", "more", "wc", "file", "stat", "du", "df", "pwd", "cd", "echo", "printf",
    "whoami", "id", "groups", "uname", "uptime", "free", "ps", "pgrep", "lscpu", "lsblk", "lspci", "lsusb", "lsmod",
    "lsof", "nproc", "arch", "netstat", "ping", "dig", "nslookup", "host", "getent", "locale",
    "which", "type", "whereis", "realpath", "readlink", "basename", "dirname", "grep", "egrep", "fgrep", "rg", "cut",
    "tr", "column", "nl", "tac", "rev", "comm", "cmp", "diff", "md5sum", "sha1sum", "sha256sum", "cksum", "od",
    "hexdump", "strings", "jq", "true", "false", "test", "[", "vmstat", "iostat", "last", "w", "who", "cal", "tree",
    "seq", "sensors", "sleep", "fold", "expr", "apt-cache", "dpkg-query",
}
_GIT_READ = {"status", "log", "diff", "show", "rev-parse", "ls-files", "blame", "describe", "shortlog", "grep",
             "show-ref", "--version"}
_VERSION_OF = {"python", "python3", "node", "npm", "pip", "pip3", "dotnet", "java", "go", "cargo", "rustc", "uv", "gcc",
               "g++", "clang", "make", "cmake", "docker", "ollama", "bash", "git", "curl", "perl", "ruby"}


def is_safe_bash(cmd):
    """True if every statement only reads (conservative: anything unknown asks the user)."""
    import shlex
    c = str(cmd or "").strip()
    if not c or len(c) > 2000:
        return False
    # throwing output away is reading; any other redirection, substitution or subshell is not vouched for
    c = re.sub(r"(?:&|\d)?>\s*/dev/null\b|\d>&\d", " ", c)
    if re.search(r"[<>`(){}\\]|\$\(", c) or "\n#!" in c:
        return False
    try:
        lex = shlex.shlex(c.replace("\n", " ; "), posix=True, punctuation_chars=";&|")
        lex.whitespace_split, lex.commenters = True, ""
        toks = list(lex)
    except ValueError:
        return False
    seg, segs = [], []
    for t in toks + [";"]:
        if t and set(t) <= set(";&|"):
            if t == "&":
                return False                               # leaves something running
            segs.append(seg)
            seg = []
        else:
            seg.append(t)
    return any(segs) and all(_safe_segment(s) for s in segs if s)


def _safe_segment(t):
    if "=" in t[0]:                                        # X=1 cmd: PATH, LD_PRELOAD… change what runs
        return False
    first, rest = t[0], t[1:]
    if first in ("hostname", "date"):                      # with an argument these set the name / the clock
        return all(a.startswith("+") or a in ("-u", "-I", "-R", "-f", "-i", "--utc") for a in rest)
    if first in _READ_ONLY:
        if first in ("less", "more", "tree", "rg", "file"):
            return not any(a.startswith(("-o", "-O", "--log", "--pre", "-C", "--compile", "-k")) for a in rest)
        return True
    if first == "nvidia-smi":                              # -r, -pl, -pm… change the card
        return all(a.startswith(("--query", "--format", "--list", "--id=")) or a in ("-q", "-L") for a in rest)
    if first == "rocm-smi":
        return all(a.startswith("--show") or a == "--json" for a in rest)
    if first == "vulkaninfo":
        return all(a == "--summary" for a in rest)
    if first == "ss":                                      # -K closes sockets
        return not any(a.startswith("--kill") or re.match(r"-\w*K", a) for a in rest)
    if first == "sort":
        return not any(a.startswith(("-o", "--output", "--compress")) or re.match(r"-\w*o", a) for a in rest)
    if first == "uniq":
        return sum(not a.startswith("-") for a in rest) <= 1     # a second name is the output file
    if first == "find":
        return not any(a.startswith(("-exec", "-ok", "-delete", "-fprint", "-fls")) for a in rest)
    if first == "ip":
        return not any(a.startswith(("-b", "--b")) or a in ("add", "del", "delete", "set", "flush", "change", "replace", "netns", "exec") for a in rest)
    if first == "systemctl":
        verb = next((a for a in rest if not a.startswith("-")), "")
        return verb in ("status", "show", "list-units", "list-unit-files", "list-timers", "is-active", "is-enabled",
                        "is-failed", "cat")
    if first == "journalctl":
        return not any(a.startswith(("--vacuum", "--rotate", "--flush", "--sync", "--update", "--setup",
                                     "--relinquish", "--smart", "--cursor-file")) for a in rest)
    if first == "dpkg":
        return bool(rest) and rest[0] in ("-l", "-L", "-s", "-S", "--list", "--listfiles", "--status", "--search")
    if first == "apt":
        return bool(rest) and rest[0] in ("list", "show", "search", "policy")
    if first == "git" and rest:
        if any(a.startswith(("--output", "--ext-diff", "-O", "--open-files")) for a in rest):
            return False
        if rest[0] in _GIT_READ:
            return True
        return rest[0] in ("branch", "remote", "tag") and all(a in ("-v", "-vv", "-a", "-r", "-l", "--list")
                                                              for a in rest[1:])
    if first in _VERSION_OF and len(rest) == 1 and rest[0] in ("--version", "-v", "-V", "version"):
        return not (first in ("bash", "python", "python3") and rest[0] == "-v")     # -v there means verbose
    if first in ("pip", "pip3") and rest:
        return rest[0] in ("list", "show", "freeze")
    if first in ("python", "python3") and rest[:2] == ["-m", "pip"] and len(rest) > 2:
        return rest[2] in ("list", "show", "freeze")
    if first == "npm" and rest:
        return rest[0] in ("list", "ls", "view")
    return False


# ------------------------------------------------------------------------------------------------ text for the model
def os_name():
    """'Windows 11', or 'Ubuntu 24.04.3' from os-release."""
    import platform
    if WINDOWS:
        return "Windows 11" if sys.getwindowsversion().build >= 22000 else "Windows 10"   # 11 still calls itself 10
    try:
        return platform.freedesktop_os_release().get("PRETTY_NAME", "").removesuffix(" LTS") or "Linux"
    except (OSError, AttributeError):
        return "Linux"


# specific phrases first; the plain names last
_FOR_LINUX = [
    (r"It is PowerShell, not bash: no heredocs \(<<EOF\), no &&-chains \(use ;\)\.",
     "It is bash, not PowerShell."),
    (r"This is PowerShell, not bash: no heredocs \(<<EOF\), no &&-chains in Windows PowerShell 5 \(use ;\)\.",
     "This is bash, not PowerShell. sudo works only if it needs no password (use sudo -n)."),
    (r"PowerShell, not bash(?:: no heredocs(?: \(<<EOF\))?, no &&-chains[^.]*)?", "bash, not PowerShell"),
    (r"processes \(Get-Process\)", "processes (ps)"),
    (r"; shell='cmd' or 'pwsh' to switch", ""),
    (r"\(Get-ComputerInfo, systeminfo, Get-CimInstance\)", "(ps, free -h, df -h, lscpu, systemctl status)"),
    (r"Get information with commands, not GUI programs \(winver, msinfo32, notepad, Settings, control panels\): "
     r"they open windows on the user's screen and wait there — use commands that print it",
     "This computer is a server with no screen: never start a GUI program — use commands that print what you need"),
    (r"\(never a GUI program like winver or msinfo32 — use commands that print the information\)",
     "(never a GUI program: this computer has no screen)"),
    (r"with powershell \(Get-Content -TotalCount\)", "with bash (head, sed -n)"),
    (r"`Invoke-RestMethod`", "`curl`"),
    (r"\*\*Windows:\*\* `curl\.exe` \(plain `curl` is a PowerShell alias\), the LAN IP from `Get-NetIPConfiguration` \(not",
     "**Network:** the LAN IP from `hostname -I` (not"),
    (r"no curl/PowerShell scaffolding", "no curl scaffolding"),
    (r"the user's Windows PC", "the user's Linux computer ({os}, no screen)"),
    (r"a Windows PC", "a Linux computer ({os})"),
    (r"Windows settings", "system settings"),
    (r"PowerShell / terminal / shell access", "bash / terminal / shell access"),
    (r"(?<!bash, not )\bPowerShell\b", "bash"), (r"\bpowershell\b", "bash"),
]


def for_model(text):
    """Prompt text for this system. On Windows it is returned as is."""
    if WINDOWS or not text:
        return text
    return to_linux(text)


def to_linux(text):
    for pat, rep in _FOR_LINUX:
        text = re.sub(pat, lambda _m, r=rep: r.replace("{os}", os_name()), text)
    return text


def wire_messages(messages):
    """Earlier calls in the history under the name the model knows the shell tool by. The messages themselves are
    not changed (they are saved, and matched by the app's own name)."""
    if WINDOWS:
        return messages
    out = []
    for m in messages:
        if m.get("name") == "powershell":
            m = dict(m, name=SHELL_TOOL)
        if any((tc.get("function") or {}).get("name") == "powershell" for tc in m.get("tool_calls") or []):
            m = dict(m, tool_calls=[
                dict(tc, function=dict(tc["function"], name=SHELL_TOOL))
                if (tc.get("function") or {}).get("name") == "powershell" else tc for tc in m["tool_calls"]])
        out.append(m)
    return out


def open_path(path, reveal=False):
    """Open a file or folder in the desktop's own app. -> False when there is no desktop to open it on."""
    if WINDOWS:
        if reveal:
            subprocess.Popen(["explorer", "/select,", path])
        else:
            os.startfile(path)
        return True
    import shutil
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) or not shutil.which("xdg-open"):
        return False
    subprocess.Popen(["xdg-open", os.path.dirname(path) if reveal else path], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, **detached())
    return True


# an absolute path in text: C:\x, C:/x, or (off Windows) /home/x — not the tail of a URL, a fraction or a/b
ABS_PATH = r"[A-Za-z]:[\\/]" if WINDOWS else r"(?<![\w:/.~<])/(?=[\w.])"
