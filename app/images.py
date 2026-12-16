"""Pictures from a description, made locally by MOSS-Image in AI Studio's own ComfyUI (comfy/).

How a picture is made (one GPU job at a time, through voice.gpu's lock):
  1. the voice models are parked in RAM and Ollama unloads its chat model (MOSS-Image + its text encoder need most of 12 GB)
  2. a private ComfyUI is started if it isn't running: own port (8190), no window, no add-ons
  3. the workflow below is queued; progress ("step 7 of 20") comes over ComfyUI's websocket
  4. the PNG is copied to outputs/images/ (+ a .json with the settings) and ComfyUI unloads its models
The private ComfyUI closes after `image_idle_minutes` without use, when its RAM grows past `image_max_ram_gb`, and
when AI Studio exits. A Windows job object kills it even if AI Studio's console window is simply closed.

Licence: MOSS-Image and its Qwen3.5-9B text encoder are Apache-2.0 -> commercial use is allowed. (Until 2026-12-14
this was FLUX.2 [klein] 9B, which is non-commercial.)
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from . import ollama_client as ollama
from . import personas
from .config import CACHE_DIR, CONFIG, OUTPUTS_DIR, ROOT
from .voice import engine, gpu

COMFY_DIR = ROOT / "comfy"
COMFY_APP = COMFY_DIR / "ComfyUI"
COMFY_PY = COMFY_DIR / "python_embeded" / "python.exe"
PORT = int(CONFIG.get("comfy_port", 8190))
URL = f"http://127.0.0.1:{PORT}"
IMAGES_DIR = OUTPUTS_DIR / "images"
WORK_DIR = CACHE_DIR / "comfy_images"           # ComfyUI's output folder; files are moved out right away
INPUT_DIR = CACHE_DIR / "comfy_input"           # ComfyUI's input folder (a video's starting picture); emptied after each job
LOG_FILE = CACHE_DIR / "comfy_images.log"
IDLE_MINUTES = float(CONFIG.get("image_idle_minutes", 5))
MAX_RAM_GB = float(CONFIG.get("image_max_ram_gb", 20))

MODEL_NAME = "MOSS-Image"
UNET = "moss_image_sft_int8_convrot.safetensors"
CLIP = "qwen3.5_9b_int8_convrot.safetensors"
VAE = "moss_flux2-vae.safetensors"
MODEL_FILES = [COMFY_APP / "models" / "diffusion_models" / UNET,
               COMFY_APP / "models" / "text_encoders" / CLIP,
               COMFY_APP / "models" / "vae" / VAE]
LICENCE = ("MOSS-Image uses the Apache 2.0 license: you may also use the pictures in things you sell. Don't copy "
           "other people's characters or logos.")

# key: (label, width, height) — multiples of 16, about one megapixel
SIZES = {"square": ("Square", 1024, 1024), "portrait": ("Portrait", 832, 1216),
         "landscape": ("Landscape", 1216, 832), "wide": ("Wide", 1344, 768)}
# key: (label, steps) — the model card's own recipe is 50 steps at guidance 3
QUALITIES = {"quick": ("Quick", 20), "normal": ("Normal", 30), "best": ("Best", 50)}
DEFAULT_GUIDANCE = 3.0
_NAME_RE = re.compile(r"^[\w\-]+\.png$")


class ImageError(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


def available() -> tuple[bool, str]:
    if not COMFY_PY.exists():
        return False, ("The picture engine isn't set up. It's optional: README.md, \"Pictures (optional)\", says what "
                       f"to put in the comfy folder ({COMFY_PY} is missing).")
    missing = [p.name for p in MODEL_FILES if not p.exists()]
    if missing:
        return False, "Model files are missing: " + ", ".join(missing)
    return True, ""


# ============================================================================ the private ComfyUI
def _kill_with_us(pid: int):
    """Put the process in a Windows job object that is closed (and its processes killed) when AI Studio exits,
    however it exits. Returns the job handle, which must stay open. None if it can't be done (not Windows)."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IOC(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount",
                                                    "OtherOperationCount", "ReadTransferCount",
                                                    "WriteTransferCount", "OtherTransferCount")]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IOC), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = EXTENDED()
    info.BasicLimitInformation.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))   # 9 = extended limits
    proc = k32.OpenProcess(0x0100 | 0x0001, False, pid)    # PROCESS_SET_QUOTA | PROCESS_TERMINATE
    ok = bool(proc) and bool(k32.AssignProcessToJobObject(job, proc))
    if proc:
        k32.CloseHandle(proc)
    if not ok:
        k32.CloseHandle(job)
        return None
    return job


