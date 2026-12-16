"""Short videos from a description (and optionally a starting picture), made locally by Wan 2.2 TI2V-5B in the same
private ComfyUI as the Images page (app/images.py: same engine, same GPU lock, same idle close).

How a video is made (one GPU job at a time, through voice.gpu's lock):
  1. voice models are parked in RAM and Ollama unloads its chat model (the video model needs the whole 12 GB card)
  2. the private ComfyUI is started if needed; a starting picture goes into its private input folder
  3. the workflow below runs (same settings as ComfyUI's "Wan 2.2 5B" template); progress comes per step
  4. the MP4 goes to outputs/videos/ with a .json (description + settings) and, if used, the starting picture

Privacy: file names hold no words of the description; the engine runs with --disable-metadata, so the MP4 carries no
prompt; the engine's input folder is emptied after every job; deleting a video deletes all of its files.
Licence: Wan 2.2 and its umT5 text encoder are Apache-2.0 -> commercial use is allowed.
"""
from __future__ import annotations

import asyncio
import base64
import json
import random
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from . import images
from . import ollama_client as ollama
from .config import CONFIG, OUTPUTS_DIR
from .images import COMFY_APP, COMFY_PY, ENGINE, Cancelled, ImageError
from .voice import engine, gpu

VIDEOS_DIR = OUTPUTS_DIR / "videos"
MODEL_NAME = "Wan 2.2 TI2V-5B"
UNET = "wan2.2_ti2v_5B_fp16.safetensors"
CLIP = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
VAE = "wan2.2_vae.safetensors"
MODEL_FILES = [COMFY_APP / "models" / "diffusion_models" / UNET,
               COMFY_APP / "models" / "text_encoders" / CLIP,
               COMFY_APP / "models" / "vae" / VAE]
LICENCE = ("Wan 2.2 uses the Apache 2.0 license: you may also use the videos in things you sell. Don't copy other "
           "people's characters or logos.")
FPS = 24
STEPS = 20
MAX_SECONDS = int(CONFIG.get("video_max_minutes", 60)) * 60
# Wan 2.2 5B wants sizes in steps of 32 and 4n+1 frames
SHAPES = {"landscape": "Landscape", "portrait": "Portrait"}
QUALITIES = {"draft": ("Draft", 832, 480), "full": ("Full", 1280, 704)}         # landscape size; portrait = swapped
LENGTHS = {"short": ("2 s", 49), "normal": ("5 s", 121)}
# Wan's own default "leave out" text (Chinese, as the model was trained with it): over-saturated, static, blurry,
# subtitles, worst quality, JPEG artifacts, extra/fused fingers, bad hands/faces, deformed limbs, messy background,
# three legs, crowded background, walking backwards. The user's own "leave out" text is added in front of it.
WAN_NEGATIVE = ("色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，"
                "多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走")
START_TYPES = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg", b"RIFF": ".webp"}
MAX_START_BYTES = 25 * 1024 * 1024
_NAME_RE = re.compile(r"^[\w\-]+\.mp4$")

IMPROVE_PROMPT = """You write prompts for a text-to-video model that makes 2-5 second clips. Rewrite the user's idea \
as ONE detailed English description of 50-110 words. Order: the main subject (who/what, look, clothing), what moves \
and how (one clear action, its speed), the setting, lighting, then the camera (static, slow pan, tracking, push in) \
and the style. Keep EVERY detail the user gave and don't contradict any. One continuous shot: no scene cuts, no text \
on screen unless asked. Plain flowing sentences: no lists, no quotes, no title. Output only the description."""


def available() -> tuple[bool, str]:
    if not COMFY_PY.exists():
        return False, ("The video engine isn't set up. It's optional: README.md, \"Video (optional, private)\", says "
                       "what to put in the comfy folder.")
    missing = [p.name for p in MODEL_FILES if not p.exists()]
    if missing:
        return False, "Video model files are missing: " + ", ".join(missing)
    return True, ""


def size_of(shape: str, quality: str) -> tuple[int, int]:
    _label, w, h = QUALITIES.get(quality, QUALITIES["draft"])
    return (h, w) if shape == "portrait" else (w, h)


