"""Shared by the `zazen` command's modules: colours, errors and exit codes, and calls to the running app."""
import json
import os
import sys
import time
import urllib.error
import urllib.request

TTY = sys.stdout.isatty()


def _c(code, text):
    return f"\033[{code}m{text}\033[0m" if TTY and not os.environ.get("NO_COLOR") else text


def dim(t): return _c("2", t)
def bold(t): return _c("1", t)
def red(t): return _c("31", t)
def green(t): return _c("32", t)
def yellow(t): return _c("33", t)


# Exit codes, the same for every command (docs/cli.md)
OK, FAILED, USAGE, NOT_RUNNING, DENIED, INTERRUPTED = 0, 1, 2, 3, 4, 130


class Fail(Exception):
    """An error to print as one line. code: the exit code."""

    def __init__(self, msg, code=FAILED):
        super().__init__(msg)
        self.code = code


def show(rows, as_json, line, empty="(none)"):
    """A list: one line per item, or the items as JSON."""
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
    else:
        print("\n".join(line(r) for r in rows) or dim(empty))


def confirm(question, yes):
    """Ask before something that can't be taken back. Without a terminal, --yes is required."""
    if yes:
        return
    if not sys.stdin.isatty():
        raise Fail(f"{question} Nobody can answer here: add --yes to do it.", USAGE)
    if input(f"{question} [y/N] ").strip().lower() not in ("y", "yes"):
        raise Fail("nothing was changed")


def short(text, n=160):
    one = " ".join(str(text or "").split())
    return one if len(one) <= n else one[:n - 1] + "…"


def gib(mib):
    return f"{mib / 1024:.1f} GB" if mib >= 1024 else f"{mib} MB"


def when(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "-"


# ---------------------------------------------------------------------------------------------------- the service
def port():
    import harness_mcp
    return harness_mcp.service_config()[0]


def call(method, path, body=None, timeout=60):
    req = urllib.request.Request(f"http://127.0.0.1:{port()}{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            msg = json.load(e).get("error") or str(e)
        except ValueError:
            msg = str(e)
        raise Fail(msg)
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        raise Fail(f"Zazen isn't answering on port {port()} ({getattr(e, 'reason', e)}). Start it with: zazen start", NOT_RUNNING)


def health():
    import harness_mcp
    return harness_mcp._healthy(port())


def wait_up(seconds=90):
    end = time.time() + seconds
    while time.time() < end:
        if health():
            return True
        time.sleep(0.5)
    return False


def ensure_up():
    if health():
        return
    import autostart
    print(dim("Starting Zazen…"), file=sys.stderr)
    if os.name == "nt":                                    # the same background service the tray uses
        import harness_mcp
        if not harness_mcp.start_service(port()):
            raise Fail("Zazen didn't start. See: zazen logs", NOT_RUNNING)
        return
    if not autostart.start_unit():
        raise Fail("Zazen isn't running and isn't installed as a service. Run: zazen service on   (or: zazen serve)",
                   NOT_RUNNING)
    if not wait_up():
        raise Fail("the service was started but doesn't answer. See: zazen logs", NOT_RUNNING)
