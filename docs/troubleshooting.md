# Troubleshooting

**Harmless console messages**: `'sox' is not recognized` / `SoX could not be found`, flash-attn not installed,
`torch_dtype is deprecated`, `Could not infer sample rate … defaulting to 24000 Hz`, and on Windows
`ConnectionResetError: [WinError 10054]` when a browser tab closes. None of them affect anything.

**Setup stopped**: it prints the reason in red; a log is in `cache\setup_log.txt` (pip and download progress only
show in the window). Fix it and run `setup.bat` again: finished steps are skipped.
- *"No NVIDIA graphics driver found"* / *"PyTorch cannot use the GPU"*: install or update the NVIDIA driver.
- *checksum mismatch*: the download was cut off or changed; run setup again (it downloads the file again).
- *"Windows protected your PC"* when double-clicking: **More info → Run anyway** (files from a downloaded zip carry
  an "internet" mark; setup removes it from AI Studio's own .bat/.ps1 files).
- Setup doesn't need an installed Python (older versions did and stopped with "Python not found"): it downloads its
  own into `runtime\python`. If a `.venv` stops working (e.g. the folder was moved), setup rebuilds it.

**Setup says "Ollama did not answer within 40 seconds"**: run setup.bat again (finished steps are skipped). Setups
before 2026-12-16 hit this right after installing Ollama (its folder wasn't on setup's PATH yet) and could leave
Ollama's tray app running: quit it from the tray.

**"Ollama isn't running"**: `start.bat` starts the Ollama app by itself (via `_ollama.bat`) and waits up to 40 s for it.
If it still says this, start Ollama from the Start menu, then reload the page.
When you close AI Studio, Ollama closes too if start.bat started it; if you opened Ollama yourself first, it stays open.

**Pictures: "The picture engine (ComfyUI) stopped while starting"**: the message ends with the last lines of
`cache\comfy_images.log`. "Another program already uses port 8190": something else listens there; close it or set
`comfy_port` in config.yaml. Pictures are slow or the PC stutters: another app (a game, a 3D program) is using the graphics
card; the picture model needs most of its 12 GB. The engine closes itself after 5 minutes without use (button "Close it now" on
the Images page).

**Ollama didn't close with AI Studio**: it only closes Ollama that `start.bat` started. If Ollama was already open
(Start menu, tray), it is left running on purpose. Details of what happened: `cache\ollama_watch.log`.

**Running out of disk space**: open **Storage** in the sidebar to see and delete generated audio and pictures.

**Deleting your data**: **Storage** (sidebar) → "Storage & privacy". "Delete everything" clears generated audio and
pictures; chats (with their spoken replies), memories and documents each have their own "Delete all" further down.
Deleted text is overwritten in the database, not just hidden. Saved voices and personalities are deleted on their own
pages. Video drafts: `video\delete_video_drafts.bat`.

**No sound**
- The speaker button in the chat header must be on, and the personality needs a voice (Personalities → Voice).
- Browsers only allow sound after you click or type on the page once; send a message or press a Play button.
- Check the status line bottom-left for a message.

**Long pause before speech in High quality mode**: the first reply after starting the app loads both models
(~10–15 s). After that, speech starts ~2 s after the text finishes. Other programs using the graphics card (games,
3D tools, video editors) leave less room and can make it slower. Switch to **Fast** for quicker replies.

**The voice sounds wrong / reads strange things**: designed voices change on every "Create" — keep creating until one is
right, then save it. For recordings, the transcript must match exactly what is said. 10–15 s of clean speech is best.

**"transformers" / "MimiConfig has no attribute rope_theta"**: transformers must be exactly 5.15.1
(`.venv\Scripts\python.exe -m pip install transformers==5.15.1`).

**PyTorch says no GPU**: a CPU-only torch was installed. Reinstall with
`.venv\Scripts\python.exe -m pip install --force-reinstall torch==2.11.0+cu128 torchaudio==2.11.0+cu128 --index-url https://download.pytorch.org/whl/cu128`.

**Port 8765 in use**: change `port:` in `config.yaml`.

**Video: very slow, or the PC stutters**: a 5-second clip takes about 10 minutes on a 12 GB card and uses all of its
memory at the end. Close games, 3D programs and video editors first. "ComfyUI is not set up": see README, "Video".

**Football page says "ffmpeg is missing"**: put an ffmpeg build in `tools\ffmpeg\bin` (`ffmpeg.exe` + `ffprobe.exe`,
e.g. the gyan.dev "release essentials" zip) or set `ffmpeg_dir:` in `config.yaml`.

**A clip says "Making a preview…" for a long time**: previews are made one at a time at below-normal priority (a few
seconds per clip). "Look for new clips" restarts the job; a clip that ffmpeg can't read shows its problem instead.
