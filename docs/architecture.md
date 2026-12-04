# How AI Studio works

## Pieces
| Part | File(s) | Job |
|---|---|---|
| Server | `app/main.py` | FastAPI on 127.0.0.1:8765. Chat (NDJSON stream), conversations, personas, memories, documents |
| Voice API | `app/voice/api.py` | voices (design / upload / list / delete), Read aloud, Scenes, `/api/speak`, speech files |
| Voice engine | `app/voice/engine.py` | loads Qwen3-TTS models, voice library, text cleanup + splitting, generation, jobs |
| GPU arbiter | `app/voice/gpu.py` | one lock for all GPU work; asks Ollama what is loaded / unloads it |
| Ollama watcher | `app/ollama_watch.py` | closes Ollama after AI Studio exits, if start.bat started it |
| Speech worker | `app/voice/speech.py` | background thread that turns reply text into small audio pieces as fast as possible |
| Chat model | Ollama (separate app) | `qwen3:14b` etc.; `nomic-embed-text` for document search |
| Web app | `app/static/` | `index.html` + `style.css`, `app.js` (chat, personalities, memories, documents), `voice.js` (speech player, waveforms, recorder, Voices / Read aloud / Scenes), `avatar.js` (animated face) |

Data: `data/companion.db` (SQLite: conversations, messages, memories, document chunks), `data/settings.json`
(voice mode), `personas/*.yaml` (+ `personas/images/`), `voices/<name>/` (`reference.wav` + `voice.json`; `prompt_*.pt`
is a rebuildable cache), `outputs/` (Read aloud / Scenes results), `cache/speech/` (spoken replies, kept 7 days).

## A spoken chat turn
1. Browser POSTs `/api/chat` with `speak: true`. The server takes the **GPU lock** (if a previous reply is still being
   spoken, the browser shows "Waiting for the graphics card").
2. **Fast mode**: `qwen3:8b` and the 0.6B voice both stay on the GPU. A `SpeechWorker` starts before the first token;
   finished sentences are fed to it while the text is still streaming, so speech starts after about a second.
3. **High quality mode**: the persona's own model writes the whole reply first (`text_done`). Then Ollama is unloaded
   if the 1.7B voice would not fit beside it (budget = GPU memory − 1.6 GB for the desktop, using Ollama's own
   `size_vram` report), the voice model is moved from RAM to the GPU (~2–3 s) and the reply is spoken.
4. The worker generates ~0.8 s pieces (`part_###.wav`) and the server streams `{"type":"audio","url":…}` events. The
   browser decodes each piece and schedules it right after the previous one on the Web Audio clock, so playback is
   gapless; an analyser drives the face's mouth and the ring around the portrait.
5. The lock is handed to the worker and released only after the last piece, even if the browser tab closes.
   Afterwards (High mode) the voice model is parked in RAM and the chat model is pre-loaded for the next message.

"Play" on an old message calls `/api/speak`, which reuses the cached pieces if the same text and voice were spoken before.

## Starting and stopping
`start.bat` → `_ollama.bat` (starts the Ollama app if it isn't answering and remembers that it did) → `_env.bat`
(caches/temp inside the folder) → `python -m app`. If start.bat started Ollama, AI Studio launches a small detached
watcher (`app/ollama_watch.py`) that waits for AI Studio to exit — window closed, Ctrl+C or crash — and then closes
Ollama. Ollama that was already running is left alone. The watcher logs to `cache/ollama_watch.log`.

## Storage
Generated audio lives in `outputs/` (Read aloud: `scripts/`, Scenes: `conversations/`, design previews: `designs/`;
each finished job has its `.wav` plus a folder with the pieces and the script) and `cache/speech/` (spoken chat
replies, removed automatically after 7 days). The Storage window uses `GET /api/storage`, `DELETE /api/outputs/<path>`
and `POST /api/storage/purge`; bulk deletes wait for the GPU lock so a running job's files are never pulled away.

## Voices
- **Design**: the VoiceDesign model speaks a sample sentence in a voice described in words. Every take is different.
- **Save**: the take (or a recording/upload) becomes a *clone reference*. Speaking with a saved voice uses the Base
  model in voice-clone mode with that reference, so it sounds the same every time.
- Text cleanup before speaking: markdown, code, links, emoji, `[notes]`, `*actions*` and a leading `(direction)` are removed.
- Scenes: lines `Name: text`; names must be in the cast (so `10:30` or `Note:` don't start a new speaker).
