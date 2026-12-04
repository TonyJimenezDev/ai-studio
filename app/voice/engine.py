"""Voice engine (Qwen3-TTS): voice library, text splitting, batched generation, stitching, chat speech.

No web code here. Callers MUST hold gpu.LOCK (via gpu.acquire/gpu.use) around anything that touches a model:
design_preview, save_voice, read_script, conversation, speak, make_room_for_chat, warm.
torch / qwen_tts are imported lazily so the chat app still starts if the voice stack is broken.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import shutil
import time
from dataclasses import asdict
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
import soundfile as sf

from ..config import OUTPUTS_DIR, SPEECH_DIR, TTS_MODELS_DIR, VOICES_DIR
from . import gpu

SR = 24000
MODEL_PATHS = {
    "design": TTS_MODELS_DIR / "Qwen3-TTS-12Hz-1.7B-VoiceDesign",
    "base": TTS_MODELS_DIR / "Qwen3-TTS-12Hz-1.7B-Base",          # High quality speaking voice
    "base_small": TTS_MODELS_DIR / "Qwen3-TTS-12Hz-0.6B-Base",    # Fast mode speaking voice
}
# VRAM a model needs on the GPU including generation headroom (GB). Measured on an RTX 3080 Ti with
# faster-qwen3-tts (CUDA graphs): 1.7B peaks at 4.8 GB, 0.6B at 2.8 GB.
NEED_GB = {"design": 5.6, "base": 5.6, "base_small": 3.3}
STREAM_CHUNK = 10   # codec frames per streamed chunk (12 Hz -> ~0.83 s of audio)
DESKTOP_RESERVE_GB = 1.6   # Windows desktop, browser and other apps' share of the card
MAX_CHUNK_CHARS = 250
REF_MIN_S, REF_WARN_S, REF_MAX_S = 2.0, 20.0, 40.0

Progress = Optional[Callable[[float, str], None]]


def available() -> Tuple[bool, str]:
    try:
        import torch  # noqa: F401
        import qwen_tts  # noqa: F401
    except Exception as e:
        return False, f"Voice features unavailable: {e}"
    if not MODEL_PATHS["base"].exists():
        return False, "Voice models not found in models/tts. Run setup.bat."
    return True, ""


def speak_kind(quality: str) -> str:
    return "base_small" if quality == "fast" and MODEL_PATHS["base_small"].exists() else "base"


# ----------------------------------------------------------------------------- languages
def languages() -> List[str]:
    try:
        cfg = json.loads((MODEL_PATHS["base"] / "config.json").read_text(encoding="utf-8"))

        def find(o):
            if isinstance(o, dict):
                if "codec_language_id" in o:
                    return o["codec_language_id"]
                for v in o.values():
                    r = find(v)
                    if r:
                        return r
            return None

        langs = sorted(k for k in (find(cfg) or {}) if "dialect" not in k)
    except Exception:
        langs = ["chinese", "english", "french", "german", "italian", "japanese",
                 "korean", "portuguese", "russian", "spanish"]
    return ["auto"] + langs


# ----------------------------------------------------------------------------- models (GPU / parked in RAM)
_models: Dict[str, object] = {}
_where: Dict[str, str] = {}   # kind -> "cuda" | "cpu"


def _move(m, device: str) -> None:
    import torch
    dev = torch.device(device)
    m.model.to(dev)
    st = getattr(m.model, "speech_tokenizer", None)   # a wrapper object, not a registered submodule
    if st is not None and getattr(st, "model", None) is not None:
        st.model.to(dev)
        st.device = dev
    m.device = dev


def _park(kind: str) -> None:
    """Move a voice model's weights to system RAM and drop its CUDA graphs (they hold GPU buffers).
    Coming back costs ~2-3 s (move + graph re-capture) instead of a full reload from disk."""
    import torch
    if _where.get(kind) == "cuda":
        fq = _models[kind]
        fq.predictor_graph = fq.talker_graph = None
        fq._warmed_up = False
        _move(fq.model, "cpu")
        _where[kind] = "cpu"
        torch.cuda.empty_cache()


def _build_graphs(fq) -> None:
    """Re-create faster-qwen3-tts's CUDA graphs for weights that are (back) on the GPU (as from_pretrained does)."""
    import torch
    from faster_qwen3_tts.predictor_graph import PredictorGraph
    from faster_qwen3_tts.talker_graph import TalkerGraph
    talker = fq.model.model.talker
    tcfg = fq.model.model.config.talker_config
    fq.predictor_graph = PredictorGraph(talker.code_predictor, talker.code_predictor.model.config, tcfg.hidden_size,
                                        device="cuda", dtype=torch.bfloat16, do_sample=True, top_k=50, temperature=0.9)
    fq.talker_graph = TalkerGraph(talker.model, tcfg, device="cuda", dtype=torch.bfloat16, max_seq_len=fq.max_seq_len)
    fq._warmed_up = False
    fq.warmup()


