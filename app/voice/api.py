"""HTTP endpoints for voices, Voice Studio jobs, speech playback and the voice-quality setting."""
from __future__ import annotations

import asyncio
import io
import json
import re
import shutil
import threading
from pathlib import Path

import soundfile as sf
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from .. import documents, images, personas, store, videos
from ..config import OUTPUTS_DIR, SPEECH_DIR, get_settings, save_settings
from . import engine, gpu

router = APIRouter()
_END = object()


def _ev(**kw) -> str:
    return json.dumps(kw, ensure_ascii=False) + "\n"


def _check_available():
    ok, why = engine.available()
    if not ok:
        raise HTTPException(503, why)


def _url(path: Path) -> str:
    return "/api/outputs/" + path.resolve().relative_to(OUTPUTS_DIR.resolve()).as_posix()


def _voice_public(name: str) -> dict:
    info = engine.voice_info(name)
    ref = engine.voice_reference_path(name)
    return {**info, "name": name, "reference_url": f"/api/voices/{name}/reference?v={int(ref.stat().st_mtime)}"}


def run_job(what: str, fn, *args, **kwargs):
    """Run a GPU job (blocking) under the GPU lock."""
    with gpu.use(what):
        return fn(*args, **kwargs)


def stream_job(what: str, fn, *args, **kwargs) -> StreamingResponse:
    """Run a long GPU job in a thread and stream NDJSON progress: {type: progress|done|error}.
    The thread owns the GPU lock for its whole run, so a closed browser tab can't release it early."""
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()

    def post(x):
        try:
            loop.call_soon_threadsafe(q.put_nowait, x)
        except RuntimeError:
            pass

    def job():
        try:
            if not gpu.acquire(what, timeout=0.2):
                post({"type": "progress", "fraction": 0, "text": f"Waiting for the graphics card ({gpu.busy_with()})…"})
                gpu.acquire(what)
            try:
                post({"type": "progress", "fraction": 0.02, "text": "Loading the voice model…"})
                path, summary = fn(*args, progress=lambda f, d: post({"type": "progress", "fraction": f, "text": d}),
                                   **kwargs)
                post({"type": "done", "url": _url(path), "summary": summary, "file": str(path)})
            finally:
                gpu.release()
        except Exception as e:
            post({"type": "error", "message": str(e)})
        finally:
            post(_END)

    threading.Thread(target=job, daemon=True, name=what).start()

    async def gen():
        while True:
            x = await q.get()
            if x is _END:
                break
            yield _ev(**x)

    return StreamingResponse(gen(), media_type="application/x-ndjson")


# ----------------------------------------------------------------------------- status & settings
@router.get("/api/voice/status")
def voice_status():
    ok, why = engine.available()
    s = get_settings()
    return {"available": ok, "reason": why, "settings": s, "languages": engine.languages(),
            "fast_available": engine.MODEL_PATHS["base_small"].exists(), **engine.status()}


class SettingsBody(BaseModel):
    voice_quality: str | None = None


@router.put("/api/settings")
def put_settings(body: SettingsBody):
    changes = {k: v for k, v in body.model_dump().items() if v is not None}
    if changes.get("voice_quality") not in (None, "high", "fast"):
        raise HTTPException(400, "voice_quality must be 'high' or 'fast'")
    return save_settings(changes)


# ----------------------------------------------------------------------------- voice library
@router.get("/api/voices")
def voices():
    out = []
    for n in engine.list_voices():
        try:
            out.append(_voice_public(n))
        except Exception:
            continue
    return out


