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
- Browsers block sound until the user clicks or types once; the AudioContext is created/resumed inside a click or
  keypress (sending a message, the speaker button, Play).
- Canvas can't use CSS `light-dark()` variables directly; colours are resolved through a hidden probe element.
- Recording uses getUserMedia + ScriptProcessor and encodes WAV in the browser (no MP3/M4A decoding needed server-side).
- `/api/meta` returns the voice mode so the mode switch is right immediately (the voice status call is slow on first
  use because it imports torch).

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
