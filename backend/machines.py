"""Zazen machines on one network: they find each other, a parent is paired with children, and only a paired parent can
talk to a child (plans/harness-network.md, phase 1).

  identity    a key and a self-signed certificate made once per install; its SHA-256 is the machine's id
  discovery   a small UDP announcement (multicast and broadcast). It is a hint: it grants nothing and proves nothing
  pairing     a one-time code shown on the child is typed on the parent. Both prove they know it over the two certificate
              fingerprints, so nobody in between can swap a certificate; then each pins the other's
  listener    a child's own TLS port. Every route except pairing needs the pinned parent's certificate

Nothing runs while the role is "off" (the default). Kept in <data>/network: key.pem, cert.pem, state.json.
"""
import asyncio
import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import struct
import threading
import time

import aiohttp
from aiohttp import web

import paths

ROLES = ("off", "child", "parent")
PORT, BEACON_PORT = 8767, 8768
GROUP = "239.255.87.67"
ANNOUNCE_EVERY, FORGET_AFTER = 10, 35
CODE_LIFE, CODE_TRIES = 600, 5
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"          # no I, L, O, U: they are misread
MAX_BODY = 2 * 1024 * 1024


class NetError(Exception):
    pass


def log(msg):
    print(time.strftime("%H:%M:%S"), "[network]", msg, flush=True)


def clean_name(s):
    return re.sub(r"[^\w .()-]", "", str(s or ""))[:40].strip()


# ============================================================================ identity
def _dir():
    d = paths.data("network")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def _write(path, data):
    """Atomic, and readable by this account only (the folder's owner; on Windows the profile's own permissions)."""
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def fingerprint(der):
    return hashlib.sha256(der).hexdigest()


def cert_id(pem):
    """The id of a certificate given as text. Raises NetError when it isn't exactly one certificate."""
    from cryptography import x509
    try:
        certs = x509.load_pem_x509_certificates(pem.encode("ascii"))
    except (ValueError, AttributeError):
        certs = []
    if len(certs) != 1 or len(pem) > 4096:
        raise NetError("that is not a valid certificate")
    from cryptography.hazmat.primitives.serialization import Encoding
    return fingerprint(certs[0].public_bytes(Encoding.DER))


