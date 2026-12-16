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
| Pictures | `app/images.py` | Images page + `generate_image` chat tool; starts/stops a private ComfyUI (`comfy/`, port 8190) and runs MOSS-Image in it |
| Video page | `app/videos.py`, `static/videos.js` | Wan 2.2 TI2V-5B in the Images engine (same ComfyUI on 8190, same GPU lock, idle close); text or starting picture → `outputs/videos/<date>_<time>_video.mp4` + `.json` + `.start.<ext>`; starting picture uploaded to the engine's private input folder (`cache/comfy_input`, emptied after every job) |
| ComfyUI editor for video (optional) | `video/` | not part of the app: `start_video.bat` runs the comfy\ ComfyUI on port 8192 with its own input/output/temp/user folders in `comfy/video` (`--offline --disable-metadata`, DB in memory); `video_drafts.py` deletes from there only |
| Football | `app/football.py` | Football page: films (folders of clips indexed in place), previews + thumbnails with ffmpeg (`tools/ffmpeg`), review notes per play in `data/football/football.db` |
| Reels | `app/football_reel.py` | highlight reel MP4 from reviewed plays (ffmpeg filter graphs + Pillow cards/rings/captions) |
| Web app | `app/static/` | `index.html` + `style.css`, `app.js` (chat, personalities, memories, documents), `voice.js` (speech player, waveforms, recorder, Voices / Read aloud / Scenes), `avatar.js` (animated face), `images.js` (Images page, picture viewer), `football.js` (Football page: film list, player with spotlight, review form) |

Pictures: `outputs/images/` (`.png` + `.json`).
Football: `data/football/football.db` (films, clips, reviews, game names, player), `data/football/proxies/*.mp4`
and `thumbs/*.jpg` (rebuildable). The clips themselves stay where they are and are only read.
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

## Making a picture
1. The Images page POSTs `/api/images/generate` (or a chat reply calls the `generate_image` tool, already holding the
   GPU lock). It takes the **GPU lock**, parks the voice models in RAM and has Ollama unload its chat model:
   MOSS-Image (int8, 5.4 GB) and its Qwen3.5-9B text encoder (int8, 9.7 GB) take turns on it and need the whole card.
2. If the private ComfyUI isn't running, it is started: `comfy\python_embeded` + `main.py --port 8190
   --disable-all-custom-nodes` (no window, log `cache\comfy_images.log`). It is
   put into a Windows job object that kills it when AI Studio's process ends, however it ends.
3. The workflow (MOSS-Image SFT with its model card's settings: euler, guidance 3, layer 22 skipped on the negative pass, 20/30/50 steps) is
   queued; progress comes over ComfyUI's websocket and is streamed to the page as NDJSON. Stop = `/interrupt`.
4. The PNG goes to `outputs/images/<date>_<words>.png` with a `.json` of the settings; ComfyUI's own copy is deleted
   and it unloads its models (`/free`). The engine closes after `image_idle_minutes` (5) without use.
In Fast voice mode the small voice may still be speaking when the chat model asks for a picture: the request waits
until the speech worker has finished what it was given (`SpeechWorker.wait_idle`) before parking it.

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
`purge` also takes `chats` (+ spoken replies), `memories` and `documents` (files + index); `all` = generated files only.

Privacy: `store.py` opens `companion.db` with `PRAGMA secure_delete=ON` (deleted rows are zeroed), calls `scrub()`
(`wal_checkpoint(TRUNCATE)`, so the `-wal` journal holds no old copies) after every delete/edit of user text, and
`compact()` (VACUUM if free pages exist) at startup and after bulk deletes. `football.db` uses secure_delete too.
The picture engine runs with `--disable-metadata --offline --database-url sqlite:///:memory:` when its ComfyUI knows
them (`images._privacy_args`). The browser's localStorage holds only view settings, never text.

## Voices
- **Design**: the VoiceDesign model speaks a sample sentence in a voice described in words. Every take is different.
- **Save**: the take (or a recording/upload) becomes a *clone reference*. Speaking with a saved voice uses the Base
  model in voice-clone mode with that reference, so it sounds the same every time.
- Text cleanup before speaking: markdown, code, links, emoji, `[notes]`, `*actions*` and a leading `(direction)` are removed.
- Scenes: lines `Name: text`; names must be in the cast (so `10:30` or `Note:` don't start a new speaker).
