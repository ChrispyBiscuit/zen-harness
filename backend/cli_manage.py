"""`zazen` commands that manage what the app keeps: chats, tasks, schedules, memory, playbooks, models, settings."""
import difflib
import json
import os
import re
import shutil
import sys
import time

import cli_core as core
from cli_core import FAILED, USAGE, Fail, bold, call, confirm, dim, ensure_up, gib, green, short, show, when, yellow


def _state():
    ensure_up()
    return call("GET", "/api/state")


def _pick(rows, ident, what, listing, name="title"):
    """The one row an id (or its first characters, or its exact name) means."""
    hits = [r for r in rows if str(r["id"]) == ident] or [r for r in rows if str(r["id"]).startswith(ident)] \
        or [r for r in rows if str(r.get(name) or "").lower() == ident.lower()]
    if len(hits) != 1:
        raise Fail(f"{'more than one' if hits else 'no'} {what} matches '{ident}' ({listing} lists them)")
    return hits[0]


# ---------------------------------------------------------------------------------------------------- chats
def _chat(ident):
    return _pick(_state()["threads"], ident, "chat", "zazen chats")


def chats_list(a):
    rows = _state()["threads"]
    if a.search:
        rows = [t for t in rows if a.search.lower() in f"{t.get('title')} {t.get('snippet')}".lower()]
    show(rows[:a.limit], a.json, lambda t: f"{t['id']}  {dim(when(t.get('updated')))}  {short(t.get('title'), 70)}"
         + (yellow("  needs approval") if t.get("waiting") else green("  running") if t.get("running") else ""))


def chats_show(a):
    c = call("GET", f"/api/conv/{_chat(a.chat)['id']}")
    if a.json:
        print(json.dumps(c, ensure_ascii=False, indent=2))
        return
    print(bold(c.get("title") or "") + dim(f"  {c['id']}"))
    for m in c["messages"]:
        kind, text = m.get("kind"), m.get("content") or ""
        if m.get("role") == "user":
            print(f"\n{bold('> ' + text)}")
        elif kind == "tool":
            t = m.get("tool") or {}
            print(dim(f"  {'✓' if t.get('ok') else '✗'} {t.get('name')}  {short(t.get('desc'), 110)}"))
        elif kind in (None, "") and text:
            print("\n" + text)


def chats_rename(a):
    call("POST", f"/api/conv/{_chat(a.chat)['id']}/rename", {"title": a.title})
    print(f"Renamed to: {a.title[:80]}")


def chats_delete(a):
    if a.all == bool(a.chat):
        raise Fail("name the chats to delete, or use --all", USAGE)
    if a.all:
        n = len(_state()["threads"])
        confirm(f"Delete all {n} chats?", a.yes)
        print(f"Deleted {n} chats. A backup is in {call('POST', '/api/chats/delete_all', {}, timeout=300)['backup']}")
        return
    rows = [_chat(c) for c in a.chat]
    confirm("Delete " + ", ".join(f"'{short(r.get('title'), 50)}'" for r in rows) + "? This can't be undone.", a.yes)
    for r in rows:
        call("DELETE", f"/api/conv/{r['id']}")
    print(f"Deleted {len(rows)}.")


def chats_export(a):
    ids = [_chat(c)["id"] for c in a.chat]
    ensure_up()
    r = call("POST", "/api/chats/export", {"ids": ids}, timeout=600)
    path = r["path"]
    if a.output:
        path = os.path.abspath(os.path.expanduser(a.output))
        path = os.path.join(path, os.path.basename(r["path"])) if os.path.isdir(path) else path
        if os.path.exists(path):
            raise Fail(f"{path} already exists; the export is in {r['path']}")
        shutil.move(r["path"], path)
    print(path)


def chats_undo(a):
    c = call("GET", f"/api/conv/{_chat(a.chat)['id']}")
    i = next((i for i in range(len(c["messages"]) - 1, -1, -1)
              if c["messages"][i].get("kind") == "changes" and not c["messages"][i].get("undone")), None)
    if i is None:
        raise Fail("this chat has no file changes left to undo")
    for f, what in (c["messages"][i].get("files") or {}).items():
        print(f"  {what:<9} {f}")
    confirm("Undo these changes?", a.yes)
    r = call("POST", "/api/revert", {"conv_id": c["id"], "index": i})
    print(r.get("message") or r.get("result") or "Undone.")


# ---------------------------------------------------------------------------------------------------- running tasks
def _tasks():
    ensure_up()
    return call("GET", "/api/tasks")["tasks"]


