"""What each model on this machine is and how fast it really runs, for choosing one (Settings → Machines, `zazen machines
models`, the agent's list_machines tool; a child sends it to its parent).

Speeds are llama.cpp's own figures from real runs here, kept per model in <data>/model_speeds.json. A model that hasn't run
has none: nothing is estimated.
"""
import functools
import json
import os
import re
import statistics
import threading
import time

import paths

KEEP = 20                                                  # runs per model: old settings and versions fade out
_lock = threading.Lock()
_speeds, _saved = None, 0.0


def _file():
    return paths.data("model_speeds.json")


def _load():
    global _speeds
    if _speeds is None:
        try:
            with open(_file(), encoding="utf-8") as f:
                _speeds = json.load(f)
        except (OSError, ValueError):
            _speeds = {}
    return _speeds


def record(model, timings):
    """One generation's llama.cpp timings. Very short ones say little about speed and are skipped."""
    global _saved
    out, n = float(timings.get("predicted_per_second") or 0), int(timings.get("predicted_n") or 0)
    if not model or out <= 0 or n < 32:
        return
    pn, pps = int(timings.get("prompt_n") or 0), float(timings.get("prompt_per_second") or 0)
    with _lock:
        rows = _load().setdefault(str(model), [])
        rows.append([round(out, 1), round(pps, 1) if pn >= 256 else None, int(time.time())])
        del rows[:-KEEP]
        if time.time() - _saved < 5 and len(rows) > 1:
            return                                         # a busy run finishes a step every few seconds
        _saved = time.time()
        tmp = _file() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_speeds, f)
        os.replace(tmp, _file())


def speed(model):
    """{'output_tok_s', 'prompt_tok_s', 'runs', 'measured'} (medians), or None when it never ran here."""
    with _lock:
        rows = list(_load().get(str(model)) or [])
    if not rows:
        return None
    prompt = [r[1] for r in rows if r[1]]
    return {"output_tok_s": round(statistics.median(r[0] for r in rows), 1),
            "prompt_tok_s": round(statistics.median(prompt)) if prompt else None, "runs": len(rows), "measured": rows[-1][2]}


@functools.lru_cache(maxsize=256)
def _facts(path, _size, _mtime):
    """What the file says about itself (reading a header takes a moment, so once per version of the file)."""
    import llama_local
    import models_api
    d = models_api.describe(path)
    try:
        m = llama_local.gguf_meta(path, ("size_label", "context_length", "expert_count"))
    except Exception:
        m = {}
    # the name first: a file's own label can be its expert count times expert size ("256x23B" for a 35B-A3B)
    hit = re.search(r"(?<![\d.])(\d+(?:\.\d+)?B(?:-A\d+(?:\.\d+)?B)?)(?![A-Za-z])", d["name"], re.I)
    label = hit[1].upper() if hit else next((v for k, v in m.items() if k.endswith("size_label")), "")
    size = sum(os.path.getsize(p) for p in _parts(path))
    return {"kind": d["kind"], "helper": d["helper"], "quant": d["quant"], "architecture": d["architecture"],
            "parameters": str(label), "mixture_of_experts": bool(d["experts"]), "size_gb": round(size / 1e9, 1),
            "trained_context": next((v for k, v in m.items() if k.endswith("context_length")), None)}


def _parts(path):
    """All files of a model that is split into numbered parts."""
    m = re.search(r"-\d{5}-of-(\d{5})\.gguf$", path)
    if not m:
        return [path]
    all_ = [f"{path[:m.start()]}-{i:05d}-of-{m[1]}.gguf" for i in range(1, int(m[1]) + 1)]
    return [p for p in all_ if os.path.isfile(p)]


def models(agent_cfg):
    """[{name, about, parameters, quant, size_gb, context, vision, current, speed, …}], the current model first."""
    import models_api
    from agent_config import model_presets, model_profile
    current = agent_cfg.get("model") or ""
    own = agent_cfg.get("model_overrides") or {}
    about = {m["file"]: m.get("summary") or "" for m in models_api.catalog()}
    out, used = [], set()

    def add(name, path, prof):
        st = os.stat(path)
        f = _facts(path, st.st_size, st.st_mtime)
        if f["kind"] != "model" or f["helper"]:
            return
        ctx = prof.get("num_ctx") or agent_cfg.get("num_ctx")
        if f["trained_context"]:
            ctx = min(int(ctx or f["trained_context"]), f["trained_context"])
        vision = prof.get("vision", agent_cfg.get("vision", True)) is not False and (
            os.path.isfile(paths.resolve_model(prof.get("mmproj") or "")) or bool(models_api.helpers_for(path)["mmproj"]))
        out.append({"name": name, "about": about.get(os.path.basename(path), ""), "context": ctx, "vision": vision,
                    "current": name == current, "speed": speed(name),
                    **{k: f[k] for k in ("parameters", "quant", "architecture", "mixture_of_experts", "size_gb")}})
    for name in list(own) + [n for n in model_presets() if n not in own]:
        prof = model_profile(agent_cfg, name)
        p = paths.resolve_model(prof.get("model_file") or "")
        if p and os.path.isfile(p):
            used.add(os.path.normcase(os.path.abspath(p)))
            add(name, p, prof)
    if os.path.isdir(paths.models_dir()):                  # files without a profile can be used too
        for p in models_api._gguf_files(paths.models_dir()):
            if os.path.normcase(os.path.abspath(p)) not in used and not re.search(r"-(?!00001)\d{5}-of-\d{5}\.gguf$", p):
                add(p, p, {})
    return sorted(out, key=lambda m: not m["current"])[:60]


def line(m):
    """One model in one line, for the terminal and for the agent."""
    s = m.get("speed") or {}
    bits = [m.get("parameters"), m.get("quant"), f"{m['size_gb']} GB" if m.get("size_gb") else "",
            f"{round(m['context'] / 1024)}K context" if m.get("context") else "", "images" if m.get("vision") else "",
            f"{s['output_tok_s']} tok/s output" if s.get("output_tok_s") else "speed not measured",
            f"{s['prompt_tok_s']} tok/s reading" if s.get("prompt_tok_s") else ""]
    name = os.path.basename(m["name"]) if m["name"].endswith(".gguf") else m["name"]
    return f"{name}{' (current)' if m.get('current') else ''}: {', '.join(b for b in bits if b)}" + \
        (f". {m['about']}" if m.get("about") else "")
