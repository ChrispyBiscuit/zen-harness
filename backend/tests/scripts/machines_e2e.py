"""Machines on one network, for real: two or three Zazen servers in their own processes find each other, pair with a code
and talk over TLS; then everything that must be refused is tried. Stays on this computer (LWS_NET_BIND)."""
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # backend/
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="zen_net_")
BASE = int(os.environ.get("ZH_NET_TEST_PORT") or 8790)
BOOT = "import web_backend as wb; wb.RESIDENT = True; wb.serve()"
PROCS = {}


def env(name, i):
    d = os.path.join(TMP, name)
    os.makedirs(d, exist_ok=True)
    return dict(os.environ, LWS_DATA_DIR=d, LWS_PORT=str(BASE + i), LWS_NO_SCHEDULER="1", LWS_NO_INDEXER="1", LWS_NO_TELEGRAM="1",
                LWS_NET_BIND="127.0.0.1", LWS_STARTUP_DIR=os.path.join(d, "Startup"),
                LWS_MODELS_DIR=os.path.join(d, "models"), PYTHONIOENCODING="utf-8")


def boot(name, i):
    PROCS[name] = subprocess.Popen([sys.executable, "-c", BOOT], cwd=HERE, env=env(name, i), stderr=subprocess.STDOUT,
                                   stdout=open(os.path.join(TMP, name + ".log"), "ab"))


def up(i):
    for _ in range(240):
        try:
            return urllib.request.urlopen(f"http://127.0.0.1:{BASE + i}/v1/health", timeout=2).read()
        except OSError:
            time.sleep(0.25)
    raise AssertionError(f"server {i} did not start")


def zazen(name, i, *args, want=0):
    r = subprocess.run([sys.executable, os.path.join(HERE, "zazen_cli.py"), "machines", *args], capture_output=True, text=True,
                       encoding="utf-8", timeout=60, env=env(name, i), stdin=subprocess.DEVNULL)
    print(f"{name}$ zazen machines {' '.join(args)}  -> {r.returncode}\n{r.stdout}{r.stderr}", flush=True)
    assert want is None or r.returncode == want, (name, args, r)
    return r.stdout + r.stderr


def view(i):
    return json.load(urllib.request.urlopen(f"http://127.0.0.1:{BASE + i}/api/machines", timeout=30))