def tasks_list(a):
    rows = [t for t in _tasks() if a.all or t["status"] in ("running", "needs approval")]
    kinds = {"run": "chat", "thread": "sub-task", "bg": "process"}
    show(rows, a.json, lambda t: f"{t['id']}  {kinds.get(t['type'], t['type']):<8}  "
         + (yellow if t["status"] == "needs approval" else green if t["status"] == "running" else dim)(t["status"])
         + f"  {short(t.get('title'), 70)}", "nothing is running")


def tasks_stop(a):
    t = _pick(_tasks(), a.id, "task", "zazen tasks")
    call("POST", *(("/api/bg/stop", {"id": t["id"]}) if t["type"] == "bg" else ("/api/stop", {"conv_id": t["conv_id"]})))
    print(f"Stopping: {short(t.get('title'), 80)}")


def tasks_output(a):
    t = _pick(_tasks(), a.id, "task", "zazen tasks --all")
    if t["type"] != "bg":
        raise Fail(f"that is a chat; read it with: zazen chats show {t['conv_id']}")
    from urllib.parse import quote
    for ln in call("GET", f"/api/bg/output?id={quote(str(t['id']))}&n={a.lines}")["lines"]:
        print(ln.rstrip("\n") if isinstance(ln, str) else ln)


def _waiting(ident):
    rows = [t for t in _tasks() if t["type"] != "bg"]
    t = _pick(rows, ident, "task", "zazen tasks")
    out = [m["tool"] for m in call("GET", f"/api/conv/{t['conv_id']}")["messages"]
           if (m.get("tool") or {}).get("awaiting") and (m["tool"].get("approval") or {}).get("call_id")]
    if not out:
        raise Fail("it isn't waiting for an approval")
    return out


def tasks_approve(a):
    for t in _waiting(a.id):
        print(f"{bold(str(t.get('name')))}  {short(t.get('desc'), 1000)}")
        for w in t["approval"].get("warnings") or []:
            print(core.red(f"  ! {w}"))
        confirm("Allow this?", a.yes)
        call("POST", "/api/approve", {"call_id": t["approval"]["call_id"], "decision": "once"})
        print("Allowed once.")


def tasks_deny(a):
    for t in _waiting(a.id):
        call("POST", "/api/approve", {"call_id": t["approval"]["call_id"], "decision": "deny"})
        print(f"Denied: {short(t.get('desc'), 200)}")


# ---------------------------------------------------------------------------------------------------- schedules
def _schedule(ident):
    ensure_up()
    return _pick(call("GET", "/api/schedules")["items"], ident, "schedule", "zazen schedule", "name")


def _next(t):
    n = t.get("next_run") or t.get("next")
    return when(n) if isinstance(n, (int, float)) else str(n or "-")


def schedule_list(a):
    ensure_up()
    show(call("GET", "/api/schedules")["items"], a.json, lambda t: f"{t['id']}  {t['when']:<24} next {_next(t):<17} "
         f"{short(t['name'], 50)}" + ("" if t.get("enabled", True) else yellow("  paused")), "no scheduled tasks")


def schedule_add(a):
    ensure_up()
    t = call("POST", "/api/schedules", {"name": a.name or short(a.task, 40), "prompt": a.task, "when": a.when})["item"]
    print(f"{t['id']}  {t['when']}  next {_next(t)}")


def schedule_run(a):
    print("Started. Follow it with: zazen chats show " +
          call("PUT", f"/api/schedules/{_schedule(a.id)['id']}", {"run_now": True})["conv_id"])


def schedule_pause(a):
    call("PUT", f"/api/schedules/{_schedule(a.id)['id']}", {"enabled": False})
    print("Paused.")


def schedule_resume(a):
    call("PUT", f"/api/schedules/{_schedule(a.id)['id']}", {"enabled": True})
    print("Resumed.")


def schedule_delete(a):
    t = _schedule(a.id)
    confirm(f"Delete the schedule '{t['name']}'?", a.yes)
    call("DELETE", f"/api/schedules/{t['id']}")
    print("Deleted.")


# ---------------------------------------------------------------------------------------------------- memory, playbooks
def memory_list(a):
    from urllib.parse import quote
    ensure_up()
    rows = call("GET", "/api/memory" + (f"?q={quote(a.search)}" if a.search else ""))["items"]
    show(rows, a.json, lambda m: f"{m['id']:>5}  {short(m.get('text'), 150)}", "nothing remembered")