def identity():
    """-> (key file, certificate file, certificate text, id), made the first time."""
    key_p, cert_p = os.path.join(_dir(), "key.pem"), os.path.join(_dir(), "cert.pem")
    if not (os.path.isfile(key_p) and os.path.isfile(cert_p)):
        try:
            from cryptography import x509
        except ImportError:
            raise NetError("the Python package 'cryptography' is missing (it is in requirements.txt)")
        from cryptography.hazmat.primitives import hashes, serialization as ser
        from cryptography.hazmat.primitives.asymmetric import ec
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "zazen")])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                # pinned, not judged by date: a machine whose clock is wrong must still connect
                .not_valid_before(dt.datetime(2000, 1, 1)).not_valid_after(dt.datetime(2100, 1, 1))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .sign(key, hashes.SHA256()))
        _write(key_p, key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
        _write(cert_p, cert.public_bytes(ser.Encoding.PEM))
    with open(cert_p, encoding="ascii") as f:
        pem = f.read()
    return key_p, cert_p, pem, cert_id(pem)


# ============================================================================ what is remembered
_lock = threading.RLock()


def load():
    try:
        with open(os.path.join(_dir(), "state.json"), encoding="utf-8") as f:
            st = json.load(f)
    except FileNotFoundError:
        st = {}
    return {"role": "off", "name": "", "port": PORT, "parent": None, "children": [], **st}


def update(fn):
    with _lock:
        st = load()
        fn(st)
        _write(os.path.join(_dir(), "state.json"), json.dumps(st, indent=1).encode())
    return st


def my_name(st=None):
    return (st or load())["name"] or clean_name(socket.gethostname()) or "zazen"


# ============================================================================ the pairing code
def new_code():
    c = "".join(secrets.choice(ALPHABET) for _ in range(10))          # 50 bits, and each guess costs one scrypt
    return f"{c[:5]}-{c[5:]}"


def _norm(code):
    return re.sub(r"[^0-9A-Z]", "", str(code).upper()).translate(str.maketrans("OIL", "011"))


def _proofs(code, parent_id, child_id, n_parent, n_child):
    """What only someone who knows the code can compute, bound to both certificates. -> (parent's, child's)"""
    ctx = "|".join(("zazen-pair-1", parent_id, child_id, n_parent, n_child)).encode()
    key = hashlib.scrypt(_norm(code).encode(), salt=hashlib.sha256(ctx).digest(), n=2 ** 15, r=8, p=1,
                         maxmem=64 * 1024 * 1024)
    return tuple(hmac.new(key, who + ctx, hashlib.sha256).hexdigest() for who in (b"parent|", b"child|"))


# ============================================================================ TLS
def _server_ctx(st):
    key, cert, _pem, _id = identity()
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    c.minimum_version = ssl.TLSVersion.TLSv1_3
    c.load_cert_chain(cert, key)
    c.verify_mode = ssl.CERT_OPTIONAL                  # pairing has no certificate yet; _guard() asks for it elsewhere
    c.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    if st["parent"]:
        c.load_verify_locations(cadata=st["parent"]["cert"])
    return c


def _client_ctx(pinned=None, show_mine=True):
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.minimum_version = ssl.TLSVersion.TLSv1_3
    c.check_hostname = False                           # the certificate itself is pinned; names and addresses change
    if pinned:
        if show_mine:
            key, cert, _pem, _id = identity()
            c.load_cert_chain(cert, key)
        c.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        c.load_verify_locations(cadata=pinned)
    else:
        c.verify_mode = ssl.CERT_NONE                  # pairing only: the proofs below cover the certificate we saw
    return c


def _peer_id(transport):
    s = transport.get_extra_info("ssl_object") if transport else None
    der = s.getpeercert(True) if s else None
    return fingerprint(der) if der else ""


# ============================================================================ discovery
class Beacon(threading.Thread):
    """Announces this machine and listens for others. Everything received is untrusted text."""

    def __init__(self, role, port, my_id):
        super().__init__(daemon=True, name="zazen-beacon")
        self.role, self.port, self.id = role, port, my_id
        self.seen, self.lock, self.stopping = {}, threading.Lock(), threading.Event()
        self.ask, self.told, self.joined, self.error = True, 0.0, set(), ""

    @staticmethod
    def interfaces():
        """[(address, broadcast address)] of the IPv4 interfaces that are up."""
        only = os.environ.get("LWS_NET_BIND")          # tests stay on this computer
        if only:
            return [(only, None)]
        import psutil
        stats, out = psutil.net_if_stats(), []
        for name, addrs in psutil.net_if_addrs().items():
            if name in stats and not stats[name].isup:
                continue
            for a in addrs:
                if a.family == socket.AF_INET and not a.address.startswith("127."):
                    try:
                        net = ipaddress.IPv4Network(f"{a.address}/{a.netmask or 32}", strict=False)
                    except ValueError:
                        continue
                    out.append((a.address, str(net.broadcast_address) if net.prefixlen < 31 else None))
        return out

    def _tell(self, sock, ask=False):
        import help_api
        msg = json.dumps({"zazen": 1, "id": self.id, "name": my_name(), "role": self.role, "port": self.port,
                          "version": help_api.version(), **({"ask": 1} if ask else {})}).encode()
        for ip, bcast in self.interfaces():
            if ip not in self.joined:
                try:
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                    struct.pack("4s4s", socket.inet_aton(GROUP), socket.inet_aton(ip)))
                except OSError:
                    pass                               # already a member, or an interface without multicast
                self.joined.add(ip)
            for dest in (GROUP, bcast):
                if dest:
                    try:
                        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
                        sock.sendto(msg, (dest, BEACON_PORT))
                    except OSError:
                        pass
        self.told = time.time()

    def _hear(self, data, addr):
        try:
            m = json.loads(data.decode("utf-8"))
            if m.get("zazen") != 1 or not re.fullmatch(r"[0-9a-f]{64}", m["id"]) or m["id"] == self.id \
                    or m["role"] not in ("child", "parent") or not 0 < int(m["port"]) < 65536:
                return False
            row = {"id": m["id"], "name": clean_name(m.get("name")) or "unnamed", "role": m["role"], "address": addr[0],
                   "port": int(m["port"]), "version": clean_name(m.get("version")), "t": time.time()}
        except (ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError):
            return False
        with self.lock:
            self._forget()
            if row["id"] in self.seen or len(self.seen) < 64:
                self.seen[row["id"]] = row
        return bool(m.get("ask"))

    def _forget(self):
        old = time.time() - FORGET_AFTER
        self.seen = {k: v for k, v in self.seen.items() if v["t"] > old}

    def found(self):
        with self.lock:
            self._forget()
            return [dict(v) for v in self.seen.values()]

    def run(self):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)          # this network only
            sock.bind((("" if os.name != "nt" else os.environ.get("LWS_NET_BIND") or ""), BEACON_PORT))
        except OSError as e:
            self.error = f"can't look for other machines (UDP port {BEACON_PORT}: {e}); add them by address"
            log(self.error)
            return
        sock.settimeout(0.5)
        with sock:
            while not self.stopping.is_set():
                if self.ask or time.time() - self.told > ANNOUNCE_EVERY:
                    self._tell(sock, self.ask)
                    self.ask = False
                try:
                    data, addr = sock.recvfrom(2048)
                except (TimeoutError, ConnectionResetError):
                    continue
                except OSError:
                    time.sleep(0.5)
                    continue
                if self._hear(data, addr) and time.time() - self.told > 1:         # someone just started: answer now
                    self._tell(sock)


