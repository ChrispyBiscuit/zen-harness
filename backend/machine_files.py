"""Files between a parent and its child (plans/harness-network.md, phase 3), and choosing a machine by plain rules.

  to the child     files go with a job: sent first, checked by size and SHA-256, then put with the job's chat like attachments
  from the child   only what the job's chat has to do with: its own working folder, what was sent to it, and files it made or
                   changed elsewhere, by the child's own records. Links are followed before that is checked
"""
import asyncio
import hashlib
import json
import os
import re
import shutil
import time
from urllib.parse import quote

import aiohttp
from aiohttp import web

import machines
import paths
from machines import NetError, clean_text

MAX_FILE, MAX_FILES, MAX_WAITING = 200 * 1024 * 1024, 20, 2 * 1024 ** 3
CHUNK = 1 << 18
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}


def safe_name(s):
    """A plain file name on Windows and Linux alike, whatever the other machine says."""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", str(s or "")).strip(". ")
    if len(s) > 120:
        root, ext = os.path.splitext(s)
        s = root[:120 - len(ext[:12])] + ext[:12]
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", s):
        s = "_" + s
    return s or "file"


def sha(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


# ============================================================================ on the child
def _inbox(jid=""):
    if jid and not re.fullmatch(r"[0-9a-f]{32}", jid):
        raise NetError("bad request")
    return os.path.join(machines._dir(), "inbox", jid) if jid else os.path.join(machines._dir(), "inbox")


def _waiting():
    """Bytes of files whose job never came; what is older than a day goes."""
    total = 0
    for d in os.scandir(_inbox()) if os.path.isdir(_inbox()) else []:
        if time.time() - d.stat().st_mtime > 86400:
            shutil.rmtree(d.path, ignore_errors=True)
            continue
        total += sum(os.path.getsize(os.path.join(p, f)) for p, _d, fs in os.walk(d.path) for f in fs)
    return total


async def take(req):
    """PUT one file of a job that is about to be sent. Asking again for a file that is here is answered at once."""
    jid, n = req.match_info["job"], int(req.match_info["n"])
    name, size, want = safe_name(req.query["name"]), int(req.query["size"]), req.query["sha256"]
    if not 0 <= n < MAX_FILES or not 0 <= size <= MAX_FILE or not re.fullmatch(r"[0-9a-f]{64}", want):
        raise NetError("that file is too large to send" if size > MAX_FILE else "bad request")
    folder = os.path.join(_inbox(jid), str(n))
    dest = os.path.join(folder, name)
    if os.path.isfile(dest) and os.path.getsize(dest) == size and await asyncio.to_thread(sha, dest) == want:
        return web.json_response({"ok": True})
    if await asyncio.to_thread(_waiting) + size > MAX_WAITING or shutil.disk_usage(machines._dir()).free < size + 1024 ** 3:
        raise NetError("not enough room for this file on that machine")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    h, got, tmp = hashlib.sha256(), 0, os.path.join(folder, f"{time.time_ns()}.part")
    try:
        with open(tmp, "wb") as f:
            async for chunk in req.content.iter_chunked(CHUNK):
                got += len(chunk)
                if got > size:
                    raise NetError("more was sent than announced")
                h.update(chunk)
                await asyncio.to_thread(f.write, chunk)
        if got != size or h.hexdigest() != want:
            raise NetError("the file arrived damaged")
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return web.json_response({"ok": True})


def staged(jid, files):
    """The paths of the files a job names; all of them must be here."""
    out = []
    if not isinstance(files, list) or len(files) > MAX_FILES:
        raise NetError(f"at most {MAX_FILES} files")
    for n, f in enumerate(files):
        p = os.path.join(_inbox(jid), str(n), safe_name(f["name"]))
        if not os.path.isfile(p) or os.path.getsize(p) != f["size"]:
            raise NetError(f"{safe_name(f['name'])} didn't arrive")
        out.append(p)
    return out


def drop(jid):
    shutil.rmtree(_inbox(jid), ignore_errors=True)


def _chat(cid):
    import web_backend as wb
    conv, me = wb.STORE.get(str(cid)), machines.load()["parent"]
    if conv is None or not me or (conv.get("job") or {}).get("parent") != me["id"]:
        raise NetError("that chat is not on this machine")
    return conv


def _reach(conv):
    """-> (folders, single files) of a job's chat, links resolved. From this machine's own records."""
    import web_backend as wb
    eng = (wb.HOST.engines.get(conv["id"]) or [None])[0]
    ws = getattr(getattr(eng, "ctx", None), "workspace", None) or (conv.get("agent_state") or {}).get("workspace")
    dirs, files = [ws] if ws else [], []
    dirs.append(os.path.join(wb.ATTACH, conv["id"]))
    with wb.STORE.lock:
        for m in conv["messages"]:
            t = m.get("tool") or {}
            d = t.get("display") or {}
            if m.get("kind") == "changes":
                files += [p for p, how in (m.get("files") or {}).items() if how in ("created", "edited")]
            elif t.get("ok") and not d.get("pending") and not d.get("drafting"):
                if d.get("type") == "diff":
                    files.append(d.get("path"))
                elif d.get("type") == "python":
                    files += [*(d.get("images") or []), *(d.get("files") or [])]
    return ([os.path.realpath(d) for d in dirs if os.path.isdir(d)],
            [os.path.realpath(f) for f in files if isinstance(f, str) and os.path.isabs(f) and os.path.isfile(f)])


def _inside(p, d):
    try:
        return os.path.commonpath([os.path.normcase(p), os.path.normcase(d)]) == os.path.normcase(d)
    except ValueError:                                     # another drive
        return False


def locate(conv, path):
    dirs, files = _reach(conv)
    path = str(path)
    p = os.path.realpath(path if os.path.isabs(path) else os.path.join(dirs[0] if dirs else os.sep, path))
    if os.path.isfile(p) and (any(_inside(p, d) for d in dirs) or os.path.normcase(p) in {os.path.normcase(f) for f in files}):
        return p
    raise NetError("this job has no such file")            # the same words for "not there" and "not yours"


def made(conv, limit=200):
    """[{path, size}] of what the job's chat has, newest first; caches and the like left out."""
    dirs, files = _reach(conv)
    out = {}
    for d in dirs:
        for dp, dns, fns in os.walk(d):
            dns[:] = [x for x in dns if x not in ("node_modules", "__pycache__", ".git", "venv", ".venv") and not os.path.islink(os.path.join(dp, x))]
            for fn in fns:
                p = os.path.realpath(os.path.join(dp, fn))
                if _inside(p, d):
                    out[p] = None
                if len(out) > 5000:
                    break
    rows = []
    for p in {**out, **dict.fromkeys(files)}:
        try:
            st = os.stat(p)
            rows.append((st.st_mtime, {"path": p, "size": st.st_size}))
        except OSError:
            pass
    return [r for _t, r in sorted(rows, key=lambda r: -r[0])][:limit]


async def give(req):
    p = await asyncio.to_thread(lambda: locate(_chat(req.match_info["chat"]), req.query["path"]))
    if os.path.getsize(p) > MAX_FILE:
        raise NetError(f"that file is larger than {MAX_FILE >> 20} MB")
    return web.FileResponse(p, chunk_size=CHUNK, headers={"Content-Type": "application/octet-stream"})


async def listing(req):
    return web.json_response({"files": await asyncio.to_thread(lambda: made(_chat(req.match_info["chat"])))})


def add_routes(router):
    router.add_put("/node/files/{job}/{n}", take)
    router.add_get("/node/chats/{chat}/files", listing)
    router.add_get("/node/chats/{chat}/file", give)


# ============================================================================ on the parent
OPENS = {".txt", ".md", ".log", ".csv", ".json", ".pdf", ".docx", ".xlsx", ".pptx", *IMAGES}


def copied(p):
    """A copy fetched from another machine."""
    return _inside(os.path.realpath(p), os.path.realpath(paths.data("from_machines")))


def only_show(p):
    """Opening such a copy by its default app could run it: scripts and programs are only shown in their folder."""
    return copied(p) and os.path.splitext(p)[1].lower() not in OPENS


def attach(conv, atts):
    """Keep copies of the files a message comes with, as for a local chat. -> what the message shows (name, path, kind, size)"""
    import doc_extract
    import web_backend as wb
    if len(atts) > MAX_FILES:
        raise NetError(f"at most {MAX_FILES} files at a time")
    out, d = [], os.path.join(wb.ATTACH, conv["id"])
    for a in atts:
        src = str(a.get("path") or "")
        if not os.path.isfile(src):
            raise NetError(f"no file {src}")
        if os.path.getsize(src) > MAX_FILE:
            raise NetError(f"{os.path.basename(src)} is larger than {MAX_FILE >> 20} MB")
        os.makedirs(d, exist_ok=True)
        dest, k = os.path.join(d, os.path.basename(src)), 1
        while os.path.exists(dest):
            root, ext = os.path.splitext(os.path.basename(src))
            dest, k = os.path.join(d, f"{root}_{k}{ext}"), k + 1
        shutil.copy2(src, dest)
        out.append({"name": os.path.basename(dest), "path": dest, "kind": doc_extract.kind_of(dest), "size": os.path.getsize(dest)})
    return out


async def put(child, jid, files, status):
    """Send a job's files. -> what the job says about them"""
    out = []
    for n, f in enumerate(files):
        if not os.path.isfile(f["path"]):
            raise NetError(f"{f['name']} is no longer here")
        size, digest = os.path.getsize(f["path"]), await asyncio.to_thread(sha, f["path"])
        status(f"Sending {f['name']}…")

        async def go(s, host, port, f=f, n=n, size=size, digest=digest):
            url = f"https://{host}:{port}/node/files/{jid}/{n}?name={quote(f['name'], safe='')}&size={size}&sha256={digest}"
            try:
                with open(f["path"], "rb") as body:
                    async with s.put(url, data=body, headers={"Content-Length": str(size)}, allow_redirects=False,
                                     timeout=aiohttp.ClientTimeout(total=None, sock_connect=4, sock_read=60)) as r:
                        if r.status != 200:
                            raise NetError(await _why(r))
            except machines.CONNECTION_ERRORS as e:
                raise machines.unreachable(e, host, port)
        await machines.NET.each(child, go)
        out.append({"name": f["name"], "size": size, "sha256": digest})
    return out


async def _why(r):
    try:
        return clean_text(json.loads(await r.content.read(4096))["error"])
    except (ValueError, KeyError, TypeError):
        return f"HTTP {r.status}"


def _far(conv):
    import machine_jobs
    m = (conv or {}).get("machine")
    if not m:
        raise NetError("that chat isn't on another machine")
    if not m.get("chat"):
        raise NetError(f"nothing has run on {m['name']} yet")
    return machine_jobs._child(m), m


async def list_far(conv):
    child, m = _far(conv)
    rows = (await machines.NET.call(child, "GET", f"/node/chats/{m['chat']}/files", timeout=30)).get("files")
    return [{"path": str(r["path"])[:1000], "size": int(r["size"])} for r in rows or [] if isinstance(r, dict)][:200]


async def fetch(conv, path, dest=None):
    """Copy a file from the machine a chat works on. -> the path here (dest, or this chat's folder for such copies)"""
    child, m = _far(conv)
    if dest is None:
        # the folder is part of the name: two files called main.py must not replace each other
        tag = hashlib.sha256(str(path).encode()).hexdigest()[:8]
        dest = os.path.join(paths.data("from_machines"), conv["id"], tag, safe_name(re.split(r"[\\/]", str(path))[-1]))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = f"{dest}.{time.time_ns()}.part"

    async def go(s, host, port):
        try:
            async with s.get(f"https://{host}:{port}/node/chats/{m['chat']}/file?path={quote(str(path), safe='')}", allow_redirects=False,
                             timeout=aiohttp.ClientTimeout(total=None, sock_connect=4, sock_read=30)) as r:
                if r.status != 200:
                    raise NetError(await _why(r))
                size, got = r.content_length, 0
                if size is None or size > MAX_FILE:
                    raise NetError("that file is too large")
                with open(tmp, "wb") as f:
                    async for chunk in r.content.iter_chunked(CHUNK):
                        got += len(chunk)
                        if got > MAX_FILE:
                            raise NetError("that file is too large")
                        await asyncio.to_thread(f.write, chunk)
                if got != size:
                    raise NetError("the file arrived incomplete; try again")
        except machines.CONNECTION_ERRORS as e:
            raise machines.unreachable(e, host, port)
    try:
        await machines.NET.each(child, go)
        await asyncio.to_thread(os.replace, tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return dest


# ============================================================================ choosing a machine
def _params(m):
    hit = re.match(r"(\d+(?:\.\d+)?)B", m.get("parameters") or "", re.I)
    return float(hit[1]) if hit else 0.0


def choose(children, model="", prefer="", images=False):
    """(child id, child name, model or '' for its current one, why). Plain rules, no model decides:
    reachable; has the model asked for; can see, when there are images. Then the free ones, the shortest queue, and
    prefer 'fast': highest measured tok/s of all its models · 'large': most parameters · otherwise only the models now in use
    (nothing to load), the fastest of them."""
    rows = []
    up = [c for c in children if c.get("online") and not (c.get("status") or {}).get("paused")]
    for c in up:
        s = c["status"]
        for m in s.get("models") or []:
            if model and model.lower() not in m["name"].lower():
                continue
            if images and not m["vision"]:
                continue
            if not (model or prefer or m["current"]) and not (images and not any(x["current"] and x["vision"] for x in s["models"])):
                continue
            tps = (m.get("speed") or {}).get("output_tok_s") or 0
            best = (_params(m), tps) if prefer == "large" else (tps, _params(m))
            rows.append(((not s.get("busy"), -(s.get("queued") or 0), *best, m["current"]), c, m, tps))
    if not rows:
        need = (f" has a model like '{clean_text(model)[:60]}'" if model else "") + (" with a model that can see images" if images else "")
        raise NetError("no paired machine can be reached" if not up else f"no paired machine{need or ' has a model'}")
    _k, c, m, tps = max(rows, key=lambda r: r[0])
    why = ", ".join(x for x in ("busy" if c["status"].get("busy") else "free", f"{tps:g} tok/s" if tps else "speed not measured") if x)
    return c["id"], c["name"], "" if m["current"] else m["name"], f"{c['name']} with {os.path.basename(m['name'])} ({why})"


async def pick(model="", prefer="", images=False):
    if prefer not in ("", "fast", "large"):
        raise NetError("prefer is 'fast' or 'large'")
    if machines.load()["role"] != "parent":
        raise NetError("this machine isn't a parent")
    return choose((await machines.NET.view())["children"], model, prefer, images)
