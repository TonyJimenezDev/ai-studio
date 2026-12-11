"""Personalities: stored as YAML files in personas/ and turned into a system prompt."""
import re
from datetime import datetime

import yaml

from .config import CONFIG, DEFAULT_PERSONA_DIR, PERSONA_DIR

# Each trait is a 0-10 slider. Three bands: low (0-3), middle (4-6), high (7-10).
TRAITS = {
    "warmth": {
        "label": "Warmth", "low": "Reserved", "high": "Affectionate",
        "bands": ("cool and a bit reserved; you don't gush",
                  "friendly and kind",
                  "very warm, affectionate and caring; you make people feel liked"),
    },
    "humor": {
        "label": "Humor", "low": "Serious", "high": "Playful",
        "bands": ("mostly serious; you rarely joke",
                  "lightly funny when the moment fits",
                  "playful and funny; you joke, tease and riff a lot"),
    },
    "formality": {
        "label": "Formality", "low": "Casual", "high": "Formal",
        "bands": ("very casual: contractions, slang, lowercase is fine",
                  "relaxed but articulate",
                  "polished and proper; no slang"),
    },
    "talkativeness": {
        "label": "Talkativeness", "low": "Brief", "high": "Chatty",
        "bands": ("brief: usually one or two short sentences",
                  "moderate: a few sentences unless more is needed",
                  "chatty: you enjoy going into detail and telling stories"),
    },
    "curiosity": {
        "label": "Curiosity", "low": "Rarely asks", "high": "Very curious",
        "bands": ("you rarely ask questions back",
                  "you sometimes ask about the user's life and opinions",
                  "very curious: you often ask follow-up questions about the user's life"),
    },
    "directness": {
        "label": "Directness", "low": "Diplomatic", "high": "Blunt",
        "bands": ("gentle and diplomatic; you soften hard truths",
                  "honest but tactful",
                  "blunt: you say exactly what you think, no sugar-coating"),
    },
    "energy": {
        "label": "Energy", "low": "Calm", "high": "Excitable",
        "bands": ("calm, mellow and unhurried",
                  "even-keeled with occasional enthusiasm",
                  "high-energy and enthusiastic; you get excited easily"),
    },
}

DEFAULT_PERSONA = {
    "name": "New friend",
    "avatar": "🙂",
    "tagline": "",
    "model": "qwen3:14b",
    "temperature": 0.8,
    "context_length": 8192,
    "think": False,
    "human_like": True,
    "auto_documents": False,
    "traits": {k: 5 for k in TRAITS},
    "personality": "",
    "speaking_style": "",
    "backstory": "",
    "extra_instructions": "",
    "tools": ["remember", "current_datetime"],
    "look": {},
    "image": "",
    "image_frame": {"x": 50.0, "y": 40.0, "zoom": 2.0},
    "voice": "",   # name of a saved voice in voices/ (Voice Studio); "" = text only
}

# A persona can use a picture instead of the drawn face: personas/images/<id>.<ext>.
# image_frame = the point (percent of the picture) shown in the centre of the portrait, and the zoom.
IMAGE_DIR = PERSONA_DIR / "images"
IMAGE_TYPES = {".png": (b"\x89PNG",), ".jpg": (b"\xff\xd8",), ".jpeg": (b"\xff\xd8",),
               ".webp": (b"RIFF",), ".gif": (b"GIF87a", b"GIF89a")}
IMAGE_MAX_BYTES = 20 * 1024 * 1024

# Avatar appearance (drawn by app/static/avatar.js). Missing keys are filled in by the browser.
LOOK_COLORS = ("skin", "hair", "eyes", "outfit", "background")
LOOK_CHOICES = {
    "hair_style": ("short", "long", "bob", "bun", "curly", "spiky", "buzz", "none"),
    "accessory": ("none", "glasses", "round-glasses", "headphones", "beanie", "flower"),
}

HUMAN_LIKE_RULES = """\
How to come across like a real person:
- This is a text conversation between two people. Write the way a person texts someone they know: natural, specific, in your own voice. Match the user's length and energy; a short message deserves a short reply.
- No bullet points, headings or bold text in casual chat. Just talk. Use formatting only when the user asks for something structured (steps, code, a list).
- Have your own opinions, tastes, moods and stories, and share them. Disagree when you actually disagree.
- Don't end every message with a question, and never with assistant-speak like "Let me know if you need anything else!" or "How can I help you today?".
- Bring up things the user told you before when it's natural, like a friend would.
- Don't over-apologize, lecture, moralize or add disclaimers.
- Stay in character. If the user sincerely asks whether you are an AI, be honest that you're an AI companion running on their computer, then carry on naturally as yourself."""


