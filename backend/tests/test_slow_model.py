"""The warning for a model that has to run partly on the CPU: when, why, and the reload afterwards."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_text
import hardware
import llama_local as L


def _card(monkeypatch, total=8192, programs=(), weights=5671):
    """Bonsai 2 27B's sizes: 26,624 bytes a token with a q8/q4 cache."""
    monkeypatch.setattr(L, "gpu_total_mib", lambda: total)
    monkeypatch.setattr(hardware, "vram_programs", lambda t=0: list(programs))
    monkeypatch.setattr(L, "gguf_meta", lambda b: {})
    monkeypatch.setattr(L, "kv_bytes_per_token", lambda m, kv: 26624.0)
    monkeypatch.setattr(L, "kv_fixed_bytes", lambda m, kv: 0)
    monkeypatch.setattr(L.os.path, "getsize", lambda p: weights * 1048576)


KV = ["-ctk", "q8_0", "-ctv", "q4_0"]


def test_the_reason_the_need_and_the_context_that_fits(monkeypatch):
    _card(monkeypatch, programs=[{"name": "Snipping Tool", "mib": 180}])
    r = L.slow_reason("m.gguf", "m.gguf", 7100, 61440, KV)
    assert (r["reason"], r["need_mib"], r["free_mib"], r["total_mib"]) == ("memory", 7921, 7100, 8192)
    assert r["ctx_fits"] == 32768
    assert r["programs"] == [{"name": "Snipping Tool", "mib": 180}]
    assert L.slow_reason("m.gguf", "m.gguf", 5900, 61440, KV)["ctx_fits"] == 0         # not even the weights fit


def test_one_cache_type_for_k_and_v_needs_less(monkeypatch):
    _card(monkeypatch)
    monkeypatch.setattr(L, "kv_bytes_per_token", lambda m, kv: 18432.0)      # q4/q4: 60K ran at 32 tok/s with 7192 free
    assert L.slow_reason("m.gguf", "m.gguf", 7192, 61440, ["-ctk", "q4_0", "-ctv", "q4_0"])["need_mib"] < 7192


def test_a_model_larger_than_the_card_blames_no_program(monkeypatch):
    _card(monkeypatch, programs=[{"name": "Snipping Tool", "mib": 180}], weights=9000)
    r = L.slow_reason("m.gguf", "m.gguf", 7000, 8192, KV)
    assert r["reason"] == "size" and r["programs"] == [] and r["ctx_fits"] == 0


def _start(monkeypatch, tmp_path, free, warn, ctx=8192):
    """ensure() up to the launch of llama-server, with this much GPU memory free. -> its command line"""
    (tmp_path / L.osproc.LLAMA_SERVER).write_bytes(b"")
    blob = tmp_path / "m.gguf"
    blob.write_bytes(b"")
    seen = []
    for name in ("_stop_locked", "_kill_stale", "reap_orphans", "_unload_ollama"):
        monkeypatch.setattr(L, name, lambda *a: None)
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    monkeypatch.setattr(L, "ollama_blob", lambda m: str(blob))
    monkeypatch.setattr(L, "_free_vram_mib", lambda: free)
    monkeypatch.setattr(L, "_state_dir", lambda: str(tmp_path))

    class Launched(Exception):
        pass

    def popen(cmd, **kw):
        seen.extend(cmd)
        kw["stdout"].close()
        raise Launched
    monkeypatch.setattr(L.subprocess, "Popen", popen)
    try:
        L.ensure("m.gguf", 1, ctx, extra_args=KV, slot="test", exe_dir=str(tmp_path), warn=warn)
    except Launched:
        pass
    return seen


def test_warns_when_split_or_when_the_context_overflows(monkeypatch, tmp_path):
    _card(monkeypatch)
    got = []
    assert "--fit" in _start(monkeypatch, tmp_path, 5900, got.append) and len(got) == 1
    assert "-ngl" in _start(monkeypatch, tmp_path, 7100, got.append, ctx=61440) and len(got) == 2
    assert "-ngl" in _start(monkeypatch, tmp_path, 7375, got.append, ctx=32768) and len(got) == 2    # 38 tok/s: no warning
    _start(monkeypatch, tmp_path, 0, got.append, ctx=61440)                                          # free memory unknown
    assert len(got) == 2


def test_a_failing_warning_does_not_stop_the_model(monkeypatch, tmp_path):
    _card(monkeypatch)

    def broken(info):
        raise RuntimeError("no window")
    assert "--fit" in _start(monkeypatch, tmp_path, 5900, broken)


def test_a_server_still_loading_can_be_ended(monkeypatch):
    """ensure() holds the lock until the model is up: ending it must not wait for that."""
    import threading

    class Proc:
        dead = threading.Event()
        poll = lambda self: 1 if self.dead.is_set() else None
        kill = lambda self: self.dead.set()
        wait = lambda self, timeout=None: 1
    proc, loading = Proc(), threading.Event()

    def ensure():
        with L._lock:
            loading.set()
            proc.dead.wait(10)
    monkeypatch.setitem(L._slots, "main", {"proc": proc, "key": None, "log": None, "port": 1})
    monkeypatch.setattr(L, "_pid_file", lambda slot="main": "no-such-file")
    th = threading.Thread(target=ensure, daemon=True)
    th.start()
    loading.wait(5)
    L.end_now()
    th.join(2)
    assert not th.is_alive() and not L.running("main")


def test_programs_are_summed_on_the_model_gpu_without_impossible_readings():
    rows = [("nv", "Claude", 60), ("nv", "Claude", 45), ("nv", "Windows desktop", 1100), ("nv", "Python", 95145),
            ("nv", "Tiny", 5), ("amd", "Edge", 300)]
    assert hardware.group_programs(rows, 8192) == [{"name": "Windows desktop", "mib": 1100}, {"name": "Claude", "mib": 105}]
    assert hardware.group_programs([], 8192) == []


def test_terminal_sentence_gives_the_reason():
    e = {"reason": "memory", "need_mib": 6321, "free_mib": 5900,
         "programs": [{"name": "Windows desktop", "mib": 1100}, {"name": "Claude", "mib": 105}]}
    s = cli_text.slow_model(e)
    assert "6.2 GB" in s and "5.8 GB" in s and "Claude" in s and "Windows desktop" not in s
    assert len(cli_text.slow_model(e, brief=True)) < 78
    assert "larger" in cli_text.slow_model({"reason": "size"})
