# Changelog

## 2026-12-16 — Plain picture names
- New pictures are saved as `<date>_<time>_picture.png` instead of a name made from the first words of the description
  (a shared file shouldn't give the idea away). The description stays in the `.json` next to it. Older pictures keep
  their names. `images_gpu_test.py` checks the name and that the PNG holds no prompt.

## 2026-12-16 — Video page
- New **Video** page (sidebar): description → 2 s or 5 s clip, Draft (832×480) or Full (1280×704), landscape or
  portrait, optional starting picture (from your pictures, an upload, or "Make a video from it" in the picture viewer),
  "Improve description" tuned for movement and camera, Stop, gallery with player, "Another take", "Use these
  settings" (brings the starting picture back), delete. Runs in the Images engine (`app/videos.py`).
- Privacy: video file names hold no description words, MP4s carry no prompt, the starting picture goes through the
  engine's own input folder (`--input-directory cache/comfy_input`, emptied after each job) instead of ComfyUI's shared
  one; Storage & privacy lists Videos (part of "Delete everything").
- Phones: the pages other than Chat kept the desktop sidebar column at phone width (a CSS rule outranked the phone
  layout); fixed for all pages.
- Tests: `videos_ui_test.py` (no GPU, headless Edge), `videos_gpu_test.py`.

## 2026-12-16 — Video (optional)
- `video\start_video.bat`: Wan 2.2 TI2V-5B text/image to video in the comfy\ ComfyUI, own private space (port 8192,
  `comfy\video`), `--offline --disable-metadata`, in-memory database, browser doesn't keep the open workflow.
- `video\delete_video_drafts.bat`: delete everything / prompts only / videos only (asks first; permanent).
- `tests\video_gpu_test.py`: one clip, timed. RTX 3080 Ti: 121 frames 1280×704, 20 steps = 581 s, peak 12.0 GB.

## 2026-12-16 — Privacy: deleting really deletes
- The Storage window is now **Storage & privacy**. Besides generated audio and pictures it lists your **chats**,
  **memories** and **documents**, each with its own "Delete all" (never part of "Delete everything"). Deleting all
  chats also deletes their spoken replies.
- Deleted chats, messages, memories and document text used to stay readable inside `companion.db` (SQLite only marks
  deleted rows as free) and its `-wal` journal. Now `secure_delete` overwrites them, every delete empties the journal,
  and AI Studio rebuilds the file once at startup if old leftovers are in it. Same for the Football notes database.
- Pictures no longer carry their prompt inside the PNG (ComfyUI `--disable-metadata`; the prompt is in the `.json`
  next to the picture and is deleted with it). The picture engine also runs with `--offline` and keeps its file
  database in memory. Options an older ComfyUI doesn't know are left out.
- Tests: `AI_STUDIO_DOCS_DIR` (run_api_test.ps1 sets it to the scratch folder); storage_test checks that deleted text is
  gone from the database bytes.
- Setup: right after installing Ollama, its folder is put on setup's PATH (Ollama's tray app needs it to start its
  server; the window's PATH was still the old one, so Ollama never answered). If Ollama doesn't answer, setup now
  closes what it started instead of leaving the tray app running.

## 2026-12-14 — Pictures: MOSS-Image instead of FLUX
- The Images page and the chat's picture tool now use **MOSS-Image** (Apache 2.0, so pictures may be used in things you
  sell) instead of FLUX.2 [klein] 9B (non-commercial). No ComfyUI add-on needed any more.
- Steps are now 20 / 30 / 50 (quick / normal / best) at guidance 3. The FLUX timings below don't apply to it.

## 2026-12-10 — One-click installer
- `setup.bat` no longer needs Python on the PC (it used to stop with "Python 3.10 - 3.12 not found" without the `py`
  launcher): it downloads python.org's official NuGet package Python 3.10.11 (SHA-512 checked) into `runtime\python`
  and makes `.venv` from it. The work is done by `setup.ps1`; `setup.bat` is what you double-click.
- Exact tested versions: `constraints.txt` (torch 2.11.0+cu128, transformers 5.15.1, …). Pillow and websockets are
  now listed in requirements.txt (the code imports them; they only came in through other packages).