def make_room_for_chat(quality: str) -> None:
    """Before a chat model runs: park voice models that won't fit next to it.
    Fast mode keeps the small speaking voice on the GPU (that's the point of Fast mode)."""
    keep = {"base_small"} if quality == "fast" else set()
    for kind in list(_models):
        if kind not in keep:
            _park(kind)


def get_model(kind: str):
    """Return the model on the GPU, freeing VRAM first if needed (other voice models, then Ollama)."""
    import torch
    if _where.get(kind) == "cuda":
        return _models[kind]
    # Budget from what is actually resident (torch's "free memory" can't be trusted on Windows when Ollama
    # holds VRAM: it led to both models sharing the card and spilling into system RAM, 10x slower).
    budget = gpu.vram_total_gb() - DESKTOP_RESERVE_GB
    for k in list(_models):
        if k != kind and _where.get(k) == "cuda":
            _park(k)          # only one voice model on the GPU at a time
    if gpu.ollama_vram_gb() + NEED_GB[kind] > budget:
        gpu.unload_ollama()
        torch.cuda.empty_cache()
    if kind in _models:
        _move(_models[kind].model, "cuda")
        _build_graphs(_models[kind])
    else:
        from faster_qwen3_tts import FasterQwen3TTS
        fq = FasterQwen3TTS.from_pretrained(str(MODEL_PATHS[kind]), local_files_only=True)
        fq.warmup()
        _models[kind] = fq
    _where[kind] = "cuda"
    return _models[kind]


def warm(kind: str) -> None:
    get_model(kind)


def status() -> dict:
    return {"models": dict(_where), "gpu_busy": gpu.busy_with(), "vram_free_gb": round(gpu.vram_free_gb(), 2)}


# ----------------------------------------------------------------------------- helpers
def _stamp() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


def _unique(base: Path) -> Path:
    """`base` (no extension) not yet used as a .wav, .json or folder: two jobs in the same second never collide."""
    cand, n = base, 2
    while any(p.exists() for p in (cand.with_suffix(".wav"), cand.with_suffix(".json"), cand)):
        cand = base.with_name(f"{base.name}_{n}")
        n += 1
    return cand


def _slug(text: str, n: int = 30) -> str:
    s = re.sub(r"[^\w\- ]+", "", text, flags=re.UNICODE).strip().replace(" ", "_")
    return (s[:n] or "audio").strip("_")


def to_mono_float(wav) -> np.ndarray:
    x = np.asarray(wav)
    if np.issubdtype(x.dtype, np.integer):
        x = x.astype(np.float32) / max(abs(np.iinfo(x.dtype).min), np.iinfo(x.dtype).max)
    x = x.astype(np.float32)
    if x.ndim > 1:
        x = x.mean(axis=-1 if x.shape[-1] <= 8 else 0)
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak > 1.0:
        x = x / peak
    return x


def _weight(text: str) -> float:
    cjk = len(re.findall(r"[぀-ヿ㐀-鿿가-힯]", text))
    return cjk * 3 + (len(text) - cjk)


def _max_tokens(text: str) -> int:
    return int((_weight(text) * 0.2 + 6) * 12)   # 12 Hz codec; ~0.2 s per Latin char + 6 s slack


def _looks_wrong(text: str, n_samples: int, sr: int) -> bool:
    dur = n_samples / sr
    return dur < 0.25 or dur > _weight(text) * 0.2 + 5