def memory_add(a):
    ensure_up()
    print(f"Remembered ({call('POST', '/api/memory', {'text': a.text})['id']}).")


def memory_delete(a):
    ensure_up()
    confirm(f"Forget memory {a.id}?", a.yes)
    call("DELETE", f"/api/memory/{a.id}")
    print("Forgotten.")


def playbooks_list(a):
    ensure_up()
    rows = call("GET", "/api/playbooks")["items"]
    show(rows if a.json else [p for p in rows], a.json,
         lambda p: f"{p['name']:<32} {short(p['title'], 70)}" + ("" if p["enabled"] else yellow("  off")))


def _playbook(name, on):
    ensure_up()
    call("PUT", f"/api/playbooks/{name}", {"enabled": on})
    print(f"{name}: {'on' if on else 'off'}")


def playbooks_enable(a):
    _playbook(a.name, True)


def playbooks_disable(a):
    _playbook(a.name, False)


# ---------------------------------------------------------------------------------------------------- models
def models_list(a):
    st = _state()
    cur = (st["settings"].get("agent") or {}).get("model")
    rows = [m for m in st["models"] if not re.search(r"-(?!0*1-of-)\d+-of-\d+\.gguf$", m)]     # a split file's other parts
    show([{"name": m, "current": m == cur} for m in rows], a.json,
         lambda m: ("* " if m["current"] else "  ") + m["name"], "no models yet: zazen setup")


def models_use(a):
    st = _state()
    if a.name not in st["models"]:
        raise Fail(f"no model named {a.name}. Available: {', '.join(st['models']) or 'none (zazen setup)'}")
    settings({"agent": {"model": a.name, "backend": "llama"}})
    print(f"Model: {a.name}")


def models_catalog(a):
    ensure_up()
    show(call("GET", "/api/models/catalog")["models"], a.json, lambda m: f"{m['id']:<26} {gib(m['size'] // 1048576):>8}  "
         + (green("installed") if m["installed"] else "recommended" if m.get("recommended") else
            "fits" if m["fits"] else dim("too big for this computer")) + f"\n    {dim(short(m['summary'], 140))}")


def _follow():
    """Show running downloads to their end."""
    last = {}
    while True:
        rows = call("GET", "/api/models/downloads")["downloads"]
        live = [d for d in rows if d.get("status") in ("running", "queued", "starting", "downloading")]
        for d in live:
            done, total = d.get("done") or 0, d.get("total") or d.get("size") or 0
            pct = int(100 * done / total) if total else 0
            if core.TTY:
                print(f"\r\033[K{d['id']}: {pct}%", end="", flush=True)
            elif pct // 10 != last.get(d["id"]):
                print(f"{d['id']}: {pct}%", flush=True)
                last[d["id"]] = pct // 10
        if not live:
            print("\r\033[K" if core.TTY else "", end="")
            bad = [d for d in rows if d.get("error")]
            if bad:
                raise Fail("; ".join(f"{d['id']}: {d['error']}" for d in bad))
            print(green("Downloaded."))
            return
        time.sleep(1)


def models_install(a):
    ensure_up()
    link = a.model.startswith("https://")
    if not link:
        m = _pick(call("GET", "/api/models/catalog")["models"], a.model, "model", "zazen models catalog", "name")
        size = (m["size"] + sum(x.get("size") or 0 for x in m.get("extras") or [])) // 1048576
        if m["installed"]:
            print(f"{m['name']} is already here.")
        elif not m["fits"]:
            print(yellow("This model is bigger than this computer comfortably runs."))
        confirm(f"Download {m['name']} ({gib(size)}, {m['license']})?", a.yes or m["installed"])
    else:
        confirm(f"Download {a.model}?", a.yes)
    r = call("POST", "/api/models/download", {"url": a.model}) if link else \
        call("POST", "/api/models/catalog/install", {"id": m["id"], "make_default": not a.keep_current}, timeout=120)
    if r.get("ok") is False:
        raise Fail(r.get("error") or "the download didn't start")
    if a.no_wait:
        print("Downloading in the background: zazen models downloads")
    else:
        _follow()
    if link:
        print(f"Add it as a model in the app (zazen web), Settings → Models: {os.path.basename(a.model.split('?')[0])}")


