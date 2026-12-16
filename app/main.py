"""FastAPI server: chat streaming (+ live speech) and REST endpoints for personas, memories, documents, voices."""
import asyncio
import json
import shutil
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import documents, football, images, memory, personas, store, tools, videos
from . import ollama_client as ollama
from .config import CONFIG, DOCS_DIR, SPEECH_DIR, STATIC_DIR, WORKSPACE_DIR, get_settings
from .voice import engine, gpu
from .voice.api import router as voice_router
from .voice.speech import Segmenter, SpeechWorker, end_marker

_background: set = set()  # keeps references to fire-and-forget tasks


def _clean_speech_cache(days: int = 7) -> None:
    cutoff = time.time() - days * 86400
    for d in SPEECH_DIR.iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d)
        except OSError:
            pass


@asynccontextmanager
async def lifespan(app):
    async def _bg_index():
        try:
            await asyncio.to_thread(documents.index_documents)
        except Exception as e:
            print(f"[documents] background indexing skipped: {e}")
    asyncio.create_task(_bg_index())
    await asyncio.to_thread(_clean_speech_cache)
    yield
    football.shutdown()                          # stop preparing film previews
    await asyncio.to_thread(images.shutdown)     # close the picture engine (ComfyUI) if AI Studio started it


app = FastAPI(title="AI Studio", lifespan=lifespan)
app.include_router(voice_router)
app.include_router(images.router)
app.include_router(videos.router)
app.include_router(football.router)


class UIFiles(StaticFiles):
    # Make the browser revalidate the UI files (cheap 304s via ETag) so updates show up on a normal reload.
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


# ---------------------------------------------------------------- helpers

class ThinkFilter:
    """Removes <think>...</think> blocks from streamed text, even when tags span chunks."""
    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self):
        self.buf, self.inside = "", False

    def feed(self, text: str) -> str:
        self.buf += text
        out = []
        while True:
            tag = self.CLOSE if self.inside else self.OPEN
            i = self.buf.find(tag)
            if i >= 0:
                if not self.inside:
                    out.append(self.buf[:i])
                self.buf = self.buf[i + len(tag):]
                self.inside = not self.inside
                continue
            keep = 0
            for n in range(min(len(tag) - 1, len(self.buf)), 0, -1):
                if tag.startswith(self.buf[-n:]):
                    keep = n
                    break
            if not self.inside:
                out.append(self.buf[:len(self.buf) - keep])
            self.buf = self.buf[len(self.buf) - keep:]
            return "".join(out)

    def flush(self) -> str:
        rest = "" if self.inside else self.buf
        self.buf = ""
        return rest


