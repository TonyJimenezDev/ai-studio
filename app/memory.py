"""Automatic long-term memory: after each turn, pull lasting facts out of the user's message."""
import json

from . import store
from . import ollama_client as ollama

SCHEMA = {
    "type": "object",
    "properties": {"facts": {"type": "array", "items": {"type": "string"}}},
    "required": ["facts"],
}

PROMPT = """You maintain the long-term memory of a companion chat app.
Read the user's latest message and list NEW facts about the user that are worth remembering for weeks or months:
their name, people and pets in their life, where they live, work or study, hobbies, likes and dislikes,
important upcoming events, goals, and significant things happening in their life.

Rules:
- Only facts the USER stated about themselves. Never facts about the assistant.
- Skip small talk, passing moods ("I'm tired"), questions, and anything already in KNOWN MEMORIES.
- Write each fact as one short sentence starting with "User", e.g. "User's dog is named Pepper."
- If there is nothing new, return an empty list.

KNOWN MEMORIES:
{known}

{context}USER'S LATEST MESSAGE:
{message}

Respond with JSON: {{"facts": [...]}}"""


async def extract_and_save(model: str, user_text: str, prev_assistant: str | None,
                           num_ctx: int = 8192) -> list[str]:
    # num_ctx must match the chat's value, or Ollama reloads the model (slow) on every turn.
    known = store.list_memories()
    context = f"(The assistant had just said: {prev_assistant[:600]})\n\n" if prev_assistant else ""
    prompt = PROMPT.format(
        known="\n".join(f"- {m['text']}" for m in known) or "(none)",
        context=context,
        message=user_text[:4000],
    )
    try:
        raw = await ollama.chat_once(model, [{"role": "user", "content": prompt}],
                                     fmt=SCHEMA, options={"temperature": 0, "num_ctx": num_ctx})
        facts = json.loads(raw).get("facts", [])
    except Exception as e:
        print(f"[memory] extraction skipped: {e}")
        return []
    existing = {m["text"].strip().lower().rstrip(".") for m in known}
    saved = []
    for f in facts:
        f = str(f).strip()
        key = f.lower().rstrip(".")
        if 5 <= len(f) <= 200 and key not in existing:
            store.add_memory(f)
            existing.add(key)
            saved.append(f)
    if saved:
        print(f"[memory] saved: {saved}")
    return saved