# ============================================================================ the running part
class Network:
    def __init__(self):
        self.beacon = self.runner = self.ctx = None
        self.error, self.code, self.pending = "", None, {}
        self.switch, self.check = asyncio.Lock(), asyncio.Lock()

    # ---- on and off
    async def start(self):
        st = load()
        if st["role"] == "off":
            return
        try:
            my_id = (await asyncio.to_thread(identity))[3]
            if st["role"] == "child":
                await self._listen(st)
        except (NetError, OSError, ssl.SSLError) as e:
            self.error = str(e)
            log(f"not started: {e}")
            return
        self.beacon = Beacon(st["role"], st["port"], my_id)
        self.beacon.start()
        log(f"on as {st['role']} '{my_name(st)}' ({my_id[:12]})" + (f", port {st['port']}" if st["role"] == "child" else ""))

    async def stop(self):
        self.code, self.error, self.pending = None, "", {}
        if self.beacon:
            self.beacon.stopping.set()
        if self.runner:
            await self.runner.cleanup()
        self.beacon = self.runner = self.ctx = None

    async def set_role(self, role, name=None, port=None):
        if role not in ROLES:
            raise NetError(f"the role is one of: {', '.join(ROLES)}")
        async with self.switch:
            st = load()
            if role == "parent" and st["parent"]:
                raise NetError(f"this machine is a child of '{st['parent']['name']}'; leave it first")
            if role == "child" and st["children"]:
                raise NetError("this machine has children; remove them first")
            if port is not None and not 1024 <= int(port) <= 65535:
                raise NetError("the port is a number from 1024 to 65535")
            if role != "off":
                await asyncio.to_thread(identity)              # fails here, before anything is saved

            def change(s):
                s["role"] = role
                if name is not None:
                    s["name"] = clean_name(name)
                if port is not None:
                    s["port"] = int(port)
            update(change)
            await self.stop()
            await self.start()
            if self.error:
                raise NetError(self.error)

    async def _listen(self, st):
        app = web.Application(middlewares=[self._guard], client_max_size=MAX_BODY)
        app.router.add_post("/node/pair/start", self._pair_start)
        app.router.add_post("/node/pair/finish", self._pair_finish)
        app.router.add_get("/node/status", self._node_status)
        app.router.add_post("/node/unpair", self._node_unpair)
        import machine_jobs
        machine_jobs.add_routes(self, app.router)
        self.ctx = _server_ctx(st)
        self.runner = web.AppRunner(app, access_log=None, shutdown_timeout=3)
        await self.runner.setup()
        try:
            await web.TCPSite(self.runner, os.environ.get("LWS_NET_BIND") or "0.0.0.0", st["port"],
                              ssl_context=self.ctx).start()
        except OSError as e:
            await self.runner.cleanup()
            self.runner = None
            raise NetError(f"port {st['port']} is taken ({e.strerror or e}); choose another")

    # ---- child: who may ask what
    @web.middleware
    async def _guard(self, req, handler):
        """Everything except pairing: only the machine pinned as parent NOW, whatever the TLS layer accepted earlier."""
        try:
            if req.path in ("/node/pair/start", "/node/pair/finish"):
                if not self._code_ok():
                    return _err(403, "this machine isn't showing a pairing code")
            else:
                parent, peer = load()["parent"], _peer_id(req.transport)
                if not parent or not peer or not hmac.compare_digest(peer, parent["id"]):
                    # A former parent can't get in to be told so: TLS drops its certificate. It may ask without one (each()).
                    known = bool(parent) and req.headers.get("X-Zazen-Id") == parent["id"]
                    return web.json_response({"error": "not paired with this machine", "known": known}, status=403)
                log(f"{parent['name']}: {req.method} {req.path}")
            return await handler(req)
        except web.HTTPException as e:
            return _err(e.status, e.reason)
        except NetError as e:
            return _err(400, str(e))
        except (ValueError, KeyError, TypeError, AttributeError):
            return _err(400, "bad request")

    def _code_ok(self):
        c = self.code
        if c and (time.time() > c["expires"] or c["tries"] <= 0):
            self.code = c = None
        return c

    def show_code(self):
        st = load()
        if st["role"] != "child" or not self.runner:
            raise NetError("only a running child shows a pairing code")
        if st["parent"]:
            raise NetError(f"already paired with '{st['parent']['name']}'; leave it first")
        self.pending = {}
        self.code = {"code": new_code(), "expires": time.time() + CODE_LIFE, "tries": CODE_TRIES}
        return {"code": self.code["code"], "expires": self.code["expires"], "name": my_name(st), "port": st["port"]}

    async def _pair_start(self, req):
        b = await req.json()
        now = time.time()
        self.pending = {k: v for k, v in self.pending.items() if v["t"] > now - 60}
        if len(self.pending) >= 8:
            return _err(429, "too many pairing attempts; wait a minute")
        if not re.fullmatch(r"[0-9a-f]{64}", b["nonce"]):
            return _err(400, "bad request")
        n = secrets.token_hex(32)
        self.pending[n] = {"t": now, "cert": b["cert"], "id": cert_id(b["cert"]), "nonce": b["nonce"],
                           "name": clean_name(b.get("name")) or "unnamed"}
        return web.json_response({"nonce": n, "name": my_name(), "cert": identity()[2]})

    async def _pair_finish(self, req):
        b = await req.json()
        p, c = self.pending.pop(b["nonce"], None), self._code_ok()
        if not p or not c:
            return _err(403, "this pairing attempt has expired; start again")
        c["tries"] -= 1                                    # counted before the check: parallel guesses don't get extra
        my_id = identity()[3]
        async with self.check:                             # one at a time: each check costs 32 MB and some CPU
            theirs, mine = await asyncio.to_thread(_proofs, c["code"], p["id"], my_id, p["nonce"], b["nonce"])
        if not hmac.compare_digest(theirs, str(b["proof"])):
            log(f"wrong pairing code from {req.remote} ({c['tries']} tries left)")
            return _err(403, "wrong code" if c["tries"] > 0 else "wrong code; this code is now used up, make a new one")
        if self.code is not c or load()["parent"]:         # used, replaced or expired while we were checking
            return _err(403, "this pairing attempt has expired; start again")
        self.code, self.pending = None, {}
        update(lambda s: s.update(parent={"id": p["id"], "name": p["name"], "cert": p["cert"], "paired": time.time()}))
        self.ctx.load_verify_locations(cadata=p["cert"])   # new connections may present it
        log(f"paired with parent '{p['name']}' ({p['id'][:12]}) at {req.remote}")
        return web.json_response({"proof": mine})

    async def _node_status(self, req):
        return web.json_response(await asyncio.to_thread(machine_status))

    async def _node_unpair(self, req):
        self._drop_parent("the parent removed this machine")
        return web.json_response({"ok": True})

    def _drop_parent(self, why):
        update(lambda s: s.update(parent=None))            # _guard refuses the old one from here on
        import machine_jobs
        machine_jobs.cancel_all()                          # its work ends with it
        log(why)

    async def leave(self):
        async with self.switch:
            st = load()
            if not st["parent"]:
                raise NetError("this machine has no parent")
            self._drop_parent(f"left parent '{st['parent']['name']}'")
            await self.stop()                              # also ends its open connections
            await self.start()
        return st["parent"]["name"]

    # ---- parent
    def _find(self, target):
        """(address, port, id or '') for a found machine's name or id, or an address[:port]."""
        t = str(target or "").strip()
        rows = [m for m in (self.beacon.found() if self.beacon else []) if m["role"] == "child"]
        hits = [m for m in rows if m["name"].lower() == t.lower()] or [m for m in rows if len(t) >= 4 and m["id"].startswith(t.lower())]
        if len(hits) > 1:
            raise NetError(f"more than one machine is called '{t}'; use its id or address")
        if hits:
            return hits[0]["address"], hits[0]["port"], hits[0]["id"]
        m = re.fullmatch(r"([A-Za-z0-9.-]+)(?::(\d{1,5}))?", t)
        if not m or ("." not in t and t != "localhost"):
            raise NetError(f"no child called '{t}' was found. Is it on? Otherwise use its address, such as 192.168.1.20")
        return m[1], int(m[2] or PORT), ""

    async def pair(self, target, code):
        if load()["role"] != "parent":
            raise NetError("this machine isn't a parent")
        if len(_norm(code)) != 10:
            raise NetError("the code has 10 letters and digits")
        host, port, _id = self._find(target)
        _k, _c, pem, my_id = identity()
        nonce = secrets.token_hex(32)
        # This connection isn't trusted, and doesn't need to be: the proofs cover both certificates, and every later
        # connection only accepts the one that was proven here.
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=_client_ctx())) as s:
            a = await _ask(s, "POST", host, port, "/node/pair/start", {"cert": pem, "nonce": nonce, "name": my_name()}, 20)
            try:
                child_pem, child_id = a["cert"], cert_id(a["cert"])
                mine, theirs = await asyncio.to_thread(_proofs, code, my_id, child_id, nonce, str(a["nonce"]))
            except (KeyError, TypeError):
                raise NetError(f"{host}:{port} doesn't answer like a Zazen machine")
            if child_id == my_id:
                raise NetError("that is this machine")
            b = await _ask(s, "POST", host, port, "/node/pair/finish", {"nonce": a["nonce"], "proof": mine}, 20)
        if not hmac.compare_digest(theirs, str(b.get("proof"))):
            raise NetError("the other side doesn't know the code: it is not the machine that showed it. Not paired")
        row = {"id": child_id, "name": clean_name(a.get("name")) or "unnamed", "cert": child_pem, "address": host,
               "port": port, "paired": time.time()}
        update(lambda s: s.update(children=[c for c in s["children"] if c["id"] != child_id] + [row]))
        log(f"paired with child '{row['name']}' ({child_id[:12]}) at {host}:{port}")
        return {k: row[k] for k in ("id", "name", "address", "port")}

    async def call(self, child, method, path, body=None, timeout=8):
        return await self.each(child, lambda s, host, port: _ask(s, method, host, port, path, body, timeout))

    async def each(self, child, go):
        """go(session, host, port) with a paired child, at its last address or where it announces itself now. Only its
        certificate counts."""
        places = [(child["address"], child["port"])]
        for m in self.beacon.found() if self.beacon else []:
            if m["id"] == child["id"] and (m["address"], m["port"]) not in places:
                places.insert(0, (m["address"], m["port"]))
        ctx = await asyncio.to_thread(_client_ctx, child["cert"])
        for i, (host, port) in enumerate(places):
            try:
                async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ctx)) as s:
                    out = await go(s, host, port)
            except Unreachable as e:
                if e.sent and await self._forgotten(child, host, port):
                    raise NetError(f"{child['name']} is no longer paired with this machine. Remove it here, then pair again")
                if i + 1 == len(places) or e.sent:
                    raise
                continue
            if (host, port) != (child["address"], child["port"]):       # it moved, and proved it is the same machine
                update(lambda st: [c.update(address=host, port=port) for c in st["children"] if c["id"] == child["id"]])
            return out

    async def _forgotten(self, child, host, port):
        """The connection was dropped: because the child has unpaired us? Its own certificate vouches for the answer."""
        ctx = await asyncio.to_thread(_client_ctx, child["cert"], False)
        try:
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ctx)) as s:
                async with s.get(f"https://{host}:{port}/node/status", headers={"X-Zazen-Id": identity()[3]}, allow_redirects=False,
                                 timeout=aiohttp.ClientTimeout(total=5)) as r:
                    return r.status == 403 and json.loads(await r.content.read(4096)).get("known") is False
        except (*CONNECTION_ERRORS, ValueError, AttributeError):
            return False

    async def remove(self, target):
        """Forget a child, and tell it if it can be reached. -> (name, told?)"""
        c = child_named(target)
        try:
            await self.call(c, "POST", "/node/unpair", {})
            told = True
        except NetError:
            told = False
        update(lambda s: s.update(children=[x for x in s["children"] if x["id"] != c["id"]]))
        log(f"removed child '{c['name']}'")
        return c["name"], told

    async def free(self, timeout=3):
        """The children that would start a job at once, for the agent: ["alpha: qwen4-35b, 22 tok/s, ..."]. Asked at the start of a message, so a
        machine that is off costs no more than `timeout`."""
        async def one(child):
            try:
                s = clean_report(await asyncio.wait_for(self.call(child, "GET", "/node/status", timeout=timeout), timeout + 1))
            except (NetError, TimeoutError):
                return None
            m = next((m for m in s.get("models") or [] if m.get("current")), None)
            if s.get("busy") or s.get("paused") or s.get("queued") or not m:
                return None
            tps = (m.get("speed") or {}).get("output_tok_s")
            return f"{child['name']}: {os.path.basename(m['name'])}" + (f", {tps:g} tok/s" if tps else "") + (", reads images" if m.get("vision") else "")
        return [r for r in await asyncio.gather(*(one(c) for c in load()["children"])) if r]

    async def view(self):
        """Everything the Machines panel and `zazen machines` show."""
        st = load()
        out = {"role": st["role"], "name": my_name(st), "port": st["port"], "id": "", "running": bool(self.beacon),
               "error": self.error or (self.beacon.error if self.beacon else ""), "parent": None, "children": [],
               "found": [], "code": None, "may": st.get("may") or "ask", "jobs": [], "models": await asyncio.to_thread(own_models)}
        if st["role"] == "off":
            return out
        try:
            out["id"] = identity()[3]
        except NetError as e:
            out["error"] = str(e)
            return out
        if st["parent"]:
            out["parent"] = {k: st["parent"][k] for k in ("id", "name", "paired")}
        c = self._code_ok()
        if c:
            out["code"] = {"code": c["code"], "expires": c["expires"]}
        if st["role"] == "parent":
            import machine_jobs
            out["jobs"] = machine_jobs.running()

            async def one(child):
                row = {k: child[k] for k in ("id", "name", "address", "port", "paired")}
                try:
                    return {**row, "online": True, "status": clean_report(await self.call(child, "GET", "/node/status"))}
                except NetError as e:
                    return {**row, "online": False, "problem": str(e)}
            out["children"] = list(await asyncio.gather(*(one(c) for c in st["children"])))
        known = {c["id"] for c in st["children"]} | ({st["parent"]["id"]} if st["parent"] else set())
        out["found"] = [{k: m[k] for k in ("id", "name", "role", "address", "port", "version")}
                        for m in (self.beacon.found() if self.beacon else []) if m["id"] not in known]
        return out