class _Engine:
    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.job = None
        self.busy = False
        self.last_used = 0.0
        self._mx = threading.Lock()
        self._watch = None

    # ---- state
    def answering(self) -> bool:
        try:
            return httpx.get(f"{URL}/system_stats", timeout=2).status_code == 200
        except Exception:
            return False

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def ram_gb(self) -> float:
        if not self.running():
            return 0.0
        try:
            import psutil
            p = psutil.Process(self.proc.pid)
            return sum(x.memory_info().rss for x in [p, *p.children(recursive=True)]) / 1e9
        except Exception:
            return 0.0

    # ---- start / stop
    def ensure(self) -> None:
        with self._mx:
            if self.running():
                if self.answering():
                    return
                self._stop_locked()          # alive but not answering: start over
            if self.answering():
                raise ImageError(f"Another program already uses port {PORT}. Close it or set comfy_port in "
                                 f"config.yaml.")
            self._start_locked()

    def _start_locked(self) -> None:
        tmp = CACHE_DIR / "tmp"
        for d in (tmp, WORK_DIR, INPUT_DIR, IMAGES_DIR):
            d.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, TEMP=str(tmp), TMP=str(tmp), HF_HOME=str(CACHE_DIR / "hf"), HF_HUB_OFFLINE="1",
                   PIP_CACHE_DIR=str(CACHE_DIR / "pip"))
        if env.get("CUDA_VISIBLE_DEVICES", None) == "":
            env.pop("CUDA_VISIBLE_DEVICES")
        cmd = [str(COMFY_PY), "-s", "-E", "-X", "utf8", "main.py", "--listen", "127.0.0.1", "--port", str(PORT),
               "--disable-auto-launch", "--disable-all-custom-nodes",
               "--output-directory", str(WORK_DIR), "--input-directory", str(INPUT_DIR), "--preview-method", "none",
               *_privacy_args(),
               *[str(a) for a in (CONFIG.get("comfy_extra_args") or [])]]
        log = open(LOG_FILE, "a", encoding="utf-8")
        log.write(f"\n===== start {datetime.now().isoformat(timespec='seconds')}\n")
        log.flush()
        flags = 0x08000000 if sys.platform == "win32" else 0      # CREATE_NO_WINDOW
        self.proc = subprocess.Popen(cmd, cwd=str(COMFY_APP), env=env, stdout=log, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, creationflags=flags)
        log.close()
        self.job = _kill_with_us(self.proc.pid)
        end = time.time() + 300
        while time.time() < end:
            if self.proc.poll() is not None:
                self.proc = None
                raise ImageError("The picture engine (ComfyUI) stopped while starting. Details: " + _log_tail())
            if self.answering():
                self.last_used = time.time()
                self._start_watch()
                return
            time.sleep(1)
        self._stop_locked()
        raise ImageError("The picture engine (ComfyUI) didn't start within 5 minutes. Details: " + _log_tail())

    def stop(self) -> bool:
        with self._mx:
            return self._stop_locked()

    def _stop_locked(self) -> bool:
        if self.proc is None:
            return False
        if self.proc.poll() is None:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True)
            else:
                self.proc.terminate()
            try:
                self.proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pass
        self.proc = None
        if self.job:
            try:
                import ctypes
                ctypes.WinDLL("kernel32").CloseHandle(self.job)
            except Exception:
                pass
            self.job = None
        return True

    def _start_watch(self) -> None:
        if self._watch and self._watch.is_alive():
            return

        def watch():
            while self.running():
                time.sleep(15)
                if not self.busy and time.time() - self.last_used > IDLE_MINUTES * 60:
                    # take the GPU lock so a picture can't start while we close
                    if gpu.acquire("closing the picture engine", timeout=0.1):
                        try:
                            if not self.busy:
                                self.stop()
                        finally:
                            gpu.release()
        self._watch = threading.Thread(target=watch, daemon=True, name="comfy-idle")
        self._watch.start()

    # ---- one job
    def free(self) -> None:
        try:
            httpx.post(f"{URL}/free", json={"unload_models": True, "free_memory": True}, timeout=30)
        except Exception:
            pass

    def interrupt(self) -> None:
        try:
            httpx.post(f"{URL}/interrupt", timeout=10)
        except Exception:
            pass

    def upload(self, data: bytes, name: str) -> str:
        """Put a picture into the engine's private input folder (for a workflow's LoadImage). Returns its name."""
        r = httpx.post(f"{URL}/upload/image", files={"image": (name, data)}, data={"overwrite": "true"}, timeout=60)
        if r.status_code != 200:
            raise ImageError("The engine refused the picture: " + r.text[:200])
        return r.json()["name"]

    def clear_inputs(self) -> None:
        for p in INPUT_DIR.rglob("*") if INPUT_DIR.exists() else []:
            if p.is_file():          # ComfyUI keeps an empty "3d" folder there; only files go
                try:
                    p.unlink()
                except OSError:
                    pass

    def run(self, workflow: dict, on_progress, cancel, max_seconds: int = 1200) -> bytes:
        """Queue one job; returns the bytes of its first saved file (a PNG, or an MP4 from SaveVideo)."""
        from websockets.sync.client import connect
        cid = uuid.uuid4().hex
        with connect(f"ws://127.0.0.1:{PORT}/ws?clientId={cid}", open_timeout=15, max_size=None) as ws:
            r = httpx.post(f"{URL}/prompt", json={"prompt": workflow, "client_id": cid}, timeout=30)
            if r.status_code != 200:
                raise ImageError("The picture engine refused the job: " + _comfy_error(r))
            pid = r.json()["prompt_id"]
            start = time.time()
            while True:
                if cancel():
                    self.interrupt()
                    raise Cancelled()
                try:
                    msg = ws.recv(timeout=1.0)
                except TimeoutError:
                    if not self.running():
                        raise ImageError("The picture engine stopped unexpectedly. Details: " + _log_tail())
                    if time.time() - start > max_seconds:
                        self.interrupt()
                        raise ImageError(f"The job took longer than {max_seconds // 60} minutes; stopped.")
                    continue
                if isinstance(msg, bytes):
                    continue
                m = json.loads(msg)
                t, d = m.get("type"), m.get("data") or {}
                if d.get("prompt_id") not in (None, pid):
                    continue
                if t == "progress":
                    on_progress(int(d.get("value", 0)), int(d.get("max", 0)))
                elif t == "execution_error":
                    raise ImageError(f"{d.get('exception_type', 'Error')}: {d.get('exception_message', '')}".strip())
                elif t == "execution_interrupted":
                    raise Cancelled()
                elif t == "execution_success" or (t == "executing" and d.get("node") is None
                                                  and d.get("prompt_id") == pid):
                    break
        hist = httpx.get(f"{URL}/history/{pid}", timeout=30).json().get(pid) or {}
        pics = [i for out in (hist.get("outputs") or {}).values() for i in out.get("images", [])]
        if not pics:
            raise ImageError("The engine finished without a result.")
        pic = pics[0]
        r = httpx.get(f"{URL}/view", params={"filename": pic["filename"], "subfolder": pic.get("subfolder", ""),
                                             "type": pic.get("type", "output")}, timeout=60)
        r.raise_for_status()
        try:   # ComfyUI's copy isn't needed: ours lives in outputs/images
            (WORK_DIR / pic.get("subfolder", "") / pic["filename"]).unlink(missing_ok=True)
        except OSError:
            pass
        return r.content