def models_downloads(a):
    ensure_up()
    if a.cancel:
        if not call("POST", "/api/models/download/cancel", {"id": a.cancel})["ok"]:
            raise Fail(f"no download '{a.cancel}'")
        print("Cancelled.")
        return
    show(call("GET", "/api/models/downloads")["downloads"], a.json, lambda d: f"{d['id']}  {d.get('status')}  "
         f"{gib((d.get('done') or 0) // 1048576)} of {gib((d.get('total') or d.get('size') or 0) // 1048576)}"
         + (core.red("  " + d["error"]) if d.get("error") else ""), "no downloads")


def models_remove(a):
    ensure_up()
    confirm(f"Remove the profile '{a.name}'? Its model file stays on disk.", a.yes)
    call("POST", "/api/models/delete", {"name": a.name})
    print("Removed.")


# ---------------------------------------------------------------------------------------------------- settings
def settings(body):
    r = call("PUT", "/api/settings", body)
    if r.get("warning"):
        raise Fail(r["warning"])
    return r["settings"]


SECRET = ("token", "key", "password", "secret")
OWN_COMMAND = {"headless.token": "zazen token --new", "headless.lan": "zazen lan on|off",
               "headless.autostart": "zazen service on|off", "agent.model": "zazen models use NAME",
               "agent.roots": "zazen folders add|remove DIR"}


def _flat(d, prefix=""):
    """{'agent.top_p': 0.95, …}. Model profiles, lists and empty groups stay whole."""
    out = {}
    for k, v in d.items():
        if isinstance(v, dict) and v and prefix + k != "agent.model_overrides":
            out.update(_flat(v, prefix + k + "."))
        else:
            out[prefix + k] = "(hidden)" if v and k.lower() in SECRET else v
    return out


def _known():
    return {k: v for k, v in _flat(_state()["settings"]).items() if not k.rsplit(".", 1)[-1].startswith("_")}


def _key(name, known):
    if name not in known:
        near = difflib.get_close_matches(name, known, 3, 0.5) or [k for k in known if name in k][:3]
        raise Fail(f"no setting '{name}'" + (f". Did you mean: {', '.join(near)}" if near else " (zazen config lists them)"))
    return known[name]


def config_list(a):
    rows = {k: v for k, v in sorted(_known().items()) if not a.search or a.search.lower() in k.lower()}
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for k, v in rows.items():
            print(f"{k} = {short(json.dumps(v, ensure_ascii=False), 120)}")


def config_get(a):
    v = _key(a.key, _known())
    print(v if isinstance(v, str) and not a.json else json.dumps(v, ensure_ascii=False))


def _value(text, old):
    """The text as the type the setting has now."""
    if isinstance(old, str):
        return text
    if isinstance(old, bool):
        v = {"true": True, "on": True, "yes": True, "false": False, "off": False, "no": False}.get(text.lower())
        if v is None:
            raise Fail(f"'{text}' is not true or false", USAGE)
        return v
    try:
        v = json.loads(text)
    except ValueError:
        v = text
    if isinstance(old, (int, float)) and (isinstance(v, bool) or not isinstance(v, (int, float))):
        raise Fail(f"'{text}' is not a number", USAGE)
    if isinstance(old, (list, dict)) and type(v) is not type(old):
        raise Fail(f"this setting is a {'list' if isinstance(old, list) else 'group'}: give it as JSON", USAGE)
    return v


def config_set(a):
    if a.key in OWN_COMMAND:
        raise Fail(f"use: {OWN_COMMAND[a.key]}", USAGE)
    v = _value(a.value, _key(a.key, _known()))
    top, *rest = a.key.split(".")
    cur = _state()["settings"].get(top)
    if rest:                                               # the app merges one level: send the whole group below it
        node = cur = json.loads(json.dumps(cur))
        for k in rest[:-1]:
            node = node[k]
        node[rest[-1]] = v
        body = {top: {rest[0]: cur[rest[0]]}}
    else:
        body = {top: v}
    settings(body)
    print(f"{a.key} = {json.dumps(v, ensure_ascii=False)}")


def folders_list(a):
    show(list((_state()["settings"].get("agent") or {}).get("roots") or []), a.json, str)


def _folders(d, add):
    roots = list((_state()["settings"].get("agent") or {}).get("roots") or [])
    d = os.path.abspath(os.path.expanduser(d))
    if add and not os.path.isdir(d):
        raise Fail(f"{d} is not a folder")
    if not add and d not in roots:
        raise Fail(f"{d} is not in the list")
    roots = [r for r in roots if r != d] + ([d] if add else [])
    settings({"agent": {"roots": roots}})
    print("\n".join(roots) or "(none)")