@router.get("/api/voices/{name}/reference")
def voice_reference(name: str):
    try:
        p = engine.voice_reference_path(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not p.exists():
        raise HTTPException(404, "No such voice")
    return FileResponse(p, media_type="audio/wav", headers={"Cache-Control": "max-age=31536000"})


@router.delete("/api/voices/{name}")
def delete_voice(name: str):
    try:
        msg = engine.delete_voice(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    # personalities that used this voice go back to text only
    gone = engine.safe_name(name).lower()
    cleared = []
    for p in personas.list_personas():
        if p.get("error") or not p.get("voice"):
            continue
        try:
            if engine.safe_name(p["voice"]).lower() != gone:
                continue
        except ValueError:   # an odd stored name can't match a real voice
            continue
        data = {k: v for k, v in p.items() if k not in ("id", "image_url")}
        personas.save_persona(p["id"], {**data, "voice": ""})
        cleared.append(p["name"])
    return {"message": msg, "personas_cleared": cleared}


class DesignBody(BaseModel):
    description: str
    text: str
    language: str = "english"


@router.post("/api/voices/design")
async def design(body: DesignBody):
    _check_available()
    try:
        path, secs = await asyncio.to_thread(run_job, "designing a voice", engine.design_preview,
                                             body.description, body.text, body.language)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"id": path.stem, "url": _url(path), "seconds": round(secs, 1),
            "warning": (f"It's {secs:.0f} s long; a shorter sample (10-15 s) works better as a voice."
                        if secs > engine.REF_WARN_S else "")}


class FromDesignBody(BaseModel):
    id: str
    name: str
    replace: bool = False


@router.post("/api/voices/from-design")
async def save_from_design(body: FromDesignBody):
    _check_available()
    if not re.fullmatch(r"[\w\-]+", body.id):
        raise HTTPException(400, "Bad preview id")
    wav_path = OUTPUTS_DIR / "designs" / f"{body.id}.wav"
    meta_path = wav_path.with_suffix(".json")
    if not wav_path.exists() or not meta_path.exists():
        raise HTTPException(404, "That preview no longer exists. Create it again.")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    wav, sr = sf.read(str(wav_path), dtype="float32")
    try:
        msg = await asyncio.to_thread(run_job, "saving a voice", engine.save_voice, body.name, wav, sr, meta["text"],
                                      description=meta["description"], language=meta["language"], source="design",
                                      overwrite=body.replace)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"message": msg, "voice": _voice_public(engine.safe_name(body.name))}


@router.post("/api/voices/upload")
async def upload_voice(request: Request, name: str, transcript: str = "", language: str = "auto",
                       no_transcript: bool = False, replace: bool = False):
    """Raw body = an audio file (WAV, FLAC, OGG or MP3). The browser recorder sends WAV."""
    _check_available()
    data = await request.body()
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(400, "That file is too big (max 50 MB).")
    try:
        wav, sr = sf.read(io.BytesIO(data), dtype="float32")
    except Exception:
        raise HTTPException(400, "Couldn't read that audio. Use WAV, FLAC, OGG or MP3 "
                                 "(M4A from phones: convert it, or record here in the browser).")
    try:
        msg = await asyncio.to_thread(run_job, "saving a voice", engine.save_voice, name, wav, sr,
                                      "" if no_transcript else transcript, description="(from recording)",
                                      language=language, source="recording", x_vector_only=no_transcript,
                                      overwrite=replace)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"message": msg, "voice": _voice_public(engine.safe_name(name))}


# ----------------------------------------------------------------------------- studio jobs
class ReadBody(BaseModel):
    voice: str
    text: str
    language: str | None = None
    sentence_pause: float = 0.25
    paragraph_pause: float = 0.7


@router.post("/api/studio/read")
async def studio_read(body: ReadBody):
    _check_available()
    return stream_job("reading a script", engine.read_script, body.voice, body.text, body.language, "base",
                      max(0.0, min(3.0, body.sentence_pause)), max(0.0, min(5.0, body.paragraph_pause)))


class DetectBody(BaseModel):
    script: str


@router.post("/api/studio/detect")
def studio_detect(body: DetectBody):
    names = engine.detect_speakers(body.script or "")
    by_lower = {v.lower(): v for v in engine.list_voices()}
    return {"speakers": names, "suggested": {n: by_lower.get(n.lower(), "") for n in names}}


class SceneBody(BaseModel):
    script: str
    cast: dict[str, str]
    not_characters: list[str] = []
    language: str = "auto"
    pause: float = 0.45