class Unreachable(NetError):
    """No answer. sent: the request may have arrived all the same."""
    sent = False


CONNECTION_ERRORS = (TimeoutError, ssl.SSLError, aiohttp.ClientError)


def unreachable(e, host, port):
    off = f"no answer from {host}:{port}: it is off, or a firewall blocks TCP port {port}"
    if isinstance(e, aiohttp.ClientConnectorCertificateError):
        return Unreachable(f"another machine answers at {host}:{port} (its certificate is not the paired one)")
    if isinstance(e, aiohttp.ServerTimeoutError) and "onnect" in str(e) or \
            isinstance(e, aiohttp.ClientConnectorError) and not isinstance(e, aiohttp.ClientSSLError):
        return Unreachable(off)
    refused = isinstance(e, (aiohttp.ClientSSLError, ssl.SSLError, aiohttp.ServerDisconnectedError, aiohttp.ClientOSError))
    out = Unreachable(f"{host}:{port} refused the connection; if it was unpaired there, remove it and pair again" if refused else off)
    out.sent = not isinstance(e, aiohttp.ClientSSLError)
    return out


def child_named(target):
    t, rows = str(target or "").strip().lower(), load()["children"]
    hits = [c for c in rows if c["id"] == t] or [c for c in rows if c["name"].lower() == t] \
        or [c for c in rows if len(t) >= 4 and c["id"].startswith(t)]
    if len(hits) != 1:
        raise NetError(f"{'more than one' if hits else 'no'} paired machine matches '{target}'")
    return hits[0]


