"""One graphics card, two kinds of models: Ollama (chat) and Qwen3-TTS (voice).

A single plain Lock serialises all GPU work in this process (chat replies, speech, Voice Studio jobs, memory
extraction). It is a plain Lock, not an RLock, on purpose: an async request acquires it in a worker thread and may
release it from another thread (or hand it to a speech job that releases it when finished).

Who frees what:
  - before a chat model runs: the voice engine parks its models in system RAM (`engine.make_room_for_chat`)
  - before a voice model loads: if free VRAM is short, Ollama is asked to unload its models (`unload_ollama`)
"""
from __future__ import annotations

import threading
import time

import httpx

from ..config import CONFIG

BASE = CONFIG["ollama_url"].rstrip("/")
LOCK = threading.Lock()
_holder = {"what": None, "since": 0.0}


def acquire(what: str, timeout: float = -1) -> bool:
    ok = LOCK.acquire(timeout=timeout)
    if ok:
        _holder.update(what=what, since=time.time())
    return ok


def release() -> None:
    _holder.update(what=None, since=0.0)
    LOCK.release()


def busy_with() -> str | None:
    return _holder["what"]


class use:
    """with gpu.use("studio"): ...   (blocking; for sync code)"""
    def __init__(self, what: str):
        self.what = what

    def __enter__(self):
        acquire(self.what)
        return self

    def __exit__(self, *exc):
        release()


# ----------------------------------------------------------------------------- Ollama side
def ollama_loaded() -> list[dict]:
    try:
        r = httpx.get(f"{BASE}/api/ps", timeout=5)
        r.raise_for_status()
        return r.json().get("models", [])
    except Exception:
        return []


def unload_ollama(timeout: float = 20.0) -> list[str]:
    """Ask Ollama to unload every loaded model and wait until it has. Returns the names unloaded."""
    names = [m.get("name") or m.get("model") for m in ollama_loaded()]
    for n in names:
        try:
            httpx.post(f"{BASE}/api/generate", json={"model": n, "keep_alive": 0}, timeout=30)
        except Exception:
            pass
    end = time.time() + timeout
    while names and time.time() < end and ollama_loaded():
        time.sleep(0.25)
    return names


def ollama_on_cpu(model: str) -> bool:
    """True if Ollama had to put part of `model` in system RAM (it doesn't fail when VRAM is short; it slows down)."""
    for m in ollama_loaded():
        if (m.get("name") == model or m.get("model") == model) and m.get("size_vram", 0) < m.get("size", 0) * 0.98:
            return True
    return False


def prewarm_ollama(model: str, num_ctx: int) -> None:
    """Load a chat model in the background so the next message starts fast. num_ctx must match the chat's."""
    try:
        httpx.post(f"{BASE}/api/generate", json={"model": model, "keep_alive": CONFIG["keep_alive"],
                                                  "options": {"num_ctx": num_ctx}}, timeout=300)
    except Exception:
        pass


def ollama_vram_gb() -> float:
    return sum(m.get("size_vram", 0) for m in ollama_loaded()) / 1e9


def vram_total_gb() -> float:
    try:
        import torch
        return torch.cuda.get_device_properties(0).total_memory / 1e9
    except Exception:
        return 0.0


def vram_free_gb() -> float:
    """NOTE: on Windows this is unreliable when another process (Ollama) holds VRAM; it can report memory as free
    that the driver would only provide by spilling into slow system RAM. Budget with ollama_vram_gb() instead."""
    try:
        import torch
        free, _total = torch.cuda.mem_get_info()
        return free / 1e9
    except Exception:
        return 0.0