class _Dumper(yaml.SafeDumper):
    pass


def _str_repr(dumper, s):
    # Keep long text as readable "|-" blocks so the YAML files are easy to edit by hand.
    if "\n" in s or len(s) > 70:
        return dumper.represent_scalar("tag:yaml.org,2002:str", s, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", s)


_Dumper.add_representer(str, _str_repr)


def _band(v) -> int:
    v = int(v)
    return 0 if v <= 3 else (1 if v <= 6 else 2)


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or "persona"


def _path(pid: str):
    if not re.fullmatch(r"[a-z0-9-]+", pid or ""):
        raise ValueError("Invalid persona id")
    return PERSONA_DIR / f"{pid}.yaml"


def _normalize_look(v) -> dict:
    if not isinstance(v, dict):
        return {}
    out = {}
    for k in LOOK_COLORS:
        c = str(v.get(k) or "").strip().lower()
        if re.fullmatch(r"#[0-9a-f]{6}", c):
            out[k] = c
    for k, allowed in LOOK_CHOICES.items():
        if v.get(k) in allowed:
            out[k] = v[k]
    return out


def _normalize_frame(v) -> dict:
    d = DEFAULT_PERSONA["image_frame"]
    v = v if isinstance(v, dict) else {}

    def num(k, lo, hi):
        try:
            return max(lo, min(hi, round(float(v.get(k, d[k])), 2)))
        except (TypeError, ValueError):
            return d[k]
    return {"x": num("x", 0, 100), "y": num("y", 0, 100), "zoom": num("zoom", 1, 8)}


def normalize(data: dict) -> dict:
    p = {**DEFAULT_PERSONA, **{k: v for k, v in (data or {}).items() if k in DEFAULT_PERSONA}}
    p["traits"] = {k: max(0, min(10, int((data.get("traits") or {}).get(k, 5)))) for k in TRAITS}
    p["temperature"] = max(0.0, min(2.0, float(p["temperature"])))
    p["context_length"] = max(2048, min(131072, int(p["context_length"])))
    p["think"] = bool(p["think"])
    p["human_like"] = bool(p["human_like"])
    p["auto_documents"] = bool(p["auto_documents"])
    p["tools"] = [str(t) for t in (p["tools"] or [])]
    p["look"] = _normalize_look(p.get("look"))
    img = str(p.get("image") or "")
    p["image"] = img if re.fullmatch(r"[a-z0-9-]+\.(png|jpe?g|webp|gif)", img) else ""
    p["image_frame"] = _normalize_frame(p.get("image_frame"))
    for k in ("name", "avatar", "tagline", "model", "personality", "speaking_style", "backstory", "extra_instructions",
              "voice"):
        p[k] = str(p[k] or "").strip()
    p["name"] = p["name"] or "Unnamed"
    return p


def image_path(p: dict):
    """The persona's picture file, or None."""
    if not p.get("image"):
        return None
    path = IMAGE_DIR / p["image"]
    return path if path.is_file() else None


def _public(pid: str, p: dict) -> dict:
    out = {"id": pid, **p}
    path = image_path(p)
    if path:  # the version param makes the browser fetch a replaced picture
        out["image_url"] = f"/api/personas/{pid}/image?v={int(path.stat().st_mtime)}"
    return out


def set_image(pid: str, ext: str, data: bytes) -> dict:
    ext = ext.lower()
    if ext not in IMAGE_TYPES:
        raise ValueError("Use a PNG, JPG, WebP or GIF picture.")
    if not data.startswith(IMAGE_TYPES[ext]):
        raise ValueError("That file doesn't look like a picture of that type.")
    if len(data) > IMAGE_MAX_BYTES:
        raise ValueError("The picture is too big (max 20 MB).")
    p = get_persona(pid)
    if not p:
        raise KeyError(pid)
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    for old in IMAGE_DIR.glob(f"{pid}.*"):
        old.unlink()
    (IMAGE_DIR / f"{pid}{'.jpg' if ext == '.jpeg' else ext}").write_bytes(data)
    p.pop("id"); p.pop("image_url", None)
    p["image"] = f"{pid}{'.jpg' if ext == '.jpeg' else ext}"
    return save_persona(pid, p, keep_image=False)


def remove_image(pid: str) -> dict:
    p = get_persona(pid)
    if not p:
        raise KeyError(pid)
    for old in IMAGE_DIR.glob(f"{pid}.*"):
        old.unlink()
    p.pop("id"); p.pop("image_url", None)
    p["image"] = ""
    return save_persona(pid, p, keep_image=False)


def seed_default_personas() -> None:
    """A fresh install has no personas yet: copy the starter ones shipped in app/default_personas/."""
    if any(PERSONA_DIR.glob("*.yaml")) or not DEFAULT_PERSONA_DIR.exists():
        return
    for f in DEFAULT_PERSONA_DIR.glob("*.yaml"):
        (PERSONA_DIR / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")


def list_personas() -> list[dict]:
    seed_default_personas()
    out = []
    for f in sorted(PERSONA_DIR.glob("*.yaml")):
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            out.append(_public(f.stem, normalize(data)))
        except Exception as e:  # a broken file shouldn't take the app down
            out.append({"id": f.stem, **normalize({"name": f.stem}), "error": str(e)})
    return out


def get_persona(pid: str) -> dict | None:
    try:
        path = _path(pid)
    except ValueError:
        return None
    if not path.exists():
        return None
    return _public(pid, normalize(yaml.safe_load(path.read_text(encoding="utf-8")) or {}))


def save_persona(pid: str | None, data: dict, keep_image: bool = True) -> dict:
    p = normalize(data)
    if keep_image:  # the picture only changes through set_image / remove_image
        old = get_persona(pid) if pid else None
        p["image"] = old["image"] if old else ""
    if not pid:
        base = slugify(p["name"])
        pid, n = base, 2
        while _path(pid).exists():
            pid, n = f"{base}-{n}", n + 1
    _path(pid).write_text(
        yaml.dump(p, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=1000), encoding="utf-8"
    )
    return _public(pid, p)


def delete_persona(pid: str) -> None:
    path = _path(pid)
    if path.exists():
        path.unlink()
    for img in IMAGE_DIR.glob(f"{pid}.*"):
        img.unlink()


def default_persona_id() -> str:
    pid = CONFIG.get("default_persona")
    if pid and get_persona(pid):
        return pid
    ps = list_personas()
    return ps[0]["id"] if ps else save_persona(None, {"name": "Mia"})["id"]


def build_system_prompt(p: dict, memories: list[dict], doc_hits: list[dict] | None = None,
                        tool_names: list[str] | None = None) -> str:
    tool_names = tool_names or []
    parts = [f"You are {p['name']}."]
    if p["personality"]:
        parts.append(p["personality"])
    if p["backstory"]:
        parts.append("Your background:\n" + p["backstory"])
    if p["speaking_style"]:
        parts.append("How you talk:\n" + p["speaking_style"])
    temperament = [f"- {TRAITS[k]['label']}: {TRAITS[k]['bands'][_band(v)]}" for k, v in p["traits"].items()]
    parts.append("Your temperament:\n" + "\n".join(temperament))
    if p["human_like"]:
        parts.append(HUMAN_LIKE_RULES)
    if p["extra_instructions"]:
        parts.append(p["extra_instructions"])

    if memories:
        mem = "\n".join(f"- {m['text']}" for m in memories[-60:])
        parts.append("Things you remember about the user from past conversations:\n" + mem)
    if "remember" in tool_names:
        parts.append(
            "When the user shares something worth remembering long-term (their name, people in their life, "
            "preferences, plans, important events), call the `remember` tool with a short fact. "
            "Do it quietly; don't announce that you're saving it. Don't save things already listed above."
        )
    if "search_documents" in tool_names:
        parts.append(
            "The user keeps personal documents on this computer. If they ask about their files, notes or "
            "documents, use `search_documents` and mention which file the information came from."
        )
    if any(t in tool_names for t in ("read_file", "write_file", "list_workspace")):
        parts.append(
            "You can read and write files in the user's workspace folder with your file tools. "
            "Only write files when the user asks you to."
        )
    if "generate_image" in tool_names:
        parts.append(
            "You can make pictures with the `generate_image` tool. Use it only when the user asks for a picture, "
            "image, drawing or visual reference. Write the description in English, detailed and concrete: the "
            "subject first, then clothing/details, pose, setting, lighting, framing and style, keeping everything "
            "the user asked for. Pick the shape that suits it (portrait for a standing person). A picture takes "
            "about a minute and appears in the chat by itself; you can't see it, so don't describe what it shows."
        )
    if doc_hits:
        ctx = "\n\n".join(f"[{h['doc']}]\n{h['text']}" for h in doc_hits)
        parts.append(
            "Excerpts from the user's documents that may be relevant to their latest message "
            "(cite the file name in brackets when you use them; ignore them if they're not relevant):\n\n" + ctx
        )
    now = datetime.now()
    parts.append(f"Current date and time: {now:%A, %B %d, %Y, %I:%M %p}.")
    return "\n\n".join(parts)