@router.post("/api/studio/scene")
async def studio_scene(body: SceneBody):
    _check_available()
    return stream_job("performing a conversation", engine.conversation, body.script, body.cast, body.language,
                      "base", max(0.0, min(3.0, body.pause)), not_characters=body.not_characters)


def _output_wavs(kind: str | None = None) -> list[Path]:
    """Finished audio files in outputs/ (not the part_###.wav pieces inside job folders), newest first."""
    files = [p for p in OUTPUTS_DIR.rglob("*.wav") if "part_" not in p.name and _kind_of(p) != "_job"]
    if kind:
        files = [p for p in files if _kind_of(p) == kind]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def _kind_of(p: Path) -> str:
    rel = p.relative_to(OUTPUTS_DIR).parts
    if len(rel) == 1:
        return "other"
    return rel[0] if len(rel) == 2 else "_job"   # deeper = something inside a job folder


def _companions(wav: Path) -> list[Path]:
    """A finished file plus what belongs to it: design metadata (.json) and the job folder with its pieces."""
    return [x for x in (wav, wav.with_suffix(".json"), wav.with_suffix("")) if x.exists()]


def _size(paths) -> int:
    total = 0
    for x in paths:
        if x.is_dir():
            total += sum(f.stat().st_size for f in x.rglob("*") if f.is_file())
        elif x.exists():
            total += x.stat().st_size
    return total


def _remove(paths) -> None:
    for x in paths:
        if x.is_dir():
            shutil.rmtree(x, ignore_errors=True)
        else:
            x.unlink(missing_ok=True)


def _safe_output(path: str) -> Path:
    p = (OUTPUTS_DIR / path).resolve()
    if (not p.is_relative_to(OUTPUTS_DIR.resolve()) or not p.is_file() or p.suffix.lower() != ".wav"
            or "part_" in p.name or _kind_of(p) == "_job"):
        raise HTTPException(404, "Not found")
    return p


@router.get("/api/outputs")
def outputs(limit: int = 60, kind: str | None = None):
    out = []
    for p in _output_wavs(kind)[:limit]:
        try:
            secs = round(sf.info(str(p)).duration, 1)
        except Exception:
            secs = 0
        out.append({"name": p.stem, "kind": _kind_of(p), "url": _url(p), "size": _size(_companions(p)),
                    "modified": p.stat().st_mtime, "seconds": secs})
    return out


@router.get("/api/outputs/{path:path}")
def output_file(path: str):
    return FileResponse(_safe_output(path), media_type="audio/wav")


@router.delete("/api/outputs/{path:path}")
def delete_output(path: str):
    """Delete one finished file (and its job folder / metadata)."""
    p = _safe_output(path)
    _remove(_companions(p))
    return {"ok": True}


# ----------------------------------------------------------------------------- storage: sizes & clearing
STORAGE_KINDS = {"scripts": "Read aloud", "conversations": "Scenes", "designs": "Voice design previews",
                 "other": "Other audio", "speech": "Spoken chat replies", "images": "Pictures", "videos": "Videos"}
# your own text: never part of "Delete everything" above; each is deleted on its own, on purpose
DATA_KINDS = {"chats": "Chats", "memories": "Memories", "documents": "Documents"}


def _speech_dirs() -> list[Path]:
    return [d for d in SPEECH_DIR.iterdir() if d.is_dir()] if SPEECH_DIR.exists() else []


