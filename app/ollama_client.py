"""Thin client for the local Ollama server."""
import json

import httpx

from .config import CONFIG

BASE = CONFIG["ollama_url"].rstrip("/")


class OllamaError(RuntimeError):
    pass


async def chat_stream(model: str, messages: list, *, tools=None, think=None, options=None):
    """Yield the raw JSON chunks of a streaming /api/chat call."""
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "keep_alive": CONFIG["keep_alive"],
        "options": options or {},
    }
    if tools:
        payload["tools"] = tools
    if think is not None:
        payload["think"] = think
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=10)) as client:
            async with client.stream("POST", f"{BASE}/api/chat", json=payload) as r:
                if r.status_code != 200:
                    body = (await r.aread()).decode(errors="replace")
                    raise OllamaError(f"Ollama returned {r.status_code}: {body[:400]}")
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    data = json.loads(line)
                    if "error" in data:
                        raise OllamaError(data["error"])
                    yield data
    except httpx.ConnectError as e:
        raise OllamaError("Can't reach Ollama. Is the Ollama app running?") from e


async def chat_once(model: str, messages: list, *, fmt=None, options=None) -> str:
    """Non-streaming chat call; returns the reply text. `fmt` can be a JSON schema."""
    payload = {"model": model, "messages": messages, "stream": False,
               "keep_alive": CONFIG["keep_alive"], "options": options or {}}
    if fmt is not None:
        payload["format"] = fmt
    if "thinking" in capabilities(model):
        payload["think"] = False
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=10)) as client:
            r = await client.post(f"{BASE}/api/chat", json=payload)
    except httpx.ConnectError as e:
        raise OllamaError("Can't reach Ollama. Is the Ollama app running?") from e
    if r.status_code != 200:
        raise OllamaError(f"Ollama returned {r.status_code}: {r.text[:300]}")
    return (r.json().get("message") or {}).get("content", "")


def embed(texts: list[str]) -> list[list[float]]:
    try:
        r = httpx.post(
            f"{BASE}/api/embed",
            json={"model": CONFIG["embedding_model"], "input": texts, "keep_alive": CONFIG["keep_alive"]},
            timeout=600,
        )
    except httpx.ConnectError as e:
        raise OllamaError("Can't reach Ollama. Is the Ollama app running?") from e
    if r.status_code != 200:
        raise OllamaError(f"Embedding failed ({r.status_code}): {r.text[:300]}")
    return r.json()["embeddings"]


def list_models() -> list[dict]:
    r = httpx.get(f"{BASE}/api/tags", timeout=10)
    r.raise_for_status()
    return r.json().get("models", [])


_caps_cache: dict[str, tuple[str, ...]] = {}


def capabilities(model: str) -> tuple[str, ...]:
    """e.g. ('completion', 'tools', 'thinking'). Empty tuple if unknown (not cached)."""
    if model in _caps_cache:
        return _caps_cache[model]
    try:
        r = httpx.post(f"{BASE}/api/show", json={"model": model}, timeout=20)
        r.raise_for_status()
        caps = tuple(r.json().get("capabilities") or ())
    except Exception:
        return ()
    _caps_cache[model] = caps
    return caps
