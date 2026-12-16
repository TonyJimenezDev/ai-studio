# Lessons learned (read before changing things)

Gotchas found while building AI Studio, and why the code is the way it is.

## GPU / models
- **Windows: don't trust `torch.cuda.mem_get_info()` when another program (Ollama) holds VRAM.** It reported plenty
  free while the 14B chat model was loaded, so the 1.7B voice model was loaded next to it, both spilled into shared
  system memory, and speech paused for 45–69 s. The budget now uses what Ollama itself reports (`/api/ps` →
  `size_vram`) plus the card's total size minus 1.6 GB for the desktop.
- **One GPU lock for everything.** Chat and voice never run at the same time. The chat request hands the lock to the
  speech thread, which releases it only after the last piece — even if the browser tab closes mid-reply.
- Parking a voice model = move weights to CPU RAM and drop its CUDA graphs (1 s); un-parking = move back + rebuild
  graphs + warm-up (2–3 s). Much faster than loading from disk.
- Ollama models are unloaded with `keep_alive: 0`; poll `/api/ps` until it's empty before loading a voice model.
- Plain `qwen-tts` generated at ~0.5× real time on a 3080 Ti (long pauses). **faster-qwen3-tts** (CUDA graphs) runs
  ~2.2–2.5× real time with the first audio after ~0.3 s.
- faster-qwen3-tts 0.5.4 needs **transformers 5.15.1 exactly**; 5.20.x fails with
  `MimiConfig has no attribute rope_theta`.
- Install PyTorch from the CUDA index *before* anything that depends on torch, or pip picks a CPU-only build.
- A model library on a hard drive made Ollama's first load 53 s; on an NVMe SSD 7.7 s.

## Installing
- Don't depend on an installed Python: the first setup.bat looked for `py -3.12/3.11/3.10` and stopped with "Python
  not found" on PCs without the py launcher (Microsoft Store Python, or none; `python.exe` in WindowsApps is only a
  shortcut to the Store). Setup now downloads python.org's **NuGet package** "python" 3.10.11 (a full Python with
  venv + pip, no installer, no registry; SHA-512 from nuget.org's catalog) into `runtime\python`. The embeddable zip
  is not enough: it has no venv.
- `constraints.txt` = `pip freeze` of the install that passed the tests. Constraints only pin versions; packages that
  aren't needed are not installed. Pinned `torch==2.11.0+cu128` exists only on PyTorch's index, so PyPI can be added as
  an extra index for its other requirements without the risk of a CPU-only torch.
- qwen-tts-hf pulls in gradio (and with it Pillow). Pin it too: left out of the constraints, a fresh install got a
  newer gradio than the tested one. List what the code imports itself (Pillow, websockets) in requirements.txt.
- Windows PowerShell 5.1: `Start-Process -Wait` also waits for child processes (an installer that starts its app never
  "finishes"); use `-PassThru`, touch `.Handle`, then `WaitForExit()` (also keeps `ExitCode` readable).
  `Start-Process -ArgumentList` with an array does not quote arguments with spaces: quote them yourself.
- **Ollama's tray app finds its own server through PATH.** With Ollama's folder missing from PATH it starts, logs
  "ollama server not ready" and never answers (no new `server.log`). That's the normal state of setup's window right
  after Ollama was installed (the window keeps the PATH it started with), so setup puts the folder on its PATH before
  starting Ollama. It also closes what it started when Ollama never answers, instead of leaving the tray app running.
- setup.bat started from a **PowerShell 7** window: powershell.exe (5.1) inherits 7's `PSModulePath` and can't load
  its own modules ("Get-FileHash is not recognized"). setup.bat empties `PSModulePath` first; 5.1 then uses its defaults.

## Pictures (ComfyUI)
- AI Studio runs its **own** ComfyUI on port 8190 (8191 for tests), never 8188: a ComfyUI started by hand or another
  batch runner use 8188 and refuse to start when it's taken.
- Start it with `--disable-all-custom-nodes`: ~9 s instead of loading every 3D
  add-on, 0.8 GB RAM idle. Note ComfyUI itself ships TRELLIS.2 nodes (`comfy_extras/nodes_trellis2.py`), so "no
  Trellis node" is not a test for "add-ons skipped"; the log says `Skipping <add-on> due to disable_all_custom_nodes`.
- A child process started with CREATE_NO_WINDOW survives when AI Studio's console is closed. A **job object with
  KILL_ON_JOB_CLOSE** (ctypes, `images._kill_with_us`) kills it with AI Studio; verified with `taskkill /F` on the parent.
- With the GPU hidden (`CUDA_VISIBLE_DEVICES=-1`) ComfyUI only starts with `--cpu` ("No CUDA GPUs are available").
- `websockets.sync.client` (already installed with uvicorn) gives step progress; `recv(timeout=1)` lets the job
  notice Stop and a dead engine.