async def _ask(session, method, host, port, path, body, timeout):
    """One request -> the JSON answer. NetError with a sentence a person can use."""
    try:
        async with session.request(method, f"https://{host}:{port}{path}", json=body, allow_redirects=False,
                                   timeout=aiohttp.ClientTimeout(total=timeout, sock_connect=4)) as r:
            raw = await r.content.read(MAX_BODY * 4)
            try:
                out = json.loads(raw)
            except ValueError:
                out = None
            if not isinstance(out, dict):
                raise NetError(f"{host}:{port} doesn't answer like a Zazen machine")
            if r.status != 200:
                raise NetError(clean_text(out.get("error")) or f"HTTP {r.status}")
            return out
    except CONNECTION_ERRORS as e:
        raise unreachable(e, host, port)


def clean_text(s):
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(s or ""))[:300]


def own_models():
    import model_report
    import web_backend as wb
    try:
        return model_report.models(wb.STORE.settings.get("agent") or {})
    except Exception as e:                             # a broken model file must not hide the machine
        log(f"can't list the models: {type(e).__name__}: {e}")
        return []


def clean_report(s):
    """A child's answer, reduced to what is expected: it is shown to people and read by the parent's agent."""
    def num(v):
        return round(float(v), 1) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1e9 else None

    def model(m):
        sp = m.get("speed") if isinstance(m.get("speed"), dict) else None
        return {**{k: clean_text(m.get(k))[:200] for k in ("name", "about", "parameters", "quant", "architecture")},
                **{k: num(m.get(k)) for k in ("context", "size_gb")},
                **{k: m.get(k) is True for k in ("vision", "current", "mixture_of_experts")},
                "speed": {k: num(sp.get(k)) for k in ("output_tok_s", "prompt_tok_s", "runs")} if sp else None}
    g = s.get("gpu") if isinstance(s.get("gpu"), dict) else None
    ms = s.get("models") if isinstance(s.get("models"), list) else []
    return {**{k: clean_text(s.get(k))[:120] for k in ("name", "version", "platform", "os", "model")},
            **{k: num(s.get(k)) for k in ("queued", "ram_mib", "ram_free_mib", "disk_free_mib")},
            "busy": s.get("busy") is True, "paused": s.get("paused") is True,
            "gpu": {"name": clean_text(g.get("name"))[:80], "vram_mib": num(g.get("vram_mib"))} if g else None,
            "models": [model(m) for m in ms[:60] if isinstance(m, dict)]}