def ev(**kw) -> str:
    return json.dumps(kw, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------- chat

class ChatRequest(BaseModel):
    persona_id: str
    conversation_id: str | None = None
    message: str = ""
    use_documents: bool = False
    regenerate: bool = False
    speak: bool = False   # speaker toggle on: say the reply in the persona's voice (if it has one)


def _installed(model: str) -> bool:
    try:
        names = {m["name"] for m in ollama.list_models()}
    except Exception:
        return True   # can't tell; let Ollama report the error
    return model in names or f"{model}:latest" in names


async def _after_reply(model: str, ctx: int, user_text: str, prev: str | None, remember: bool,
                       quality: str, spoke: bool) -> None:
    """Runs once the reply (and its speech) is finished: memory extraction, or pre-loading the chat model again
    after speech pushed it off the GPU, so the next message starts quickly."""
    if not remember and not spoke:
        return
    await asyncio.to_thread(gpu.acquire, "finishing the last reply")
    try:
        await asyncio.to_thread(engine.make_room_for_chat, quality)
        if remember:
            await memory.extract_and_save(model, user_text, prev, ctx)
        elif quality == "high":
            await asyncio.to_thread(gpu.prewarm_ollama, model, ctx)
    except Exception as e:
        print(f"[after reply] skipped: {e}")
    finally:
        gpu.release()


@app.post("/api/chat")
async def chat(req: ChatRequest):
    persona = personas.get_persona(req.persona_id)
    if not persona:
        raise HTTPException(404, "Unknown persona")

    conv = store.get_conversation(req.conversation_id) if req.conversation_id else None
    if req.regenerate:
        if not conv:
            raise HTTPException(400, "Nothing to regenerate")
        user_text = store.rewind_to_last_user(conv["id"])
        if user_text is None:
            raise HTTPException(400, "Nothing to regenerate")
    else:
        user_text = req.message.strip()
        if not user_text:
            raise HTTPException(400, "Empty message")
        if not conv:
            conv = store.get_conversation(store.create_conversation(persona["id"]))
        if not store.get_messages(conv["id"]):
            title = " ".join(user_text.split())
            store.rename_conversation(conv["id"], title[:48] + ("…" if len(title) > 48 else ""))
        store.add_message(conv["id"], "user", user_text)
    cid = conv["id"]

    quality = get_settings()["voice_quality"]
    voice = persona.get("voice") or ""
    speaking = bool(req.speak and voice and engine.available()[0] and engine.voice_exists(voice))
    fast = speaking and quality == "fast" and engine.MODEL_PATHS["base_small"].exists()
    chat_quality = "fast" if fast else "high"     # what the voice engine may keep on the GPU while chatting

    async def generate():
        state = {"text": "", "thinking": "", "tools": [], "sources": [], "saved": False}
        lock = {"held": False}
        worker = None
        speech_q: asyncio.Queue = asyncio.Queue()
        seg = Segmenter()
        END = end_marker()

        def save(note=None):
            if state["saved"]:
                return
            state["saved"] = True
            text = state["text"].strip()
            if note and not text:
                text = note
            if text:
                meta = {k: state[k] for k in ("thinking", "tools", "sources") if state[k]}
                store.add_message(cid, "assistant", text, meta)

        def drain_speech():
            out = []
            while True:
                try:
                    x = speech_q.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if x is END:
                    speech_q.put_nowait(END)   # keep the end marker for the final wait
                    break
                out.append(ev(**x))
            return out

        try:
            yield ev(type="conversation", id=cid, title=store.get_conversation(cid)["title"])

            model = persona["model"]
            if fast:
                model = CONFIG["fast_chat_model"]
                if not await asyncio.to_thread(_installed, model):
                    yield ev(type="notice", text=f"Fast voice mode needs {model} (ollama pull {model}). "
                                                 f"Using {persona['model']} instead.")
                    model = persona["model"]

            if not await asyncio.to_thread(gpu.acquire, "chat", 0.3):
                yield ev(type="notice", text=f"Waiting for the graphics card ({gpu.busy_with() or 'busy'})…")
                await asyncio.to_thread(gpu.acquire, "chat")
            lock["held"] = True
            await asyncio.to_thread(engine.make_room_for_chat, chat_quality)
            if fast:   # load the small voice first, then the chat model fits next to it
                await asyncio.to_thread(engine.warm, "base_small")
                worker = SpeechWorker(voice, "base_small", asyncio.get_running_loop(), speech_q)
                worker.start()

            caps = await asyncio.to_thread(ollama.capabilities, model)
            # "remember" is handled automatically after the reply (see memory.py), not as a model tool
            tool_names = [t for t in persona["tools"] if t in tools.TOOLS and t != "remember"] \
                if "tools" in caps else []
            think = persona["think"] if "thinking" in caps else None

            doc_hits = []
            if req.use_documents or persona["auto_documents"]:
                try:
                    doc_hits = await asyncio.to_thread(documents.search, user_text)
                except Exception as e:
                    yield ev(type="notice", text=f"Document search failed: {e}")
                state["sources"] = sorted({h["doc"] for h in doc_hits})
                yield ev(type="sources", docs=state["sources"])

            system = personas.build_system_prompt(persona, store.list_memories(), doc_hits, tool_names)
            history = store.get_messages(cid)[-int(CONFIG["history_messages"]):]
            msgs = [{"role": "system", "content": system}]
            msgs += [{"role": m["role"], "content": m["content"]} for m in history]
            options = {"temperature": persona["temperature"], "num_ctx": persona["context_length"]}

            for _round in range(6):
                content, calls, filt = "", [], ThinkFilter()
                async for chunk in ollama.chat_stream(model, msgs, tools=tools.specs(tool_names),
                                                      think=think, options=options):
                    m = chunk.get("message") or {}
                    if m.get("thinking"):
                        state["thinking"] += m["thinking"]
                        yield ev(type="thinking", text=m["thinking"])
                    if m.get("content"):
                        piece = filt.feed(m["content"])
                        if not (state["text"] or content):
                            piece = piece.lstrip()
                        if piece:
                            content += piece
                            state["text"] += piece
                            yield ev(type="token", text=piece)
                            if worker:
                                for s in seg.feed(piece):
                                    worker.feed(s)
                    if m.get("tool_calls"):
                        calls.extend(m["tool_calls"])
                    for line in drain_speech():
                        yield line
                tail = filt.flush()
                if tail:
                    content += tail
                    state["text"] += tail
                    yield ev(type="token", text=tail)
                    if worker:
                        for s in seg.feed(tail):
                            worker.feed(s)
                if not calls:
                    break
                msgs.append({"role": "assistant", "content": content, "tool_calls": calls})
                for call in calls:
                    fn = call.get("function") or {}
                    name, args = fn.get("name", ""), fn.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except json.JSONDecodeError:
                            args = {}
                    if name in tool_names:
                        yield ev(type="tool_start", name=name)
                    if name == "generate_image" and worker is not None:
                        # Fast mode: let the small voice finish what it was given before the picture takes the card
                        until = time.time() + 120
                        while not await asyncio.to_thread(worker.wait_idle, 0.3) and time.time() < until:
                            for line in drain_speech():   # keep the voice playing while we wait
                                yield line
                        for line in drain_speech():
                            yield line
                    result = await tools.execute(name, args, tool_names)
                    entry = {"name": name, "args": args, "result": result[:400]}
                    state["tools"].append(entry)
                    yield ev(type="tool", **entry)
                    msgs.append({"role": "tool", "content": result, "tool_name": name})
                if state["text"] and not state["text"].endswith(("\n", " ")):
                    state["text"] += "\n\n"
                    yield ev(type="token", text="\n\n")

            save()
            yield ev(type="text_done")
            if await asyncio.to_thread(gpu.ollama_on_cpu, model):
                yield ev(type="notice", text="The chat model didn't fully fit on the graphics card (another app is "
                                             "using it), so replies are slower than usual.")

            if speaking and state["text"].strip():
                if worker:                                   # Fast: speak the last sentence too
                    for s in seg.flush():
                        worker.feed(s)
                else:                                        # High quality: speak the whole reply now
                    worker = SpeechWorker(voice, "base", asyncio.get_running_loop(), speech_q)
                    worker.start()
                    worker.feed(engine.speech_text(state["text"]))   # the worker cuts it into pieces
                worker.close()
                while True:
                    x = await speech_q.get()
                    if x is END:
                        break
                    yield ev(**x)
            elif worker:
                worker.close()

            prev = next((m["content"] for m in reversed(history[:-1]) if m["role"] == "assistant"), None)
            task = asyncio.create_task(_after_reply(model, persona["context_length"], user_text, prev,
                                                    "remember" in persona["tools"], chat_quality,
                                                    spoke=speaking))
            _background.add(task)
            task.add_done_callback(_background.discard)
            yield ev(type="done")
        except ollama.OllamaError as e:
            save()
            yield ev(type="error", message=str(e))
        except Exception as e:  # never leave the UI hanging
            save()
            yield ev(type="error", message=f"{type(e).__name__}: {e}")
        finally:
            save()  # also runs when the user presses Stop (client disconnect)
            if worker is not None and worker.is_alive():
                worker.cancel()
                if lock["held"] and worker.hand_over_lock():
                    lock["held"] = False             # the worker releases the GPU when it stops
            if lock["held"]:
                gpu.release()

    return StreamingResponse(generate(), media_type="application/x-ndjson")


# ---------------------------------------------------------------- conversations

@app.get("/api/conversations")
def conversations():
    return store.list_conversations()


@app.get("/api/conversations/{cid}")
def conversation(cid: str):
    conv = store.get_conversation(cid)
    if not conv:
        raise HTTPException(404, "Not found")
    return {**conv, "messages": store.get_messages(cid)}


class Rename(BaseModel):
    title: str


@app.patch("/api/conversations/{cid}")
def rename(cid: str, body: Rename):
    store.rename_conversation(cid, body.title)
    return {"ok": True}


@app.delete("/api/conversations/{cid}")
def delete_conversation(cid: str):
    store.delete_conversation(cid)
    return {"ok": True}


# ---------------------------------------------------------------- personas

@app.get("/api/personas")
def get_personas():
    return {"personas": personas.list_personas(), "default": personas.default_persona_id()}


@app.post("/api/personas")
def create_persona(body: dict):
    return personas.save_persona(None, body)


@app.put("/api/personas/{pid}")
def update_persona(pid: str, body: dict):
    if not personas.get_persona(pid):
        raise HTTPException(404, "Unknown persona")
    return personas.save_persona(pid, body)


@app.delete("/api/personas/{pid}")
def remove_persona(pid: str):
    if len(personas.list_personas()) <= 1:
        raise HTTPException(400, "You need at least one personality.")
    personas.delete_persona(pid)
    return {"ok": True}


@app.get("/api/personas/{pid}/image")
def persona_image(pid: str):
    p = personas.get_persona(pid)
    path = personas.image_path(p) if p else None
    if not path:
        raise HTTPException(404, "No picture")
    return FileResponse(path, headers={"Cache-Control": "max-age=31536000"})  # URL carries ?v=mtime


@app.post("/api/personas/{pid}/image")
async def upload_persona_image(pid: str, request: Request, name: str):
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    try:
        return personas.set_image(pid, ext, await request.body())
    except KeyError:
        raise HTTPException(404, "Unknown persona")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/personas/{pid}/image")
def delete_persona_image(pid: str):
    try:
        return personas.remove_image(pid)
    except KeyError:
        raise HTTPException(404, "Unknown persona")


@app.get("/api/meta")
def meta():
    """Everything the persona editor needs: traits, tools, installed models, status."""
    try:
        models = [m["name"] for m in ollama.list_models()]
        ok = True
    except Exception:
        models, ok = [], False
    emb = CONFIG["embedding_model"]
    return {
        "ollama_ok": ok,
        "models": [m for m in models if "embed" not in m],
        "embedding_model_installed": any(m.split(":")[0] == emb.split(":")[0] for m in models),
        "fast_chat_model": CONFIG["fast_chat_model"],
        "voice_quality": get_settings()["voice_quality"],
        "traits": [{"key": k, **{f: v[f] for f in ("label", "low", "high")}} for k, v in personas.TRAITS.items()],
        "tools": tools.catalog(),
        "paths": {"documents": str(DOCS_DIR), "workspace": str(WORKSPACE_DIR)},
    }


# ---------------------------------------------------------------- memories

class MemoryBody(BaseModel):
    text: str


@app.get("/api/memories")
def memories():
    return store.list_memories()


@app.post("/api/memories")
def add_memory(body: MemoryBody):
    if not body.text.strip():
        raise HTTPException(400, "Empty memory")
    return {"id": store.add_memory(body.text)}


@app.put("/api/memories/{mid}")
def update_memory(mid: int, body: MemoryBody):
    store.update_memory(mid, body.text)
    return {"ok": True}


@app.delete("/api/memories/{mid}")
def delete_memory(mid: int):
    store.delete_memory(mid)
    return {"ok": True}


# ---------------------------------------------------------------- documents

@app.get("/api/documents")
def get_documents():
    return documents.list_documents()


@app.post("/api/documents/reindex")
async def reindex():
    try:
        return await asyncio.to_thread(documents.index_documents)
    except ollama.OllamaError as e:
        raise HTTPException(503, str(e))


@app.post("/api/documents/upload")
async def upload(request: Request, name: str):
    filename = name.replace("\\", "/").split("/")[-1].strip()
    if not filename or filename.startswith("."):
        raise HTTPException(400, "Invalid file name")
    try:
        path = documents.safe_doc_path(filename)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if path.suffix.lower() not in documents.SUPPORTED:
        raise HTTPException(400, f"Unsupported file type: {path.suffix}")
    path.write_bytes(await request.body())
    return {"ok": True, "path": filename}


@app.delete("/api/documents")
def delete_document(path: str):
    try:
        p = documents.safe_doc_path(path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if p.is_file():
        p.unlink()
    documents.index_documents()  # drops its chunks
    store.scrub()                # and the journal's copies of them
    return {"ok": True}


app.mount("/", UIFiles(directory=STATIC_DIR, html=True), name="static")