ENGINE = _Engine()


def _privacy_args() -> list[str]:
    """Privacy options for the engine: no prompt hidden inside the PNG (ours is in the .json next to it and is deleted
    with it), no cloud/partner nodes, ComfyUI's file database only in memory. Only the ones this ComfyUI knows
    (an older install would refuse to start on an unknown option)."""
    wanted = [("--disable-metadata",), ("--offline",), ("--database-url", "sqlite:///:memory:")]
    try:
        known = (COMFY_APP / "comfy" / "cli_args.py").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    return [a for opt in wanted if f'"{opt[0]}"' in known for a in opt]


def _log_tail(n: int = 6) -> str:
    try:
        lines = [x for x in LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
        return " | ".join(lines[-n:])[-600:] or f"see {LOG_FILE}"
    except OSError:
        return f"see {LOG_FILE}"


def _comfy_error(r) -> str:
    try:
        j = r.json()
        err = j.get("error") or {}
        msg = err.get("message", "") + (": " + err["details"] if err.get("details") else "")
        for node in (j.get("node_errors") or {}).values():
            for e in node.get("errors", []):
                msg += f" | {e.get('message', '')} {e.get('details', '')}"
        return msg.strip() or r.text[:300]
    except Exception:
        return r.text[:300]


def shutdown() -> None:
    ENGINE.stop()


# ============================================================================ making pictures
def workflow(prompt: str, negative: str, width: int, height: int, steps: int, guidance: float, seed: int,
             prefix: str) -> dict:
    """MOSS-Image SFT, text to image, with its model card's settings (shift 5 is built into ComfyUI's loader; layer 22
    is skipped on the negative pass)."""
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": UNET, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": CLIP, "type": "moss_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": VAE}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["2", 0]}},
        "6": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "7": {"class_type": "SkipLayerGuidanceDiTSimple", "inputs": {"model": ["1", 0], "double_layers": "",
                                                                     "single_layers": "22", "start_percent": 0.0,
                                                                     "end_percent": 1.0}},
        "8": {"class_type": "KSampler", "inputs": {"model": ["7", 0], "positive": ["4", 0], "negative": ["5", 0],
                                                   "latent_image": ["6", 0], "seed": seed, "steps": steps,
                                                   "cfg": guidance, "sampler_name": "euler", "scheduler": "simple",
                                                   "denoise": 1.0}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": prefix}},
    }


