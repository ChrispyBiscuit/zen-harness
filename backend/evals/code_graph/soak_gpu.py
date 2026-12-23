"""GPU memory soak for the 27B on an 8 GB card: is the slowdown seen in the code_graph A/B (27 -> 0.6 tok/s mid-run,
at full clocks) a leak in the server, or other programs pushing its memory out to system RAM?

The server is started the way Zazen starts it (AgentEngine.prepare, auto fit = 60K), then sent agent-like requests
(4K-24K token prompts, 200 tokens out) for the whole run; every request's read/generate speed is logged with the
server's GPU memory (dedicated / shared). Phases, by minute:
  0-20   steady (a leak shows as memory growing or speed falling with nothing else running)
  20-23  another program takes GPU memory: Ollama's nomic-embed-text (~0.5 GB)
  23-33  steady
  33-36  a bigger one: a second llama-server with 16 layers of the 27B on the GPU (~2 GB)
  36-50  steady (does speed come back once the other program has gone?)

  venv\\Scripts\\python.exe evals\\code_graph\\soak_gpu.py [--ctx 0] [--minutes 50]
"""
import argparse
import csv
import glob
import json
import os
import random
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(os.path.dirname(HERE))
ap = argparse.ArgumentParser()
ap.add_argument("--ctx", type=int, default=0, help="context cap; 0 = Zazen's own fit")
ap.add_argument("--minutes", type=float, default=50)
ap.add_argument("--settings", default=os.path.expanduser(r"~\programs(x86)\Zazen\settings.json"))
args = ap.parse_args()
RUN = os.path.join(HERE, "runs", "soak-" + time.strftime("%H%M"))
os.makedirs(RUN, exist_ok=True)
os.environ["LWS_DATA_DIR"] = os.path.join(RUN, "data")
for k in ("LWS_NO_TELEGRAM", "LWS_NO_SCHEDULER", "LWS_NO_INDEXER"):
    os.environ[k] = "1"
sys.path.insert(0, BACKEND)
import agentic  # noqa: E402
from agent_config import DEFAULT_AGENT  # noqa: E402

# the bigger disturber: a second server holding 16 of the 27B's layers on the card (~2 GB)
OTHER = os.path.join(os.path.expanduser("~"), "models", "Ternary-Bonsai-2-27B-PTQ1_0.gguf")
OTHER_EXE = os.path.join(os.path.expanduser("~"), "llama.cpp-prism", "llama-server.exe")


def gpu_mem(pid):
    """(dedicated MB, shared MB) of one process on the NVIDIA card, from Windows' GPU counters."""
    ps = ("$s=(Get-Counter '\\GPU Process Memory(pid_%d_*)\\Shared Usage','\\GPU Process Memory(pid_%d_*)\\Dedicated "
          "Usage' -ErrorAction SilentlyContinue).CounterSamples; $d=0;$h=0; foreach($x in $s){ if($x.Path -like "
          "'*shared*'){$h+=$x.CookedValue}else{$d+=$x.CookedValue} }; '{0} {1}' -f [int]($d/1MB),[int]($h/1MB)") % (pid, pid)
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=30).stdout
        d, h = out.split()
        return int(d), int(h)
    except Exception:
        return -1, -1


def card():
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,clocks.sm,power.draw,pstate",
                          "--format=csv,noheader,nounits"], capture_output=True, text=True).stdout.strip()
    return [x.strip() for x in out.split(",")]


def post(url, body, timeout=900):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


# the corpus the agent reads: the backend's own source
TEXT = "".join(open(f, encoding="utf-8", errors="ignore").read()
               for f in sorted(glob.glob(os.path.join(BACKEND, "*.py"))))

with open(args.settings, encoding="utf-8") as f:
    s = json.load(f)
cfg = dict(DEFAULT_AGENT, **(s.get("agent") or {}))
cfg.update(roots=[RUN], fanout={"enabled": False}, hybrid={"enabled": False}, advisor={"enabled": False},
           mcp_servers=[])
if args.ctx:
    cfg["hardware"] = dict(cfg.get("hardware") or {}, num_ctx=args.ctx)
e = agentic.AgentEngine(cfg, lambda *a, **k: None, ask=lambda r: "deny", conv_id="soak", title="soak")
e.prepare()
base = str(e.base).rstrip("/").removesuffix("/v1")
pid = int(subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-Process llama-server).Id"],
                         capture_output=True, text=True).stdout.split()[0])
print(f"server {base} pid {pid} ctx {e.cfg.get('num_ctx')}", flush=True)

out = open(os.path.join(RUN, "soak.csv"), "w", newline="", encoding="utf-8")
w = csv.writer(out)
w.writerow(["min", "phase", "prompt_tok", "cached_tok", "read_tps", "gen_tps", "ded_mb", "shared_mb", "card_used_mb",
            "sm_mhz", "watts", "pstate"])
t0 = time.time()
other = None
phase = "steady"
rnd = random.Random(1)
history = ""
while (m := (time.time() - t0) / 60) < args.minutes:
    if 20 <= m < 23 and phase != "ollama":
        phase = "ollama"
        try:
            post("http://127.0.0.1:11434/api/embed", {"model": "nomic-embed-text", "input": "warm up", "keep_alive": "3m"})
        except Exception as x:
            print("ollama:", x, flush=True)
    elif 23 <= m < 33 and phase == "ollama":
        phase = "after-ollama"
        try:
            post("http://127.0.0.1:11434/api/embed", {"model": "nomic-embed-text", "input": "", "keep_alive": 0})
        except Exception:
            pass
    elif 33 <= m < 36 and other is None and os.path.exists(OTHER):
        phase = "second-server"
        other = subprocess.Popen([OTHER_EXE, "-m", OTHER, "-ngl", "16", "-c", "2048", "--port", "8131"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif m >= 36 and other is not None:
        other.kill()
        other.wait()
        other = False
        phase = "after-second-server"
    # agent-like: a conversation that grows, and every few steps a new start (a compaction / a new chat)
    if not history or len(history) > 24000 * 4 or rnd.random() < 0.15:
        i = rnd.randrange(0, len(TEXT) - 20000)
        history = f"[chat {rnd.random()}]\n" + TEXT[i:i + 4000 * 4]
    else:
        i = rnd.randrange(0, len(TEXT) - 20000)
        history += TEXT[i:i + rnd.choice([2000, 4000, 8000])]
    try:
        r = post(base + "/completion", {"prompt": history + "\n\nSummarise the code above.", "n_predict": 200,
                                        "ignore_eos": True, "cache_prompt": True, "temperature": 0.7})
        tm = r.get("timings") or {}
    except Exception as x:
        print("request failed:", x, flush=True)
        tm = {}
    d, h = gpu_mem(pid)
    c = card()
    row = [round(m, 1), phase, tm.get("prompt_n"), tm.get("cache_n"), round(tm.get("prompt_per_second") or 0),
           round(tm.get("predicted_per_second") or 0, 1), d, h, *c]
    w.writerow(row)
    out.flush()
    print(*row, flush=True)
if other:
    other.kill()
subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