- Windows: connecting to a closed localhost port takes ~2 s (SYN retries). `/api/meta` asks Ollama for its models, so
  with Ollama closed it answers after ~2 s: a 2-second readiness probe never succeeds. Probe `/` instead.
- FastAPI 0.162 lists included routers as nested entries (`path` None in `app.routes`): check routes with a request,
  not by reading `app.routes`.

- **Video (optional, `video/`)**: Wan 2.2 TI2V-5B, ComfyUI's template `video_wan2_2_5B_ti2v` (1280×704, 121 frames,
  24 fps, 20 steps) uses exactly the README's three file names. RTX 3080 Ti: 581 s per 5 s clip; sampling ~10.6 GB,
  the VAE decode at the end peaks at 12.0 GB (the whole card). Comfy-Org renamed `Wan_2.2_ComfyUI_Repackaged` to
  `Wan-2.2`: the old URLs redirect (Python's urllib follows; plain `curl` needs `-L`).
- **Video page** (`app/videos.py`) shares the Images engine. A starting picture is sent with `/upload/image` into the
  engine's own `--input-directory` (`cache/comfy_input`), never ComfyUI's shared `input/` folder, and deleted after the
  job (files only: ComfyUI keeps an empty `3d` folder there). `Wan22ImageToVideoLatent` crops and scales any picture
  to the video size itself (centre crop). Measured: Draft 2 s 54 s warm / 80 s with the engine starting, Full 2 s
  121 s, Full 5 s 581 s; peak 12.0 GB in every case (the VAE decode at the end). Stop frees the card in ~1 s.
  `SaveVideo` results come back under `outputs[..]["images"]` in `/history`, like pictures.
- A script that queues ComfyUI jobs without a `client_id` makes ComfyUI write an empty `used_headlessly` marker into
  its user folder. ComfyUI writes no log file unless `--verbose LEVEL FILE` asks for one.

## Football (video)
- Camera .MOV files carry **PCM audio**, which browsers can't play, and Playwright's own Chromium has **no H.264**:
  the page plays 720p H.264/AAC previews, and the browser test runs in Edge (`channel="msedge"`).
- `libx264 -preset veryfast` was faster than `h264_qsv` for previews here (39 s clip: 4.2 s vs 5.3 s, half the size):
  decoding 1080p60 on the CPU is the slow part either way.
- Keyframe every 30 frames (`-g 30`) keeps seeking and frame steps quick; `-movflags +faststart` lets playback start
  before the file is read. Starlette's FileResponse answers Range requests (206), which `<video>` needs to seek.
- Cameras write local time with a `Z` in `creation_time`; it is used as local time. Phones may write 1970 or nothing →
  the file's modified time is used.
- Saving the player's name and number: an older save's reply must not overwrite a field the user is still typing in
  (the UI test caught the number being blanked).

- Reel freeze = `tpad=stop_mode=clone:stop_duration=1.1` on the part that ends at the snap, then an overlay switched
  on from that moment; replays = `setpts=(PTS-STARTPTS)*2.5` + crop + scale. Each play is encoded with identical x264
  settings and the parts are joined with the concat demuxer (`-c copy`); the silent audio track is added at the end.
- A mark is only accurate near its own moment (players move, the camera pans): the ring is shown ~0.7 s before to
  0.25 s after it, never for the whole play.
- People put a single mark sometimes at the snap and sometimes on the big moment, hence two separate marks.
- Breakdown arrows connect two marks made at different times (snap, key moment). If the camera pans in between, the
  key-moment mark is in a different picture: correct it with `camera_shift` (phase correlation, no OpenCV in the venv)
  and check the result against fixed field markings (yard numbers, benches). Skip the arrow when the pan is large, the
  match is weak (< 0.12), the end point leaves the snap frame (zoom), or the path is so short it sits inside the ring.
- Words on a highlight are claims about a real game: use the owner's own captions. Don't add details nobody stated
  ("one-on-one", "same spot"), and don't fake footage (no AI-made camera angles of real plays).
- Vertical text drawn in the 16:9 picture shrinks to ~56 % in a short's band; labels meant to be read on a phone need
  the full-height 9:16 version (`vertical=True`).

## Voices
- Designed voices change on every generation. "Saving" a voice stores the approved clip as a **clone reference**;
  every later use clones that clip, so the voice stays the same (delivery still varies a little, like a real person).
- The clone model has no "instruct" input: text in `[brackets]`, `*asterisks*` or a leading `(direction)` would be read
  aloud, so it is stripped. Chat replies also lose markdown, code, links and emoji before speaking.
- Speech is streamed as ~0.8 s WAV pieces and scheduled back to back on the Web Audio clock → no gaps between pieces.
- Output file names include a timestamp to the second. Two jobs in the same second used to overwrite each other —
  names now go through `_unique()`.
- Deleting a voice must also clear it from personalities using it, or the UI shows a voice that no longer exists.

## Ollama process handling (Windows)
- Ollama's model folder is set in two places: the `OLLAMA_MODELS` user variable and `settings.models` in
  `%LOCALAPPDATA%\Ollama\db.sqlite` (the database wins). Change both, with Ollama fully stopped.
- `start.bat` starts Ollama *before* loading AI Studio's environment, so Ollama doesn't inherit AI Studio's TEMP/cache
  variables.
- Closing a console window kills the batch file instantly — cleanup code after `python -m app` in a .bat never runs.
  Hence the separate, detached watcher process (`app/ollama_watch.py`) that waits for AI Studio to exit.
- When stopping Ollama, close the tray app first, otherwise it restarts its server.
- Reading `server.log`: Ollama's own start shows 3× `GET /api/version` + `POST /api/me`; `_ollama.bat` adds one more
  `GET /api/version`. That tells you whether start.bat or something else started it.

## Web UI
- CSS: `.app:not(.on-chat)` counts as two classes, so it outranked the phone rule `.app { ... }` and every page but
  Chat kept the desktop sidebar column on phones. List the same selector in the phone rule.
- Browsers block sound until the user clicks or types once; the AudioContext is created/resumed inside a click or
  keypress (sending a message, the speaker button, Play).
- Canvas can't use CSS `light-dark()` variables directly; colours are resolved through a hidden probe element.
- Recording uses getUserMedia + ScriptProcessor and encodes WAV in the browser (no MP3/M4A decoding needed server-side).
- `/api/meta` returns the voice mode so the mode switch is right immediately (the voice status call is slow on first
  use because it imports torch).

## Privacy (deleting must really delete)
- **SQLite keeps deleted text.** `DELETE` only marks rows free: the text stays in the file's free pages, and older
  copies of changed pages stay in the `-wal` journal. A test database still held 2,197 copies of a "deleted" secret.
  Fix (`store.py`): `PRAGMA secure_delete=ON` (per connection: set it where the connection opens) zeroes deleted rows,
  `PRAGMA wal_checkpoint(TRUNCATE)` after each delete empties the journal, and `VACUUM` at startup when
  `freelist_count > 0` clears leftovers from before. `storage_test.py` searches the raw bytes of both files.
- **ComfyUI hides the prompt and the whole workflow inside every PNG/MP4** it saves. `--disable-metadata` stops that,
  `--offline` blocks the page from the internet (and the paid partner nodes), `--database-url sqlite:///:memory:` keeps
  its file database off the disk. An older ComfyUI refuses to start on an option it doesn't know, so
  `images._privacy_args()` passes only the ones found in `comfy/cli_args.py`. File names hold no words of the prompt
  either (`<date>_<time>_picture.png`, `..._video.mp4`; until 2026-12-16 pictures were named after the prompt).
- ComfyUI's page keeps the open workflow (your prompt) in the browser's storage, per address and port
  (`Comfy.Workflow.Persist`). The video tool runs on its own port with that setting off, so nothing from it mixes with
  the Images engine or stays in the browser.
- AI Studio's own page keeps only view settings in `localStorage` (speaker, persona, filters), never text.

## Testing
- Test checks on CSS classes must use `classList.contains("on")`: `"on" in "icon-btn"` is true ("ic**on**") — a test
  passed while the speaker was actually off.
- Headless Chromium: `--use-fake-device-for-media-stream --use-fake-ui-for-media-stream` gives a fake microphone. Run
  at least one test *without* `--autoplay-policy=no-user-gesture-required` to catch real autoplay problems.
- `<option>` elements are never "visible" to Playwright; wait with `state="attached"`.
- PowerShell: `@(Invoke-RestMethod url).Count` is 1 for any JSON array. Count the result directly.
- Windows 11 may hand new console windows to Windows Terminal. To simulate the X button safely, launch
  `conhost.exe cmd /c start.bat` and post WM_CLOSE to that console window only.
- Robocopy exit codes 0–7 mean success.
- MP4/H.264 only plays in headless **Edge** (`channel="msedge"`), not in Playwright's Chromium. Edge also asks for
  `/favicon.ico`, which AI Studio doesn't have: a 404 console error that isn't a page bug (videos_ui_test ignores it).
- Faking a long GPU job in a UI test: `page.route("**/api/videos/generate", ...)` answers with a few NDJSON lines.
- Never pipe `_ollama.bat`'s output (`cmd /c '"_ollama.bat" < nul' | Out-Null`): the Ollama it starts inherits the
  pipe, so the command waits until Ollama exits, i.e. forever. Start it with `Start-Process` and poll `/api/version`.
- `run_api_test.ps1` stops with "can't clear cache\test_scratch (still in use)" when any shell's current folder is
  inside it (e.g. after looking at test pictures). `cd` out first.
- Python's `open()` in text mode turns CRLF into LF. `.bat`/`.ps1` files must stay CRLF: edit them as bytes, or run
  `unix2dos` afterwards.
- Hiding Ollama from PATH in the fresh-install test really simulates "Ollama just installed" (see Installing): its
  server can't start then.