def workflow(prompt: str, negative: str, width: int, height: int, frames: int, seed: int,
             start_name: str | None = None) -> dict:
    """ComfyUI's "Wan 2.2 5B" template (video_wan2_2_5B_ti2v): uni_pc/simple, cfg 5, shift 8, 24 fps."""
    latent = {"vae": ["39", 0], "width": width, "height": height, "length": frames, "batch_size": 1}
    wf = {
        "37": {"class_type": "UNETLoader", "inputs": {"unet_name": UNET, "weight_dtype": "default"}},
        "38": {"class_type": "CLIPLoader", "inputs": {"clip_name": CLIP, "type": "wan", "device": "default"}},
        "39": {"class_type": "VAELoader", "inputs": {"vae_name": VAE}},
        "48": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["37", 0], "shift": 8}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["38", 0], "text": prompt}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["38", 0], "text": negative}},
        "55": {"class_type": "Wan22ImageToVideoLatent", "inputs": latent},
        "3": {"class_type": "KSampler", "inputs": {"model": ["48", 0], "positive": ["6", 0], "negative": ["7", 0],
                                                   "latent_image": ["55", 0], "seed": seed, "steps": STEPS, "cfg": 5,
                                                   "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["39", 0]}},
        "57": {"class_type": "CreateVideo", "inputs": {"images": ["8", 0], "fps": FPS}},
        "58": {"class_type": "SaveVideo", "inputs": {"video": ["57", 0], "filename_prefix": "video/aistudio",
                                                     "format": "auto", "codec": "auto"}},
    }
    if start_name:
        wf["56"] = {"class_type": "LoadImage", "inputs": {"image": start_name}}
        latent["start_image"] = ["56", 0]
    return wf


def start_ext(data: bytes) -> str:
    for magic, ext in START_TYPES.items():
        if data.startswith(magic) and (ext != ".webp" or data[8:12] == b"WEBP"):
            return ext
    raise ImageError("The starting picture must be a PNG, JPEG or WebP file.")


def _new_path() -> Path:
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    base = f"{datetime.now():%Y-%m-%d_%H%M%S}_video"          # no words from the description: privacy
    path, i = VIDEOS_DIR / f"{base}.mp4", 2
    while path.exists():
        path, i = VIDEOS_DIR / f"{base}_{i}.mp4", i + 1
    return path


def _companions(p: Path) -> list[Path]:
    """The video and everything saved with it (settings, starting picture)."""
    return [p, p.with_suffix(".json"), *p.parent.glob(p.stem + ".start.*")]


def _item(path: Path, meta: dict | None = None) -> dict:
    if meta is None:
        try:
            meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
    start = next(iter(path.parent.glob(path.stem + ".start.*")), None)
    return {"name": path.name, "url": f"/api/videos/file/{path.name}", "created": path.stat().st_mtime,
            "bytes": path.stat().st_size, **meta,
            "start_url": f"/api/videos/start/{path.name}" if start else None}


def generate(prompt: str, *, shape: str = "landscape", quality: str = "draft", length: str = "short",
             seed: int | None = None, negative: str = "", start: bytes | None = None,
             on_event=lambda e: None, cancel=lambda: False) -> dict | None:
    """Make one video. Events: stage {text}, progress {value, max}, video {item}. Returns the item (None if stopped)."""
    ok, why = available()
    if not ok:
        raise ImageError(why)
    prompt = " ".join((prompt or "").split())
    if not prompt:
        raise ImageError("Describe the video first.")
    shape = shape if shape in SHAPES else "landscape"
    quality = quality if quality in QUALITIES else "draft"
    length = length if length in LENGTHS else "short"
    width, height = size_of(shape, quality)
    frames = LENGTHS[length][1]
    seed = int(seed) if seed not in (None, "") else random.randrange(1, 2**31)
    ext = start_ext(start) if start else None
    user_negative = " ".join((negative or "").split())
    full_negative = f"{user_negative}, {WAN_NEGATIVE}" if user_negative else WAN_NEGATIVE

    if not gpu.acquire("making a video", 0.3):
        on_event({"type": "stage", "text": f"Waiting for the graphics card ({gpu.busy_with() or 'busy'})…"})
        gpu.acquire("making a video")
    ENGINE.busy = True
    item = None
    try:
        on_event({"type": "stage", "text": "Making room on the graphics card…"})
        engine.make_room_for_chat("high")        # parks every voice model in system RAM
        gpu.unload_ollama()
        if not ENGINE.running():
            on_event({"type": "stage", "text": "Starting the video engine (about half a minute)…"})
        ENGINE.ensure()
        start_name = ENGINE.upload(start, f"start_{random.randrange(1, 2**31)}{ext}") if start else None
        on_event({"type": "stage", "text": "Loading the video model and reading your description (about a minute)…"})
        t0 = time.time()
        mp4 = ENGINE.run(workflow(prompt, full_negative, width, height, frames, seed, start_name),
                         lambda v, m: on_event({"type": "progress", "value": v, "max": m}),
                         cancel, max_seconds=MAX_SECONDS)
        path = _new_path()
        path.write_bytes(mp4)
        if start:
            path.with_name(path.stem + ".start" + ext).write_bytes(start)
        meta = {"prompt": prompt, "negative": user_negative, "shape": shape, "quality": quality, "length": length,
                "width": width, "height": height, "frames": frames, "fps": FPS, "steps": STEPS, "seed": seed,
                "model": MODEL_NAME, "seconds": round(time.time() - t0, 1), "from_picture": bool(start)}
        path.with_suffix(".json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        item = _item(path, meta)
        on_event({"type": "video", "item": item})
    except Cancelled:
        on_event({"type": "stage", "text": "Stopped."})
    finally:
        ENGINE.clear_inputs()                    # the starting picture doesn't stay in the engine's folder
        ENGINE.free()
        ENGINE.busy = False
        ENGINE.last_used = time.time()
        if ENGINE.ram_gb() > images.MAX_RAM_GB:
            ENGINE.stop()
        gpu.release()
    return item


def list_videos(limit: int = 500) -> list[dict]:
    if not VIDEOS_DIR.exists():
        return []
    files = sorted(VIDEOS_DIR.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    return [_item(p) for p in files]


def video_path(name: str) -> Path:
    if not _NAME_RE.match(name or ""):
        raise HTTPException(404, "Not found")
    p = VIDEOS_DIR / name
    if not p.is_file():
        raise HTTPException(404, "Not found")
    return p


def storage_info() -> dict:
    files = list(VIDEOS_DIR.glob("*.mp4")) if VIDEOS_DIR.exists() else []
    return {"count": len(files), "bytes": sum(x.stat().st_size for p in files for x in _companions(p) if x.exists())}


def purge_all() -> int:
    freed = 0
    if VIDEOS_DIR.exists():
        for p in VIDEOS_DIR.iterdir():
            if p.is_file():
                freed += p.stat().st_size
                p.unlink(missing_ok=True)
    return freed


# ============================================================================ web API
router = APIRouter()
_END = object()


def _ev(**kw) -> str:
    return json.dumps(kw, ensure_ascii=False) + "\n"


@router.get("/api/videos/info")
def info():
    ok, why = available()
    return {"available": ok, "reason": why, "model": MODEL_NAME, "licence": LICENCE,
            "shapes": [{"key": k, "label": v} for k, v in SHAPES.items()],
            "qualities": [{"key": k, "label": v[0], "width": v[1], "height": v[2]} for k, v in QUALITIES.items()],
            "lengths": [{"key": k, "label": v[0], "frames": v[1]} for k, v in LENGTHS.items()],
            "engine_running": ENGINE.running(), "engine_busy": ENGINE.busy, "idle_minutes": images.IDLE_MINUTES}


class GenerateBody(BaseModel):
    prompt: str
    negative: str = ""
    shape: str = "landscape"
    quality: str = "draft"
    length: str = "short"
    seed: int | None = None
    start_picture: str | None = None      # a picture from the Images page (its file name) ...
    start_data: str | None = None         # ... or an uploaded one (base64 or a data: URL)


def _start_bytes(body: GenerateBody) -> bytes | None:
    if body.start_picture:
        return images.image_path(body.start_picture).read_bytes()
    if body.start_data:
        data = body.start_data.split(",", 1)[1] if body.start_data.startswith("data:") else body.start_data
        try:
            raw = base64.b64decode(data, validate=True)
        except ValueError:
            raise HTTPException(400, "The starting picture couldn't be read.")
        if len(raw) > MAX_START_BYTES:
            raise HTTPException(400, "The starting picture is too big (25 MB at most).")
        try:
            start_ext(raw)
        except ImageError as e:
            raise HTTPException(400, str(e))
        return raw
    return None


@router.post("/api/videos/generate")
async def generate_endpoint(body: GenerateBody):
    ok, why = available()
    if not ok:
        raise HTTPException(503, why)
    if not body.prompt.strip():
        raise HTTPException(400, "Describe the video first.")
    start = _start_bytes(body)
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
            generate(body.prompt, shape=body.shape, quality=body.quality, length=body.length, seed=body.seed,
                     negative=body.negative, start=start, on_event=post, cancel=cancelled.is_set)
        except Exception as e:
            post({"type": "error", "message": str(e) if isinstance(e, ImageError) else f"{type(e).__name__}: {e}"})
        finally:
            post(_END)

    threading.Thread(target=job, daemon=True, name="video").start()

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


@router.post("/api/videos/improve")
async def improve_endpoint(body: ImproveBody):
    try:
        return {"prompt": await images.improve(body.text, IMPROVE_PROMPT)}
    except ImageError as e:
        raise HTTPException(400, str(e))
    except ollama.OllamaError as e:
        raise HTTPException(503, str(e))


@router.get("/api/videos")
def videos(limit: int = 500):
    return list_videos(limit)


@router.get("/api/videos/file/{name}")
def video_file(name: str):
    return FileResponse(video_path(name), media_type="video/mp4")


@router.get("/api/videos/start/{name}")
def start_file(name: str):
    p = video_path(name)
    start = next(iter(p.parent.glob(p.stem + ".start.*")), None)
    if not start:
        raise HTTPException(404, "No starting picture")
    kind = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}.get(start.suffix, "image/png")
    return FileResponse(start, media_type=kind)


@router.delete("/api/videos/file/{name}")
def delete_video(name: str):
    for x in _companions(video_path(name)):
        x.unlink(missing_ok=True)
    return {"ok": True}