def folders_add(a):
    _folders(a.dir, True)


def folders_remove(a):
    _folders(a.dir, False)


# ---------------------------------------------------------------------------------------------------- machines
def _machines():
    ensure_up()
    return call("GET", "/api/machines", timeout=30)


def machines_list(a):
    v = _machines()
    if a.json:
        print(json.dumps(v, ensure_ascii=False, indent=2))
        return
    if v["role"] == "off":
        print("Off: this machine neither looks for others nor answers them.\n"
              "  On the machine that should give work:  zazen machines role parent\n"
              "  On each machine that should take it:   zazen machines code")
        return
    print(f"This machine: {bold(v['name'])}, {v['role']}  {dim(v['id'][:12])}")
    if v["error"]:
        print(yellow(v["error"]))
    if v["role"] == "child":
        print(f"Parent: {v['parent']['name']}  {dim(v['parent']['id'][:12])}" if v["parent"] else
              "Parent: none yet (zazen machines code)")
    for c in v["children"]:
        s = c.get("status") or {}
        g = s.get("gpu") or {}
        info = ", ".join(x for x in (s.get("os"), f"{g['name']} {gib(g['vram_mib'])}" if g else "", s.get("model")) if x)
        print(f"{bold(c['name'])}  {c['address']}  " + (yellow("busy") if s.get("busy") else green("ready")) + f"  {info}"
              if c["online"] else f"{bold(c['name'])}  {c['address']}  " + core.red("offline") + f"  {c['problem']}")
    if v["found"]:
        print("\nFound, not paired:")
        for m in v["found"]:
            print(f"  {m['name']}  {m['address']}  {m['role']}  {dim(m['id'][:12])}")
        if v["role"] == "parent" and any(m["role"] == "child" for m in v["found"]):
            print(dim("Pair one: zazen machines pair NAME"))


def machines_models(a):
    import model_report
    v = _machines()
    rows = [{"name": v["name"], "online": True, "models": v["models"]}] + \
        [{"name": c["name"], "online": c["online"], "models": (c.get("status") or {}).get("models") or []} for c in v["children"]]
    if a.machine:
        rows = [r for r in rows if r["name"].lower() == a.machine.lower()]
        if not rows:
            raise Fail(f"no paired machine called '{a.machine}'")
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    for r in rows:
        print(bold(r["name"]) + ("" if r["online"] else core.red("  offline")))
        for m in r["models"]:
            print("  " + model_report.line({**m, "about": ""}))


def machines_send(a):
    import zazen_cli as z
    text = " ".join(a.task).strip()
    if not text or text == "-":
        if sys.stdin.isatty():
            raise Fail('nothing to do: zazen machines send MACHINE "the task"', USAGE)
        text = sys.stdin.read().strip()
    if not text:
        raise Fail('nothing to do: zazen machines send MACHINE "the task"', USAGE)
    ensure_up()
    job = {"machine": a.machine, "model": a.model or "", "read_only": a.read_only, "minutes": a.minutes, "prefer": a.prefer or "",
           "attachments": [{"name": os.path.basename(f), "path": os.path.abspath(f)} for f in a.file or []]}
    for f in a.file or []:
        if not os.path.isfile(f):
            raise Fail(f"no file {f}", USAGE)
    if a.prefer and a.machine != "auto":
        raise Fail("--prefer goes with the machine 'auto'", USAGE)
    if a.detach:
        cid, name = (lambda r: (r["conv_id"], r["machine"]))(call("POST", "/api/machines/send", {"text": text, **job}))
        if a.json:
            print(json.dumps({"chat": cid, "machine": name}))
        else:
            print(f"Sent to {bold(name)}. Its chat here is {cid}\n  read it: zazen chats show {cid}\n  stop it: zazen tasks stop {cid}")
        return None
    cid, answer, code = z.send(text, None, yes=a.yes, as_json=a.json or a.quiet, thinking=z._thinking(a), job=job)
    if a.json:
        print(json.dumps({"chat": cid, "answer": answer, "ok": code == core.OK}, ensure_ascii=False))
    elif a.quiet:
        print(answer)
    else:
        print(dim(f"\n(chat {cid}; continue it there: zazen chat {cid})"), file=sys.stderr)
    return code


def machines_files(a):
    rows = call("POST", "/api/machines/files", {"conv_id": a.chat})["files"]
    if a.json:
        print(json.dumps(rows, ensure_ascii=False))
        return
    for r in rows:
        print(f"{r['size']:>12,}  {r['path']}")
    if not rows:
        print("That job has no files.")