# ----------------------------------------------------------------------------- voice library
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def safe_name(name: str) -> str:
    n = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", (name or "")).strip()
    n = re.sub(r"\s+", " ", n).strip(" .")[:40].strip(" .")
    if not n or n in (".", "..") or n.lower() in _RESERVED:
        raise ValueError("Please give the voice a name (letters/numbers; no \\ / : * ? \" < > |).")
    return n


def _voice_dir(name: str) -> Path:
    p = (VOICES_DIR / safe_name(name)).resolve()
    if p.parent != VOICES_DIR.resolve():
        raise ValueError("Invalid voice name.")
    return p


def list_voices() -> List[str]:
    return sorted((p.name for p in VOICES_DIR.iterdir() if (p / "voice.json").exists()), key=str.lower)


def voice_exists(name: str) -> bool:
    try:
        return (_voice_dir(name) / "voice.json").exists()
    except ValueError:
        return False


def voice_info(name: str) -> dict:
    d = _voice_dir(name)
    return json.loads((d / "voice.json").read_text(encoding="utf-8"))


def voice_reference_path(name: str) -> Path:
    return _voice_dir(name) / "reference.wav"


_prompt_cache: Dict[Tuple[str, str], list] = {}


def _qwen_version() -> str:
    try:
        from importlib.metadata import version
        return version("qwen-tts")
    except Exception:
        return "?"


def _load_prompt(name: str, kind: str):
    """Voice-clone prompt for `name` on model `kind`. Cached in memory and in voices/<name>/prompt_<kind>.pt
    (a rebuildable cache; reference.wav + voice.json are the source of truth)."""
    import torch
    from qwen_tts.inference.qwen3_tts_model import VoiceClonePromptItem

    key = (name, kind)
    if key in _prompt_cache:
        return _prompt_cache[key]
    pt = _voice_dir(name) / f"prompt_{kind}_v2.pt"
    items = None
    if pt.exists():
        try:
            payload = torch.load(pt, map_location="cpu", weights_only=True)
            if payload.get("qwen_tts_version") == _qwen_version():
                items = []
                for d in payload["items"]:
                    rc = d.get("ref_code")
                    items.append(VoiceClonePromptItem(
                        ref_code=None if rc is None else torch.as_tensor(rc),
                        ref_spk_embedding=torch.as_tensor(d["ref_spk_embedding"]),
                        x_vector_only_mode=bool(d["x_vector_only_mode"]),
                        icl_mode=bool(d["icl_mode"]),
                        ref_text=d.get("ref_text"),
                    ))
        except Exception:
            items = None
    if items is None:
        info = voice_info(name)
        wav, sr = sf.read(str(voice_reference_path(name)), dtype="float32")
        xvec = bool(info.get("x_vector_only", False))
        # 0.5 s of silence after the reference stops its last sound bleeding into the new speech
        # (the same fix faster-qwen3-tts applies when it builds a prompt itself)
        wav = np.concatenate([to_mono_float(wav), np.zeros(int(sr * 0.5), dtype=np.float32)])
        items = get_model(kind).model.create_voice_clone_prompt(
            ref_audio=(wav, int(sr)),
            ref_text=None if xvec else info["ref_text"],
            x_vector_only_mode=xvec,
        )
        try:
            torch.save({"qwen_tts_version": _qwen_version(), "items": [asdict(it) for it in items]}, pt)
        except Exception:
            pass
    _prompt_cache[key] = items
    return items