- Also installs ffmpeg 9.1 for the Football page (SHA-256 checked), installs Ollama if it's missing (asks first; runs
  the installer only if it is signed by Ollama Inc.), pulls only the chat models that aren't there yet, closes Ollama
  again if setup started it, checks the graphics card and free space, rebuilds a broken `.venv`, offers a desktop
  shortcut and starts AI Studio. `setup.bat -Unattended` / `-SkipTest` for tests. Log: `cache\setup_log.txt`.
- `python -m app.ollama_watch --close` closes Ollama (only programs in Ollama's own folder).
- The Images page explains that the picture engine is optional when `comfy\` isn't set up (README: "Pictures").

## 2026-12-09 — Football: key moments + highlight reels
- Two marks per play: **Spotlight · at the snap** (the reel freezes a second there, darkens everything but a circle
  around the player, arrow + jersey number) and **Key moment · replay** (the hit, catch or cut: a ring at normal speed
  and a 2× zoomed slow-motion replay). Clicking the video sets the chosen one (S / M); after the spotlight the next
  click sets the key moment. Old single marks were sorted once: early in the play (first 30 %) → spotlight, later →
  key moment.
- `app/football_reel.py`: builds a reel MP4 from reviewed plays (title card, per-play caption, spotlight freeze or ring,
  replays, end card, silent stereo track). 1:39 reel with 9 plays rendered in 55 s on the CPU. No page button yet.
  Untrimmed plays run to the end of the clip (cutting 3 s after the mark cut off runs and tackles); a spotlight on the
  first frame of a trim works; plays without a replay get a ring at their key moment. Check: `tests/football_reel_check.py`.
- Clips of another shape (screen recordings of a web player, phones) are fitted whole on a blurred copy; an optional
  crop removes player controls first. Vertical shorts (`render_short`, 1080x1920): the play in a band with text above
  and below, a full-height slow-motion replay of the key moment, an end card. Reel pieces are built in
  `cache/reel_parts`; only the finished file is written to the export folder.
- Shorts can hold several plays (each with its own line above the band). Story videos: chapter cards over a slowed,
  blurred stretch of a clip (`render_story_card`) + `join`. Breakdowns: a freeze at the snap with an arrow drawn to
  where the key moment happened and two labels (`render_breakdown_freeze`, 16:9 or full-screen 9:16), with the end
  point corrected for camera pan (`camera_shift`). Checks added to `tests/football_reel_check.py`.
- Clips without a recording time inside (WhatsApp strips it) get their date from the file name
  (`VID-20250101-WA0001`, `PXL_20250101_120000000`, `WhatsApp Video 2025-01-01 at 1.00.00 PM`).

## 2026-12-09 — Football (film review)
- **Football page** (sidebar): add a folder of game clips and go through them one play at a time. Clips are grouped
  by game day (name each game), with thumbnails, filters (all / to review / in play / reel) and counts.
- Per play: is your player in it (yes / no / can't tell), play type, what happened (chips: run, catch, tackle, big hit,
  interception, kick return…), a 1–5 rating, use it for (highlight reel / training clip / skip), notes, a trim
  (start/end) and a **spotlight spot** (pause, click on the player: a ring with an arrow and the jersey number is drawn
  at that moment). Everything saves by itself. Keyboard: Space, ←/→ frame, Shift+←/→ 1 s, ↑/↓ clip, I/O, 1–5, H/T/X,
  Y/N/U. Speeds ¼×, ½×, 1×.
- The original videos are only read. AI Studio makes 720p H.264 preview copies (browsers can't play camera .MOV files
  with PCM audio; the frame rate is kept for slow motion) and thumbnails in `data/football/`, one at a time at below
  normal priority; ffmpeg dies with AI Studio. A renamed copy of the same recording is shown once.
- **ffmpeg** 9.1 (gyan.dev essentials build, checksum checked) in `tools/ffmpeg` (git-ignored).
- Measured: a 39 s 1080p60 clip → preview in ~4 s on the CPU (x264 was faster than Quick Sync here).

## 2026-12-09 — Images
- **Images page** (sidebar): describe a picture and FLUX.2 [klein] 9B paints it on this computer (ComfyUI in `comfy/`).
  Shape (square / portrait / landscape / wide), quality (quick / normal / best), 1–4 pictures, optional "leave out",
  seed and "follow the description". Live progress ("step 7 of 20"), Stop, a gallery with a viewer (download,
  more like this, use these settings, copy description, delete). "Improve description" turns a few words into a
  detailed description with the chat model; helper chips add things like "full body" or "character sheet".
- **Pictures in the chat**: personalities with the new **Make pictures** ability (Personalities → Abilities) call the
  `generate_image` tool; the picture appears in the reply and stays with the message.
- The picture engine (a private ComfyUI on port 8190, only the GGUF add-on, no window) starts when needed, closes
  after 5 minutes without use, when its RAM grows past 20 GB, and with AI Studio (even when the window is just closed).
- Pictures count in the Storage window ("Pictures"); "Delete everything" includes them.
- Licence: FLUX.2 [klein] 9B is non-commercial (personal use, references, side projects). The page says so.
- Measured on the 3080 Ti (images_gpu_test PASS): engine start ~9 s; Quick (12 steps) ~54 s for the first picture
  (63 s with the start), Normal (20 steps) 52–67 s per portrait; VRAM peak 9.6 GB, the idle engine keeps ~0.36 GB;
  Stop frees the engine within ~20 s; Improve description 9 s; a chat reply that makes a picture 77 s; speech right
  after a picture starts 7.8 s after sending. Faster would need the distilled klein 9B (4 steps), not installed.
- Tests: `tests/images_engine_check.py` (no GPU), `images_ui_test.py` (no GPU), `images_gpu_test.py` (GPU + Ollama).
  `run_api_test.ps1` now waits for the page instead of `/api/meta` (which takes ~2 s when Ollama is closed, the old
  2 s probe then never succeeded) and gives the test server its own picture-engine port (8191).

## 2026-12-03 — Storage, cleanup and fixes
- **Storage window** (sidebar): see how much space Read aloud files, Scenes, voice design previews and spoken chat
  replies use; play, download or delete single files; "Delete all" per group or "Delete everything". Saved voices,
  chats and memories are never touched. Trash buttons and "Delete all" also on the Recent lists in Read aloud and Scenes.
- Deleting a voice now also removes it from personalities that used it (they go back to text only).
- Fix: two Read aloud jobs, Scenes or design previews made in the same second overwrote each other.
- The Ollama watcher writes what it did to `cache\ollama_watch.log`. Verified with a real window close.
- `AI_STUDIO_NO_BROWSER=1` starts the app without opening a browser tab (for tests).
- New docs: `docs/lessons.md` (gotchas), `docs/testing.md`.

## 2026-12-03 — start.bat starts (and stops) Ollama
- `start.bat` calls `_ollama.bat`, which starts the Ollama app if it isn't answering yet and waits for it (~6 s).
  It runs before `_env.bat` so Ollama starts with its normal settings; it never changes Ollama's settings.
- When AI Studio stops (window closed, Ctrl+C or crash), Ollama is closed again, but only if start.bat started it.
  A small windowless watcher (`app/ollama_watch.py`) waits for AI Studio to exit and then closes the Ollama programs.

## 2026-12-03 — AI Studio 1.0
- Merged a local chat-companion app and the Qwen3-TTS Voice Studio into one app with one modern UI
  (Gradio dropped; Voices, Read aloud and Scenes rebuilt as pages of the same web app).
- Personalities can have a voice; replies are spoken while/after they are written, with lip-sync and an audio ring.
- Two voice modes: High quality (persona's model + 1.7B voice, models take turns on the GPU) and Fast
  (qwen3:8b + 0.6B voice, both stay loaded, speech starts in ~1 s).
- Switched to faster-qwen3-tts (CUDA graphs): ~2–2.5× real time instead of ~0.5×. Pinned transformers 5.15.1.
- Voices: design from a description, record in the browser, or upload a clip; design a voice right inside the
  personality editor.
- `setup.bat` / `start.bat`; everything (packages, models, caches) installs inside the app folder.
