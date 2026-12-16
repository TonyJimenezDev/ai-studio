"""Paths and settings loaded from config.yaml (+ data/settings.json for options changed in the UI)."""
import json
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
# Tests point these at a scratch folder so they never touch the user's chats, memories or personas.
DATA_DIR = Path(os.environ.get("AI_STUDIO_DATA_DIR") or ROOT / "data")
PERSONA_DIR = Path(os.environ.get("AI_STUDIO_PERSONA_DIR") or ROOT / "personas")
DOCS_DIR = Path(os.environ.get("AI_STUDIO_DOCS_DIR") or ROOT / "documents")
WORKSPACE_DIR = ROOT / "workspace"
STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_PERSONA_DIR = Path(__file__).resolve().parent / "default_personas"
TTS_MODELS_DIR = ROOT / "models" / "tts"
VOICES_DIR = Path(os.environ.get("AI_STUDIO_VOICES_DIR") or ROOT / "voices")
OUTPUTS_DIR = Path(os.environ.get("AI_STUDIO_OUTPUTS_DIR") or ROOT / "outputs")
CACHE_DIR = ROOT / "cache"
SPEECH_DIR = Path(os.environ.get("AI_STUDIO_SPEECH_DIR") or CACHE_DIR / "speech")
SETTINGS_FILE = DATA_DIR / "settings.json"

DEFAULTS = {
    "ollama_url": "http://127.0.0.1:11434",
    "host": "127.0.0.1",
    "port": 8765,
    "open_browser": True,
    "default_persona": "mia",
    "history_messages": 40,
    "keep_alive": "30m",
    "embedding_model": "nomic-embed-text",
    "doc_chunk_chars": 1200,
    "doc_chunk_overlap": 200,
    "doc_top_k": 5,
    "doc_min_score": 0.55,
    # Voice
    "fast_chat_model": "qwen3:8b",   # chat model used in Fast voice mode (stays loaded next to the small voice model)
    # Pictures (app/images.py): AI Studio's own ComfyUI in comfy/, started when needed
    "comfy_port": 8190,              # not 8188, so it never collides with a ComfyUI started by hand
    "image_idle_minutes": 5,         # close the picture engine after this long without use
    "image_max_ram_gb": 20,          # restart it when its RAM grows past this
    "image_prompt_model": "",        # model for "Improve description"; empty = the default personality's model
    "comfy_extra_args": [],          # extra ComfyUI command-line options, e.g. ["--reserve-vram", "1.5"]
    # Football page (app/football.py)
    "ffmpeg_dir": "",                # folder with ffmpeg.exe + ffprobe.exe; empty = tools/ffmpeg/bin, then PATH
}

# Options the UI can change; saved in data/settings.json
UI_DEFAULTS = {
    "voice_quality": "high",   # "high" = persona's model + 1.7B voice (swaps); "fast" = fast_chat_model + 0.6B voice (no swap)
}


def _load() -> dict:
    cfg = dict(DEFAULTS)
    path = ROOT / "config.yaml"
    if path.exists():
        cfg.update(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    return cfg


CONFIG = _load()

for _d in (DATA_DIR, PERSONA_DIR, DOCS_DIR, WORKSPACE_DIR, VOICES_DIR, OUTPUTS_DIR, SPEECH_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def get_settings() -> dict:
    s = dict(UI_DEFAULTS)
    try:
        s.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    if s.get("voice_quality") not in ("high", "fast"):
        s["voice_quality"] = "high"
    return s


def save_settings(changes: dict) -> dict:
    s = get_settings()
    for k, v in changes.items():
        if k in UI_DEFAULTS:
            s[k] = v
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
    os.replace(tmp, SETTINGS_FILE)
    return get_settings()
