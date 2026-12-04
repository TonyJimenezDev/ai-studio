# Changelog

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
