# Testing

All tests start their own server on port 8799 with **scratch data** (`cache\test_scratch`): your chats, personas,
voices and audio are never touched. Run from PowerShell in the AI Studio folder.

| Test | What it checks | Needs |
|---|---|---|
| `tests\selftest.py` | GPU + voice engine + one spoken sentence (setup.bat runs it) | — |
| `api_test.py` (default) | chat + speech in both voice modes, replay cache, GPU lock hand-off, Read aloud, Scenes | Ollama |
| `latency_test.py` | first audio and pauses per voice mode (3 turns each) | Ollama |
| `ui_test.py` | every page in light/dark, spoken chat, phone width, console errors; screenshots → `cache\shots` | Playwright |
| `ui_flows_test.py` | design → save, microphone (fake), upload, persona voice, mode switch, High-quality speech, replay/stop | Playwright, Ollama |
| `storage_test.py` | delete single files and whole groups, path safety, voice deletion clears personalities | Playwright |
| `images_engine_check.py` | picture engine without the GPU (CPU ComfyUI): starts without add-ons, workflow nodes, inputs and models found, idle close, dies with AI Studio (job object). Run directly with `.venv\Scripts\python.exe` | — |
| `images_ui_test.py` | Images page with two fake pictures: gallery, viewer, reuse, delete, Storage, chat pictures, light/dark, phone | Playwright |
| `images_gpu_test.py` | real pictures: cold/warm timings, VRAM peak, Stop, Improve description, picture from the chat, speech after a picture | GPU (+ Ollama for the chat parts) |
| `videos_ui_test.py` | Video page in headless **Edge** with fake videos (ffmpeg) and a faked engine: API (file + Range, starting picture, bad names, bad input, delete removes every companion file), options, starting picture (pick, upload, from the Images viewer), the request Make video sends, player, reuse, delete, Storage, light/dark, phone | Playwright, Edge, ffmpeg |
| `videos_gpu_test.py` | real videos: Draft 2 s from text and from a picture, Full 2 s, Stop, VRAM peak, nothing of the prompt in names or MP4s, input folder emptied, speech after a video | GPU |
| `video_gpu_test.py` | optional Video tool: one Wan 2.2 5B clip, time + VRAM peak. Start `video\start_video.bat` first; run with any Python | GPU |
| `football_api_test.py` | Football API on generated clips: add folder, previews (720p, fps kept, portrait), labels, duplicates, broken file, Range video, reviews + bad input, game names, rescan, forget, originals unchanged | ffmpeg (`tools/ffmpeg`) |
| `football_ui_test.py` | Football page in **headless Edge** (Playwright's Chromium can't play H.264): add folder, playback, frame step, spotlight click + drawing, keyboard review, chips, notes, filters, light/dark | Playwright, Edge |
| `football_reel_check.py` | reel builder on generated clips (green field + white box): spotlight on the first frame, untrimmed plays run to the clip end, key-moment ring, REPLAY tag + ring, portrait clip cropped to 16:9, length, audio. Run directly with `.venv\Scripts\python.exe` | ffmpeg |
| `ui_readonly_real.py` | **read-only** pass over your real data (run it against a server on a spare port yourself) | Playwright |

```powershell
cmd /c '"_ollama.bat" < nul'          # start Ollama if the test needs it (don't pipe this: it never returns)
.\tests\run_api_test.ps1                              # api_test.py
.\tests\run_api_test.ps1 -Test latency_test.py
# browser tests: one-time setup of a separate Playwright venv inside cache\
py -3.10 -m venv cache\pw_venv; cache\pw_venv\Scripts\python -m pip install playwright
$env:PLAYWRIGHT_BROWSERS_PATH="$PWD\cache\ms-playwright"; cache\pw_venv\Scripts\python -m playwright install chromium
.\tests\run_api_test.ps1 -Test ui_test.py -Python cache\pw_venv\Scripts\python.exe
```

The script prints `RESULT: PASS` or the failed checks, then any server errors. Close Ollama afterwards if you don't
need it.

**Window-close behaviour** (Ollama should close with AI Studio): launch `conhost.exe cmd /c start.bat` with
`AI_STUDIO_NO_BROWSER=1`, wait for http://127.0.0.1:8765, post `WM_CLOSE` to that console window, then check
`cache\ollama_watch.log`. Don't close a Windows Terminal window for this: it may hold other tabs.

**Fresh install** (before publishing install changes): clone the commit into `cache\clone_test`, junction
`models\tts` and `cache\pip` from the main folder (saves ~12 GB of downloads), run `setup.bat -Unattended` there,
then `tests\run_api_test.ps1` from the clone. Remove the junctions with plain `rmdir` before deleting the clone.
Call the clone's setup by its full path from inside the clone folder: `cmd /c '"<clone>\setup.bat" -Unattended < nul'`
(a `cd /d "..." && setup.bat` inside `cmd /c` broke on the quotes and never ran). The voice self-test of step 8 prints
to the window, not to `cache\setup_log.txt`: capture the window output to see `SELFTEST OK`.
To test the "Ollama just installed" path, run setup with Ollama's folder removed from PATH: setup must still start
Ollama, check the chat models and close it again.

Things a test can't judge: how the voices *sound*. Listen to the joins between pieces and the voice quality yourself.
