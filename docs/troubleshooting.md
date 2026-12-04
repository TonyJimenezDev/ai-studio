# Troubleshooting

**Harmless console messages**: `'sox' is not recognized` / `SoX could not be found`, flash-attn not installed,
`torch_dtype is deprecated`, `Could not infer sample rate … defaulting to 24000 Hz`, and on Windows
`ConnectionResetError: [WinError 10054]` when a browser tab closes. None of them affect anything.

**"Ollama isn't running"**: `start.bat` starts the Ollama app by itself (via `_ollama.bat`) and waits up to 40 s for it.
If it still says this, start Ollama from the Start menu, then reload the page.
When you close AI Studio, Ollama closes too if start.bat started it; if you opened Ollama yourself first, it stays open.

**Ollama didn't close with AI Studio**: it only closes Ollama that `start.bat` started. If Ollama was already open
(Start menu, tray), it is left running on purpose. Details of what happened: `cache\ollama_watch.log`.

**Running out of disk space**: open **Storage** in the sidebar to see and delete generated audio.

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
`.venv\Scripts\python.exe -m pip install --force-reinstall torch torchaudio --index-url https://download.pytorch.org/whl/cu128`.

**Port 8765 in use**: change `port:` in `config.yaml`.