def has_children():
    st = load()
    return st["role"] == "parent" and bool(st["children"])


def for_agent(v):
    """What the parent's agent reads to weigh one machine and model against another."""
    import model_report
    out = [f"This machine ({v['name']}):"] + [f"  - {model_report.line(m)}" for m in v["models"]]
    for c in v["children"]:
        s = c.get("status") or {}
        if not c["online"]:
            out += ["", f"{c['name']}: offline"]
            continue
        g = s.get("gpu")
        out += ["", f"{c['name']}: {'busy' if s['busy'] else 'free'}" + (f", {s['queued']:.0f} queued" if s.get("queued") else "")
                + f"; {s['os'] or s['platform']}; {g['name'] + ', ' + str(round((g['vram_mib'] or 0) / 1024)) + ' GB' if g else 'no GPU'}"
                + (f"; {s['ram_mib'] / 1024:.0f} GB RAM" if s.get("ram_mib") else "")]
        out += [f"  - {model_report.line(m)}" for m in s["models"]] or ["  - no models"]
    return "\n".join(out + ["", "Speeds are medians of real runs on that machine. Larger models usually reason better and run slower; "
                             "'not measured' means that model has not run there yet."])


def machine_status():
    """What a child tells its parent about itself."""
    import platform
    import psutil
    import harness_api
    import help_api
    import osproc
    import web_backend as wb
    out = {"name": my_name(), "version": help_api.version(), "platform": platform.system().lower(),
           "model": (wb.STORE.settings.get("agent") or {}).get("model") or "", "models": own_models()}
    h = harness_api.status()
    out.update({k: h.get(k) for k in ("busy", "queued", "paused")})
    vm, disk = psutil.virtual_memory(), psutil.disk_usage(paths.data_dir())
    out.update(ram_mib=vm.total >> 20, ram_free_mib=vm.available >> 20, disk_free_mib=disk.free >> 20)
    try:
        out["os"] = osproc.os_name()
        import hardware
        g = hardware.primary()
        out["gpu"] = {"name": g["name"], "vram_mib": g["vram_mib"]} if g else None
    except Exception:
        out["gpu"] = None
    return out


def _err(status, msg):
    return web.json_response({"error": msg}, status=status)


NET = Network()