def save_voice(name: str, wav, sr: int, ref_text: str, *, description: str = "", language: str = "auto",
               source: str = "design", x_vector_only: bool = False, overwrite: bool = False,
               build_for: str = "base") -> str:
    name = safe_name(name)
    wav = to_mono_float(wav)
    dur = len(wav) / sr
    if dur < REF_MIN_S:
        raise ValueError(f"The clip is too short ({dur:.1f} s). Use at least {REF_MIN_S:.0f} seconds.")
    if dur > REF_MAX_S:
        raise ValueError(f"The clip is too long ({dur:.0f} s). Keep it under {REF_WARN_S:.0f} seconds.")
    if not x_vector_only and not (ref_text or "").strip():
        raise ValueError("Type exactly what is said in the clip (or tick 'I don't have the transcript').")
    d = _voice_dir(name)
    if d.exists() and not overwrite:
        raise ValueError(f"A voice called '{name}' already exists. Pick another name or choose Replace.")
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    sf.write(str(d / "reference.wav"), wav, sr)
    info = {
        "name": name, "ref_text": (ref_text or "").strip(), "description": (description or "").strip(),
        "language": language or "auto", "source": source, "x_vector_only": bool(x_vector_only),
        "created": _dt.datetime.now().isoformat(timespec="seconds"), "ref_seconds": round(dur, 2),
    }
    (d / "voice.json").write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    for k in list(_prompt_cache):
        if k[0] == name:
            _prompt_cache.pop(k)
    _load_prompt(name, build_for)   # build now so problems show up immediately
    msg = f"Saved voice '{name}' ({dur:.1f} s)."
    if dur > REF_WARN_S:
        msg += f" Tip: clips over {REF_WARN_S:.0f} s make every line slower; 10-15 s is ideal."
    return msg


def delete_voice(name: str) -> str:
    d = _voice_dir(name)
    if not (d / "voice.json").exists():
        raise ValueError(f"No voice called '{name}'.")
    shutil.rmtree(d)
    for k in list(_prompt_cache):
        if k[0] == d.name:
            _prompt_cache.pop(k)
    return f"Deleted voice '{d.name}'."


# ----------------------------------------------------------------------------- voice design
def design_preview(description: str, text: str, language: str = "auto") -> Tuple[Path, float]:
    if not (description or "").strip():
        raise ValueError("Describe the voice first.")
    if not (text or "").strip():
        raise ValueError("Type a sample sentence for the voice to say.")
    model = get_model("design")
    wavs, sr = model.generate_voice_design(text=text.strip(), instruct=description.strip(),
                                           language=language or "auto", max_new_tokens=_max_tokens(text))
    (OUTPUTS_DIR / "designs").mkdir(parents=True, exist_ok=True)
    out = _unique(OUTPUTS_DIR / "designs" / f"{_stamp()}_{_slug(description)}").with_suffix(".wav")
    sf.write(str(out), wavs[0], sr)
    meta = {"description": description.strip(), "text": text.strip(), "language": language or "auto"}
    out.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return out, len(wavs[0]) / sr


# ----------------------------------------------------------------------------- text handling
_STAGE = re.compile(r"\[[^\]]*\]|\*[^*\n]+\*")
_LEAD_PAREN = re.compile(r"^\s*\([^)]*\)\s*")
_SENT = re.compile(r"(?<=[.!?…。！？])[\"'”’)\]]*\s+")


def clean(text: str) -> str:
    """For scripts/conversations: drop stage directions the model would read aloud."""
    text = _STAGE.sub(" ", text)
    text = _LEAD_PAREN.sub("", text)
    return re.sub(r"[ \t]+", " ", text).strip()


_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]+")