def raw(port, path, method="GET", body=None, cert=None):
    """A client that isn't Zazen: any certificate or none. -> (status, body) or ('refused', reason)"""
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.check_hostname, c.verify_mode = False, ssl.CERT_NONE
    if cert:
        c.load_cert_chain(os.path.join(cert, "cert.pem"), os.path.join(cert, "key.pem"))
    req = urllib.request.Request(f"https://127.0.0.1:{port}{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=10, context=c) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except OSError as e:
        return "refused", str(e)


def net(name):
    return os.path.join(TMP, name, "network")


code_ = 1
try:
    w = env("worker", 1)["LWS_DATA_DIR"]                  # the worker has one model and has run it
    os.makedirs(os.path.join(w, "models"))
    open(os.path.join(w, "models", "Tiny-2B-Q4_K_M.gguf"), "wb").write(b"not a real model")
    json.dump({"agent": {"model": "tiny", "model_overrides": {"tiny": {"model_file": "Tiny-2B-Q4_K_M.gguf"}}}},
              open(os.path.join(w, "settings.json"), "w"))
    json.dump({"tiny": [[21.5, None, 1]]}, open(os.path.join(w, "model_speeds.json"), "w"))
    for n, i in (("boss", 0), ("worker", 1), ("stranger", 2)):
        boot(n, i)
    for i in range(3):
        up(i)
    A_PORT, C_PORT = BASE + 5, BASE + 6
    # off by default: nothing listens, nothing is written
    assert view(0)["role"] == "off" and "Off" in zazen("boss", 0) and not os.path.exists(net("boss") + "/key.pem")
    # they find each other
    zazen("worker", 1, "role", "child", "--name", "worker", "--port", str(A_PORT))
    zazen("boss", 0, "role", "parent", "--name", "boss")
    end = time.time() + 15
    while time.time() < end and not (view(0)["found"] and view(1)["found"]):
        time.sleep(0.3)
    assert [m["name"] for m in view(0)["found"]] == ["worker"], view(0)
    assert [m["name"] for m in view(1)["found"]] == ["boss"], view(1)
    # before a code is shown, nothing can be asked, not even to pair
    for path, method in (("/node/status", "GET"), ("/node/unpair", "POST"), ("/api/state", "GET"), ("/v1/runs", "GET"), ("/", "GET")):
        assert raw(A_PORT, path, method, {} if method == "POST" else None)[0] == 403, path
    assert "isn't showing" in zazen("boss", 0, "pair", "worker", "AAAAA-AAAAA", want=1)
    # a wrong code; then the right one, typed sloppily
    code = json.loads(zazen("worker", 1, "code", "--json"))["code"]
    assert "wrong code" in zazen("boss", 0, "pair", "worker", "AAAAA-AAAAA", want=1) and not view(0)["children"]
    zazen("boss", 0, "pair", "worker", code.lower().replace("-", " ").replace("0", "o").replace("1", "l"))
    assert view(1)["parent"]["name"] == "boss" and view(1)["code"] is None
    c = view(0)["children"][0]
    assert c["online"] and c["status"]["name"] == "worker" and c["status"]["busy"] is False, c
    assert "ready" in zazen("boss", 0)
    # the code worked once; a second parent gets nowhere, and a paired child shows no new code
    assert "already paired" in zazen("worker", 1, "code", want=1)
    assert "isn't showing" in zazen("stranger", 2, "pair", f"127.0.0.1:{A_PORT}", code, want=1)
    # refused on every route: no certificate, a stranger's certificate
    zazen("stranger", 2, "role", "parent", "--name", "stranger")
    for path, method in (("/node/status", "GET"), ("/node/unpair", "POST"), ("/nothing", "GET"), ("/node/pair/start", "POST")):
        body = {} if method == "POST" else None
        assert raw(A_PORT, path, method, body)[0] == 403, path
        got = raw(A_PORT, path, method, body, cert=net("stranger"))
        assert got[0] in ("refused", 403), (path, got)
    assert raw(A_PORT, "/node/status", cert=net("boss"))[0] == 200              # the check itself can tell them apart
    # plain HTTP gets nothing
    with socket.create_connection(("127.0.0.1", A_PORT), 5) as s:
        s.sendall(b"GET /node/status HTTP/1.1\r\nHost: x\r\n\r\n")
        s.settimeout(5)
        try:
            assert b"200" not in s.recv(200)
        except OSError:
            pass
    # the app itself never answers through this port, and secrets stay out of the answers
    assert "PRIVATE" not in json.dumps(view(0)) and "cert" not in json.dumps(view(0))
    # the parent sees which models the child has, and how fast they really ran there
    kid = view(0)["children"][0]["status"]["models"]
    assert [(m["name"], m["speed"]["output_tok_s"]) for m in kid] == [("tiny", 21.5)], kid
    assert "tiny" in zazen("boss", 0, "models", "worker") and "21.5 tok/s" in zazen("boss", 0, "models")
    # it survives a restart of the child
    PROCS["worker"].kill()
    PROCS["worker"].wait()
    assert "offline" in zazen("boss", 0)
    boot("worker", 1)
    up(1)
    assert view(0)["children"][0]["online"]
    # another machine takes the child's address: it is not believed
    PROCS["worker"].kill()
    PROCS["worker"].wait()
    zazen("stranger", 2, "role", "child", "--port", str(A_PORT))
    c = view(0)["children"][0]
    assert not c["online"] and "certificate" in c["problem"], c
    zazen("stranger", 2, "role", "off")
    boot("worker", 1)
    up(1)
    # leaving: the parent is refused at once, with the certificate it still has
    zazen("worker", 1, "leave", "--yes")
    assert raw(A_PORT, "/node/status", cert=net("boss"))[0] in ("refused", 403)
    assert "offline" in zazen("boss", 0)
    assert "couldn't be told" in zazen("boss", 0, "remove", "worker", "--yes")
    # five wrong guesses use a code up, even for the one who knows it
    code = json.loads(zazen("worker", 1, "code", "--json"))["code"]
    for _ in range(5):
        zazen("boss", 0, "pair", f"127.0.0.1:{A_PORT}", "BBBBB-BBBBB", want=1)
    zazen("boss", 0, "pair", f"127.0.0.1:{A_PORT}", code, want=1)
    # pair again, then the parent removes it: the child knows
    code = json.loads(zazen("worker", 1, "code", "--json"))["code"]
    zazen("boss", 0, "pair", f"127.0.0.1:{A_PORT}", code)
    assert "needs" not in zazen("boss", 0, "role", "child", want=1)              # it has a child: refused
    zazen("boss", 0, "remove", "worker", "--yes")
    assert view(1)["parent"] is None and raw(A_PORT, "/node/status", cert=net("boss"))[0] in ("refused", 403)
    # off again: the port is closed
    zazen("worker", 1, "role", "off")
    assert raw(A_PORT, "/node/status")[0] == "refused"
    if os.name != "nt":
        assert oct(os.stat(net("boss") + "/key.pem").st_mode)[-3:] == "600"
    print("ALL OK")
    code_ = 0
except BaseException:
    import traceback
    traceback.print_exc()
    for n in PROCS:
        print(f"--- {n}.log\n" + open(os.path.join(TMP, n + ".log"), encoding="utf-8", errors="replace").read()[-2500:])
finally:
    for p in PROCS.values():
        p.kill()
        p.wait()
    sys.stdout.flush()
    shutil.rmtree(TMP, ignore_errors=True)
    os._exit(code_)