def machines_fetch(a):
    name = re.split(r"[\\/]", a.path)[-1]
    dest = os.path.abspath(a.to or ".")
    if os.path.isdir(dest):
        import machine_files
        dest = os.path.join(dest, machine_files.safe_name(name))
    if os.path.exists(dest):
        confirm(f"{dest} exists. Replace it?", a.yes)
    if not os.path.isdir(os.path.dirname(dest)):
        raise Fail(f"no folder {os.path.dirname(dest)}")
    got = call("POST", "/api/machines/fetch", {"conv_id": a.chat, "path": a.path}, timeout=600)["path"]
    shutil.copyfile(got, dest)
    print(dest)


MAY = {"ask": "the parent's user answers when an action needs approval", "read-only": "it may look around (also with commands that only read), but not change anything",
       "trust": "it may do everything without asking"}


def machines_may(a):
    if a.what:
        if a.what == "trust":
            confirm("The parent will run commands and change files here without anyone being asked. Go ahead?", a.yes)
        call("POST", "/api/machines/may", {"may": a.what})
    now = _machines()["may"]
    print(f"{bold(now)}: {MAY[now]}")


def machines_role(a):
    if a.role is None and a.name is None and a.port is None:
        print(_machines()["role"])
        return
    v = _machines()
    call("POST", "/api/machines/role", {"role": a.role or v["role"], "name": a.name, "port": a.port})
    v = _machines()
    print("Off." if v["role"] == "off" else f"{v['name']} is a {v['role']}." +
          (" Pair it: zazen machines code" if v["role"] == "child" and not v["parent"] else ""))


def machines_code(a):
    v = _machines()
    if v["role"] == "off":
        call("POST", "/api/machines/role", {"role": "child"})
        print(dim(f"This machine is now a child: it answers a paired parent on TCP port {v['port']}."), file=sys.stderr)
    c = call("POST", "/api/machines/code", {})
    if a.json:
        print(json.dumps({k: c[k] for k in ("code", "expires", "name", "port")}))
        return
    print(f"Code: {bold(c['code'])}   (10 minutes, one use)\nOn the parent: zazen machines pair {c['name']}\n"
          + dim("Whoever pairs with it can have this machine do work. Type it only on your own parent."))


def machines_pair(a):
    v = _machines()
    if v["role"] == "off":
        call("POST", "/api/machines/role", {"role": "parent"})
        print(dim("This machine is now a parent."), file=sys.stderr)
        if "." not in a.machine:                           # it only just started looking
            end = time.time() + 6
            while time.time() < end and not any(m["name"].lower() == a.machine.lower() for m in _machines()["found"]):
                time.sleep(0.5)
    code = a.code
    if not code:
        if not sys.stdin.isatty():
            raise Fail("which code? zazen machines pair MACHINE CODE", USAGE)
        code = input("Code shown on that machine: ").strip()
    m = call("POST", "/api/machines/pair", {"machine": a.machine, "code": code})["machine"]
    print(green(f"Paired with {m['name']}") + f" ({m['address']}).")


def machines_remove(a):
    ensure_up()
    confirm(f"Remove '{a.machine}'? It must be paired again before it can take work.", a.yes)
    r = call("POST", "/api/machines/remove", {"machine": a.machine})
    print(f"Removed {r['name']}." + ("" if r["told"] else yellow(" It couldn't be told; there, run: zazen machines leave")))


def machines_leave(a):
    ensure_up()
    confirm("Leave the parent? It can no longer give this machine work.", a.yes)
    print(f"Left {call('POST', '/api/machines/leave', {})['name']}.")


# ---------------------------------------------------------------------------------------------------- docs
def docs(a):
    import help_api
    pages = help_api.doc_pages()
    if not a.page:
        for p in pages:
            print(f"{p['slug']:<20} {p.get('title') or ''}")
        return 0
    if a.page not in [p["slug"] for p in pages]:
        raise Fail(f"no page '{a.page}' (zazen docs lists them)", FAILED)
    with open(os.path.join(help_api.docs_dir(), a.page + ".md"), encoding="utf-8") as f:
        text = f.read()
    if core.TTY and shutil.which("less"):
        import subprocess
        return subprocess.run(["less", "-R"], input=text, text=True, encoding="utf-8").returncode
    sys.stdout.write(text)
    return 0