@router.get("/api/storage")
def storage():
    cats = []
    for key, label in STORAGE_KINDS.items():
        if key == "speech":
            dirs = _speech_dirs()
            cats.append({"key": key, "label": label, "count": len(dirs), "bytes": _size(dirs)})
        elif key == "images":
            cats.append({"key": key, "label": label, **images.storage_info()})
        elif key == "videos":
            cats.append({"key": key, "label": label, **videos.storage_info()})
        else:
            wavs = _output_wavs(key)
            cats.append({"key": key, "label": label, "count": len(wavs),
                         "bytes": _size([x for w in wavs for x in _companions(w)])})
    total = sum(c["bytes"] for c in cats)
    cats.append({"key": "chats", "label": DATA_KINDS["chats"], "group": "data",
                 "count": store.count_conversations(), "bytes": 0})
    cats.append({"key": "memories", "label": DATA_KINDS["memories"], "group": "data",
                 "count": store.count_memories(), "bytes": 0})
    cats.append({"key": "documents", "label": DATA_KINDS["documents"], "group": "data", **documents.storage_info()})
    return {"categories": cats, "total_bytes": total}


class PurgeBody(BaseModel):
    what: str   # a STORAGE_KINDS key, or "all"


@router.post("/api/storage/purge")
def purge(body: PurgeBody):
    """Delete a whole category. "all" = every generated file (audio + pictures); chats, memories and documents
    only when asked for by name. Saved voices and personalities are never touched here."""
    keys = list(STORAGE_KINDS) if body.what == "all" else [body.what]
    if any(k not in STORAGE_KINDS and k not in DATA_KINDS for k in keys):
        raise HTTPException(400, "Unknown category")
    # wait briefly for the graphics card so a job that is still writing files isn't pulled out from under it
    if not gpu.acquire("clearing saved audio", timeout=3):
        raise HTTPException(409, f"Busy ({gpu.busy_with() or 'working'}). Try again when it's finished.")
    try:
        freed = 0
        for k in keys:
            if k == "images":
                freed += images.purge_all()
                continue
            if k == "videos":
                freed += videos.purge_all()
                continue
            if k == "chats":     # the chats + their spoken replies (the replies are chat text, as audio)
                store.delete_all_conversations()
                dirs = _speech_dirs()
                freed += _size(dirs)
                _remove(dirs)
                continue
            if k == "memories":
                store.delete_all_memories()
                continue
            if k == "documents":
                freed += documents.delete_all()
                continue
            paths = _speech_dirs() if k == "speech" else [x for w in _output_wavs(k) for x in _companions(w)]
            freed += _size(paths)
            _remove(paths)
    finally:
        gpu.release()
    return {"ok": True, "freed_bytes": freed}


# ----------------------------------------------------------------------------- speech files & replay
@router.get("/api/speech/{key}/{name}")
def speech_file(key: str, name: str):
    if not re.fullmatch(r"[0-9a-f]{16,20}", key) or not re.fullmatch(r"part_\d{3}\.wav", name):
        raise HTTPException(404, "Not found")
    p = SPEECH_DIR / key / name
    if not p.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(p, media_type="audio/wav")


class SpeakBody(BaseModel):
    text: str
    voice: str


@router.post("/api/speak")
async def speak(body: SpeakBody):
    """Speak (or replay) a piece of text in a saved voice. NDJSON: {type: audio|notice|error}, ends when done."""
    _check_available()
    if not engine.voice_exists(body.voice):
        raise HTTPException(404, "That voice doesn't exist anymore. Pick another one in the personality editor.")
    kind = engine.speak_kind(get_settings()["voice_quality"])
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
            if not gpu.acquire("speaking", timeout=0.2):
                post({"type": "notice", "text": f"Waiting for the graphics card ({gpu.busy_with()})…"})
                gpu.acquire("speaking")
            try:
                engine.speak(body.voice, body.text, kind,
                             on_piece=lambda i, p: post({"type": "audio", "index": i + 1,
                                                         "url": f"/api/speech/{p.parent.name}/{p.name}"}),
                             cancel=cancelled.is_set)
            finally:
                gpu.release()
        except Exception as e:
            post({"type": "error", "message": f"{type(e).__name__}: {e}"})
        finally:
            post(_END)

    threading.Thread(target=job, daemon=True, name="speak").start()

    async def gen():
        try:
            while True:
                x = await q.get()
                if x is _END:
                    break
                yield _ev(**x)
        finally:
            cancelled.set()

    return StreamingResponse(gen(), media_type="application/x-ndjson")
