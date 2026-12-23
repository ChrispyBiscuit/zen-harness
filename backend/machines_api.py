"""Settings → Machines and `zazen machines`: this computer's own controls over machines.py. Loopback only, like all /api."""
import asyncio
import json

from aiohttp import web

import machine_files
from machines import NET, NetError

routes = web.RouteTableDef()


def act(path):
    """A POST route whose handler gets the JSON body; a NetError becomes a readable 400."""
    def deco(fn):
        async def handler(req):
            try:
                b = await req.json() if req.can_read_body else {}
                if not isinstance(b, dict):
                    raise NetError("the body must be a JSON object")
                return web.json_response({"ok": True, **(await fn(b) or {})})
            except json.JSONDecodeError:
                return web.json_response({"ok": False, "error": "the body must be JSON"}, status=400)
            except NetError as e:
                return web.json_response({"ok": False, "error": str(e)}, status=400)
        routes.post(path)(handler)
        return fn
    return deco


@routes.get("/api/machines")
async def api_view(req):
    return web.json_response(await NET.view())


@act("/api/machines/role")
async def role(b):
    await NET.set_role(b.get("role"), b.get("name"), b.get("port"))


@act("/api/machines/code")
async def code(b):
    return NET.show_code()


@act("/api/machines/pair")
async def pair(b):
    return {"machine": await NET.pair(b.get("machine"), b.get("code") or "")}


@act("/api/machines/send")
async def send(b):
    import machine_jobs
    minutes = b.get("minutes")
    if minutes is not None and (not isinstance(minutes, int) or not 1 <= minutes <= 1440):
        raise NetError("the time limit is 1 to 1440 minutes")
    atts = [a for a in b.get("attachments") or [] if isinstance(a, dict)]
    who, model, why = b.get("machine"), b.get("model") or "", ""
    if who == "auto":
        import doc_extract
        seen = any(doc_extract.kind_of(str(a.get("path"))) == "image" for a in atts)
        who, _name, model, why = await machine_files.pick(model, b.get("prefer") or "", seen)
    conv = await asyncio.to_thread(lambda: machine_jobs.send_now(b.get("text"), who, atts, model=model,
                                                                 read_only=bool(b.get("read_only")), minutes=minutes))
    return {"conv_id": conv["id"], "machine": conv["machine"]["name"], "why": why}


def _conv(b):
    import web_backend as wb
    conv = wb.STORE.get(b.get("conv_id"))
    if conv is None:
        raise NetError("no such chat")
    return conv


@act("/api/machines/files")
async def files(b):
    return {"files": await machine_files.list_far(_conv(b))}


@act("/api/machines/fetch")
async def fetch(b):
    return {"path": await machine_files.fetch(_conv(b), b.get("path") or "")}


@routes.get("/api/machines/image")
async def image(req):
    """A picture in the transcript of a chat on another machine. Nothing but pictures: this is the app's own address."""
    path = req.query.get("path", "")
    kind = machine_files.IMAGES.get("." + path.rsplit(".", 1)[-1].lower())
    try:
        if not kind:
            raise NetError("not a picture")
        p = await machine_files.fetch(_conv(req.query), path)
    except NetError as e:
        return web.json_response({"error": str(e)}, status=404)
    return web.FileResponse(p, headers={"Content-Type": kind, "X-Content-Type-Options": "nosniff"})


@act("/api/machines/may")
async def may(b):
    import machine_jobs
    from machines import update
    if b.get("may") not in machine_jobs.MAY:
        raise NetError(f"one of: {', '.join(machine_jobs.MAY)}")
    update(lambda s: s.update(may=b["may"]))


@act("/api/machines/remove")
async def remove(b):
    name, told = await NET.remove(b.get("machine"))
    return {"name": name, "told": told}


@act("/api/machines/leave")
async def leave(b):
    return {"name": await NET.leave()}


tasks = []


def install(app):
    app.add_routes(routes)

    async def down(_app):
        for t in tasks:
            t.cancel()
        await NET.stop()
    app.on_shutdown.append(down)


async def start(_app):
    """Last of the startup steps: a child must not take work before leftovers of an earlier run are cleaned up."""
    import machine_jobs
    await NET.start()
    machine_jobs.resume_all()
    tasks.append(asyncio.create_task(machine_jobs.late_cancels()))