def _slug(text: str, n: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:n].rstrip("-") or "picture"


def _save(png: bytes, meta: dict) -> dict:
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    base = f"{datetime.now():%Y-%m-%d_%H%M%S}_{_slug(meta['prompt'])}"
    path, i = IMAGES_DIR / f"{base}.png", 2
    while path.exists():
        path, i = IMAGES_DIR / f"{base}_{i}.png", i + 1
    path.write_bytes(png)
    path.with_suffix(".json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return _item(path, meta)


def _item(path: Path, meta: dict | None = None) -> dict:
    if meta is None:
        try:
            meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
    return {"name": path.name, "url": f"/api/images/file/{path.name}", "created": path.stat().st_mtime,
            "bytes": path.stat().st_size, **meta}


def generate(prompt: str, *, size: str = "square", quality: str = "normal", count: int = 1, seed: int | None = None,
             negative: str = "", guidance: float = DEFAULT_GUIDANCE, on_event=lambda e: None,
             cancel=lambda: False, lock_held: bool = False) -> list[dict]:
    """Make `count` pictures. Events: stage {text}, progress {value, max, index, count}, image {item}.
    lock_held=True when the caller (a chat reply) already holds the GPU lock."""
    ok, why = available()
    if not ok:
        raise ImageError(why)
    prompt = " ".join((prompt or "").split())
    if not prompt:
        raise ImageError("Describe the picture first.")
    size = size if size in SIZES else "square"
    quality = quality if quality in QUALITIES else "normal"
    count = max(1, min(4, int(count or 1)))
    guidance = max(1.0, min(10.0, float(guidance or DEFAULT_GUIDANCE)))
    _label, width, height = SIZES[size]
    steps = QUALITIES[quality][1]
    base_seed = int(seed) if seed not in (None, "") else random.randrange(1, 2**31)

    if not lock_held:
        if not gpu.acquire("making a picture", 0.3):
            on_event({"type": "stage", "text": f"Waiting for the graphics card ({gpu.busy_with() or 'busy'})…"})
            gpu.acquire("making a picture")
    ENGINE.busy = True
    made = []
    try:
        on_event({"type": "stage", "text": "Making room on the graphics card…"})
        engine.make_room_for_chat("high")        # parks every voice model in system RAM
        gpu.unload_ollama()
        if not ENGINE.running():
            on_event({"type": "stage", "text": "Starting the picture engine (about half a minute)…"})
        ENGINE.ensure()
        for i in range(count):
            if cancel():
                break
            s = base_seed + i
            on_event({"type": "stage", "text": f"Loading the model and reading your description…" if i == 0
                      else f"Painting picture {i + 1} of {count}…"})
            t0 = time.time()
            png = ENGINE.run(workflow(prompt, negative or "", width, height, steps, guidance, s, "aistudio"),
                             lambda v, m, i=i: on_event({"type": "progress", "value": v, "max": m, "index": i,
                                                         "count": count}),
                             cancel)
            meta = {"prompt": prompt, "negative": negative or "", "size": size, "width": width, "height": height,
                    "quality": quality, "steps": steps, "guidance": guidance, "seed": s, "model": MODEL_NAME,
                    "seconds": round(time.time() - t0, 1)}
            item = _save(png, meta)
            made.append(item)
            on_event({"type": "image", "item": item})
    except Cancelled:
        on_event({"type": "stage", "text": "Stopped."})
    finally:
        ENGINE.free()
        ENGINE.busy = False
        ENGINE.last_used = time.time()
        if ENGINE.ram_gb() > MAX_RAM_GB:          # RAM grew over many jobs (seen with the 3D pipeline): start fresh
            ENGINE.stop()
        if not lock_held:
            gpu.release()
    return made


def list_images(limit: int = 500) -> list[dict]:
    if not IMAGES_DIR.exists():
        return []
    files = sorted(IMAGES_DIR.glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    return [_item(p) for p in files]


def image_path(name: str) -> Path:
    if not _NAME_RE.match(name or ""):
        raise HTTPException(404, "Not found")
    p = IMAGES_DIR / name
    if not p.is_file():
        raise HTTPException(404, "Not found")
    return p


def storage_info() -> dict:
    files = list(IMAGES_DIR.glob("*.png")) if IMAGES_DIR.exists() else []
    size = sum(p.stat().st_size + (p.with_suffix(".json").stat().st_size if p.with_suffix(".json").exists() else 0)
               for p in files)
    return {"count": len(files), "bytes": size}


def purge_all() -> int:
    freed = 0
    if IMAGES_DIR.exists():
        for p in list(IMAGES_DIR.glob("*.png")) + list(IMAGES_DIR.glob("*.json")):
            freed += p.stat().st_size
            p.unlink(missing_ok=True)
    return freed


# ============================================================================ better descriptions
IMPROVE_PROMPT = """You write prompts for a text-to-image model. Rewrite the user's idea as ONE detailed English \
image description of 50-110 words. Order: main subject first (who/what, age, build, face, hair), then clothing and \
details, pose and expression, setting/background, lighting, camera framing, art style. Keep EVERY detail the user \
gave and don't contradict any. Add only details that make the picture clearer. No text, logos or watermarks unless \
asked. Write plain flowing sentences: no lists, no quotes, no title, no explanation. Output only the description."""


def prompt_model() -> str:
    m = CONFIG.get("image_prompt_model")
    if m:
        return m
    p = personas.get_persona(personas.default_persona_id()) or {}
    return p.get("model") or CONFIG["fast_chat_model"]


async def improve(text: str, system: str = IMPROVE_PROMPT) -> str:
    text = (text or "").strip()
    if not text:
        raise ImageError("Write a few words first.")
    if not await asyncio.to_thread(gpu.acquire, "improving a description", 0.3):
        await asyncio.to_thread(gpu.acquire, "improving a description")
    try:
        await asyncio.to_thread(engine.make_room_for_chat, "high")
        out = await ollama.chat_once(prompt_model(), [{"role": "system", "content": system},
                                                      {"role": "user", "content": text}],
                                     options={"temperature": 0.6, "num_ctx": 4096})
    finally:
        gpu.release()
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip().strip('"').strip()
    return out or text


# ============================================================================ chat tool
def chat_tool(description: str = "", shape: str = "square", **_ignored) -> str:
    """Called by a chat reply that already holds the GPU lock."""
    items = generate(description, size=shape if shape in SIZES else "square", quality="normal", lock_held=True)
    if not items:
        return "No picture was made (it was stopped)."
    it = items[0]
    return (f"[picture] {it['url']}\nThe picture was made and is shown to the user right in the chat. You cannot "
            f"see it yourself, so don't describe details you can't know; offer to change something if they like.")


# ============================================================================ web API
router = APIRouter()
_END = object()


def _ev(**kw) -> str:
    return json.dumps(kw, ensure_ascii=False) + "\n"


@router.get("/api/images/info")
def info():
    ok, why = available()
    return {"available": ok, "reason": why, "model": MODEL_NAME, "licence": LICENCE,
            "sizes": [{"key": k, "label": v[0], "width": v[1], "height": v[2]} for k, v in SIZES.items()],
            "qualities": [{"key": k, "label": v[0], "steps": v[1]} for k, v in QUALITIES.items()],
            "guidance": DEFAULT_GUIDANCE, "engine_running": ENGINE.running(), "engine_busy": ENGINE.busy,
            "idle_minutes": IDLE_MINUTES}


class GenerateBody(BaseModel):
    prompt: str
    negative: str = ""
    size: str = "square"
    quality: str = "normal"
    count: int = 1
    seed: int | None = None
    guidance: float = DEFAULT_GUIDANCE


@router.post("/api/images/generate")
async def generate_endpoint(body: GenerateBody):
    ok, why = available()
    if not ok:
        raise HTTPException(503, why)
    if not body.prompt.strip():
        raise HTTPException(400, "Describe the picture first.")
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()
    cancelled = threading.Event()

    def post(x):
        try:
            loop.call_soon_threadsafe(q.put_nowait, x)
        except RuntimeError:
            pass

    def job():
        try:
            generate(body.prompt, size=body.size, quality=body.quality, count=body.count, seed=body.seed,
                     negative=body.negative, guidance=body.guidance, on_event=post, cancel=cancelled.is_set)
        except Exception as e:
            post({"type": "error", "message": str(e) if isinstance(e, ImageError) else f"{type(e).__name__}: {e}"})
        finally:
            post(_END)

    threading.Thread(target=job, daemon=True, name="picture").start()

    async def gen():
        try:
            while True:
                x = await q.get()
                if x is _END:
                    break
                yield _ev(**x)
            yield _ev(type="done")
        finally:
            cancelled.set()          # browser closed / Stop pressed: the job interrupts ComfyUI

    return StreamingResponse(gen(), media_type="application/x-ndjson")


class ImproveBody(BaseModel):
    text: str


@router.post("/api/images/improve")
async def improve_endpoint(body: ImproveBody):
    try:
        return {"prompt": await improve(body.text)}
    except ImageError as e:
        raise HTTPException(400, str(e))
    except ollama.OllamaError as e:
        raise HTTPException(503, str(e))


@router.get("/api/images")
def images(limit: int = 500):
    return list_images(limit)


@router.get("/api/images/file/{name}")
def image_file(name: str):
    return FileResponse(image_path(name), media_type="image/png", headers={"Cache-Control": "max-age=31536000"})


@router.delete("/api/images/file/{name}")
def delete_image(name: str):
    p = image_path(name)
    p.unlink(missing_ok=True)
    p.with_suffix(".json").unlink(missing_ok=True)
    return {"ok": True}


@router.post("/api/images/engine/stop")
def stop_engine():
    if ENGINE.busy:
        raise HTTPException(409, "A picture is being made. Stop it first.")
    if not gpu.acquire("closing the picture engine", timeout=3):
        raise HTTPException(409, f"Busy ({gpu.busy_with() or 'working'}). Try again in a moment.")
    try:
        return {"ok": True, "stopped": ENGINE.stop()}
    finally:
        gpu.release()