def speech_text(markdown: str) -> str:
    """Chat reply (markdown) -> what should be spoken. Keeps emphasised words, skips code, links' URLs, emoji."""
    t = re.sub(r"```.*?(```|$)", " ", markdown, flags=re.S)            # code blocks
    t = re.sub(r"`[^`\n]*`", " ", t)                                     # inline code
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)                          # images
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)                       # links -> their text
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"(\*\*|__)(.+?)\1", r"\2", t)                            # bold
    t = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)\*(?!\w)", r"\1", t)        # *italic* / *action*
    t = re.sub(r"(?<!\w)_(?!\s)([^_\n]+?)_(?!\w)", r"\1", t)
    t = re.sub(r"~~(.+?)~~", r"\1", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)                  # headings
    t = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", t, flags=re.M)           # list bullets
    t = re.sub(r"^\s*>\s?", "", t, flags=re.M)                           # quotes
    t = re.sub(r"\[[^\]]*\]", " ", t)                                    # [stage directions]
    t = _EMOJI.sub(" ", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _split_long(sentence: str, limit: int) -> List[str]:
    if len(sentence) <= limit:
        return [sentence]
    parts, cur = [], ""
    for piece in re.split(r"(?<=[,;:，；：])\s*", sentence):
        if len(piece) > limit:
            words, piece_parts, c = piece.split(), [], ""
            for w in words:
                if c and len(c) + 1 + len(w) > limit:
                    piece_parts.append(c); c = w
                else:
                    c = f"{c} {w}".strip()
            if c:
                piece_parts.append(c)
            if cur:
                parts.append(cur); cur = ""
            parts.extend(piece_parts[:-1]); cur = piece_parts[-1] if piece_parts else ""
        elif cur and len(cur) + 1 + len(piece) > limit:
            parts.append(cur); cur = piece
        else:
            cur = f"{cur} {piece}".strip()
    if cur:
        parts.append(cur)
    return parts


def split_text(text: str, limit: int = MAX_CHUNK_CHARS, first_limit: Optional[int] = None,
               do_clean: bool = True) -> List[Tuple[str, bool]]:
    """Split into chunks <= limit chars at sentence boundaries -> [(chunk, ends_paragraph)].
    first_limit: make the very first chunk short so speech can start sooner."""
    out: List[Tuple[str, bool]] = []
    paragraphs = [p for p in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if p.strip()]
    for para in paragraphs:
        para = " ".join(para.split("\n"))
        para = clean(para) if do_clean else re.sub(r"\s+", " ", para).strip()
        if not para:
            continue
        sentences = [s for s in _SENT.split(para) if s.strip()]
        chunks, cur = [], ""
        for s in sentences:
            for piece in _split_long(s.strip(), limit):
                lim = first_limit if (first_limit and not out and not chunks) else limit
                if cur and len(cur) + 1 + len(piece) > lim:
                    chunks.append(cur); cur = piece
                else:
                    cur = f"{cur} {piece}".strip()
        if cur:
            chunks.append(cur)
        out.extend((c, i == len(chunks) - 1) for i, c in enumerate(chunks))
    return out


_LABEL = re.compile(r"^\s*([^\W\d_][\w .'\-]{0,29}?)\s*:\s*(.*)$", re.UNICODE)


def detect_speakers(script: str) -> List[str]:
    seen: Dict[str, str] = {}
    for line in script.splitlines():
        m = _LABEL.match(line)
        if m and len(m.group(1).split()) <= 3:
            seen.setdefault(m.group(1).strip().lower(), m.group(1).strip())
    return list(seen.values())


def parse_conversation(script: str, cast: Dict[str, str]) -> List[Tuple[str, str]]:
    cast_l = {k.strip().lower(): v for k, v in cast.items() if k.strip()}
    turns: List[List[str]] = []
    for n, raw in enumerate(script.replace("\r\n", "\n").split("\n"), 1):
        if not raw.strip():
            continue
        m = _LABEL.match(raw)
        if m and m.group(1).strip().lower() in cast_l:
            turns.append([cast_l[m.group(1).strip().lower()], m.group(2)])
        elif turns:
            turns[-1][1] += " " + raw.strip()
        else:
            raise ValueError(f"Line {n} doesn't start with a character name from the cast: {raw.strip()[:60]!r}")
    out = [(v, clean(t)) for v, t in turns]
    return [(v, t) for v, t in out if t]


# ----------------------------------------------------------------------------- generation
def _generate_items(items: List[Tuple[str, str, str]], kind: str, job_dir: Optional[Path],
                    progress: Progress = None, batch: int = 4,
                    on_piece: Optional[Callable[[int, np.ndarray], None]] = None,
                    cancel: Optional[Callable[[], bool]] = None,
                    in_order: bool = False) -> List[Optional[np.ndarray]]:
    """items: [(voice_name, text, language)] -> float32 wavs (24 kHz), in order. Pieces are written to job_dir as
    they finish. Uses faster-qwen3-tts (CUDA graphs): one piece at a time is already >2x real time, so the old
    batching is gone (`batch` / `in_order` are kept for callers)."""
    prompts = {v: _load_prompt(v, kind) for v in {v for v, _, _ in items}}
    fq = get_model(kind)   # after the prompts: building one may have loaded another model
    refs = {v: ("" if voice_info(v).get("x_vector_only") else voice_info(v).get("ref_text", "")) for v in prompts}
    results: List[Optional[np.ndarray]] = [None] * len(items)

    def run(i: int) -> np.ndarray:
        voice, text, lang = items[i]
        wavs, _sr = fq.generate_voice_clone(text=text, language=lang or "auto", ref_text=refs[voice],
                                            voice_clone_prompt=[prompts[voice][0]],
                                            max_new_tokens=_max_tokens(text))
        return np.asarray(wavs[0], dtype=np.float32).reshape(-1)

    for n, i in enumerate(range(len(items))):
        if cancel and cancel():
            break
        w = run(i)
        if _looks_wrong(items[i][1], len(w), SR):
            w = run(i)
        results[i] = w
        if job_dir is not None:
            sf.write(str(job_dir / f"part_{i + 1:03d}.wav"), w, SR)
        if on_piece:
            on_piece(i, w)
        if progress:
            progress((n + 1) / len(items), f"Generated {n + 1} of {len(items)} pieces")
    return results


def stream_piece(voice: str, text: str, kind: str, on_chunk: Callable[[np.ndarray], None],
                 cancel: Optional[Callable[[], bool]] = None, language: Optional[str] = None) -> float:
    """Speak one piece of text, calling on_chunk(float32 audio) every ~0.8 s of audio as it is generated.
    Returns the seconds of audio produced."""
    prompt = _load_prompt(voice, kind)
    fq = get_model(kind)
    info = voice_info(voice)
    ref_text = "" if info.get("x_vector_only") else info.get("ref_text", "")
    total = 0
    for audio, _sr, _timing in fq.generate_voice_clone_streaming(
            text=text, language=language or info.get("language", "auto") or "auto", ref_text=ref_text,
            voice_clone_prompt=[prompt[0]], chunk_size=STREAM_CHUNK, max_new_tokens=_max_tokens(text)):
        a = np.asarray(audio, dtype=np.float32).reshape(-1)
        if a.size:
            total += a.size
            on_chunk(a)
        if cancel and cancel():
            break
    return total / SR


def _fade(w: np.ndarray, ms: float = 8) -> np.ndarray:
    n = min(int(SR * ms / 1000), len(w) // 2)
    if n > 0:
        w = w.copy()
        ramp = np.linspace(0, 1, n, dtype=np.float32)
        w[:n] *= ramp
        w[-n:] *= ramp[::-1]
    return w


def _stitch(pieces: List[np.ndarray], gaps_s: List[float]) -> np.ndarray:
    out = []
    for w, g in zip(pieces, gaps_s):
        out.append(_fade(w))
        if g > 0:
            out.append(np.zeros(int(SR * g), dtype=np.float32))
    return np.concatenate(out) if out else np.zeros(0, dtype=np.float32)


def read_script(voice: str, text: str, language: Optional[str], kind: str = "base", sentence_pause: float = 0.25,
                paragraph_pause: float = 0.7, progress: Progress = None) -> Tuple[Path, str]:
    if not voice_exists(voice):
        raise ValueError("Pick a voice first (design or record one in Voices).")
    chunks = split_text(text or "")
    if not chunks:
        raise ValueError("Paste some text to read.")
    lang = language or voice_info(voice).get("language", "auto")
    (OUTPUTS_DIR / "scripts").mkdir(parents=True, exist_ok=True)
    job = _unique(OUTPUTS_DIR / "scripts" / f"{_stamp()}_{_slug(voice)}")
    job.mkdir()
    (job / "script.txt").write_text(text, encoding="utf-8")
    t = time.time()
    wavs = _generate_items([(voice, c, lang) for c, _ in chunks], kind, job, progress)
    gaps = [paragraph_pause if end_p else sentence_pause for _, end_p in chunks]
    gaps[-1] = 0
    final = _stitch(wavs, gaps)
    out = job.with_suffix(".wav")
    sf.write(str(out), final, SR)
    return out, f"{len(final) / SR:.0f} s of audio from {len(chunks)} pieces in {time.time() - t:.0f} s"


def conversation(script: str, cast: Dict[str, str], language: str = "auto", kind: str = "base",
                 line_pause: float = 0.45, progress: Progress = None,
                 not_characters: Optional[List[str]] = None) -> Tuple[Path, str]:
    voices = set(list_voices())
    cast = {k: v for k, v in cast.items() if (k or "").strip()}
    if not cast:
        raise ValueError("Click 'Find characters' first, then pick a voice for each one.")
    missing = [k for k, v in cast.items() if v not in voices]
    if missing:
        raise ValueError("Pick a voice for: " + ", ".join(missing))
    known = {k.strip().lower() for k in cast} | {n.strip().lower() for n in (not_characters or [])}
    new = [n for n in detect_speakers(script or "") if n.lower() not in known]
    if new:
        raise ValueError(f"New name(s) in the script that aren't in the cast: {', '.join(new)}. "
                         "Click 'Find characters' again.")
    turns = parse_conversation(script or "", cast)
    if not turns:
        raise ValueError("Write the conversation as lines like  Mia: Hello there!")
    items, gaps = [], []
    for voice, line in turns:
        pieces = split_text(line)
        for j, (c, _) in enumerate(pieces):
            items.append((voice, c, language or "auto"))
            gaps.append(line_pause if j == len(pieces) - 1 else 0.2)
    gaps[-1] = 0
    (OUTPUTS_DIR / "conversations").mkdir(parents=True, exist_ok=True)
    job = _unique(OUTPUTS_DIR / "conversations" / f"{_stamp()}_{_slug('_'.join(dict.fromkeys(cast.values())))}")
    job.mkdir()
    (job / "script.txt").write_text(script, encoding="utf-8")
    (job / "cast.json").write_text(json.dumps(cast, indent=2, ensure_ascii=False), encoding="utf-8")
    t = time.time()
    wavs = _generate_items(items, kind, job, progress)
    final = _stitch(wavs, gaps)
    out = job.with_suffix(".wav")
    sf.write(str(out), final, SR)
    nv = len(set(v for v, _ in turns))
    return out, (f"{len(turns)} lines, {nv} voice{'s' if nv != 1 else ''}, "
                 f"{len(final) / SR:.0f} s of audio in {time.time() - t:.0f} s")


# ----------------------------------------------------------------------------- chat speech
def speech_key(voice: str, kind: str, text: str) -> str:
    ref = voice_reference_path(voice)
    stamp = ref.stat().st_mtime if ref.exists() else 0
    return hashlib.sha1(f"{voice}|{kind}|{stamp}|{text}".encode("utf-8")).hexdigest()[:20]


def cached_speech(key: str) -> List[Path]:
    d = SPEECH_DIR / key
    if not (d / "done").exists():
        return []
    return sorted(d.glob("part_*.wav"))


def speak(voice: str, markdown: str, kind: str, on_piece: Callable[[int, Path], None],
          cancel: Optional[Callable[[], bool]] = None) -> str:
    """Speak a chat reply. Calls on_piece(index, wav_path) as each piece is ready (in order). Returns the cache key."""
    text = speech_text(markdown)
    key = speech_key(voice, kind, text)
    cached = cached_speech(key)
    if cached:
        for i, p in enumerate(cached):
            on_piece(i, p)
        return key
    chunks = [c for c, _ in split_text(text, limit=200, first_limit=90, do_clean=False)]
    if not chunks:
        return key
    d = SPEECH_DIR / key
    d.mkdir(parents=True, exist_ok=True)
    lang = voice_info(voice).get("language", "auto")
    items = [(voice, c, lang) for c in chunks]

    def piece(i, w):
        p = d / f"part_{i + 1:03d}.wav"
        sf.write(str(p), _fade(w), SR)
        on_piece(i, p)

    # first chunk alone (short) so playback starts quickly, then the rest two at a time, in order
    _generate_items(items[:1], kind, None, on_piece=piece, cancel=cancel, batch=1, in_order=True)
    if len(items) > 1:
        _generate_items(items[1:], kind, None, cancel=cancel, batch=2, in_order=True,
                        on_piece=lambda i, w: piece(i + 1, w))
    if not (cancel and cancel()):
        (d / "done").write_text("ok")
    return key
