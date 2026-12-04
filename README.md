# AI Studio

A private, fully offline AI companion **that talks back**, plus a voice studio, all in one app on your own PC.

- **Chat** with personalities you design (look, traits, backstory, tools). They remember things about you, can read your
  documents, and have an animated face.
- **Voices**: describe a voice in words ("warm old storyteller, raspy, slow") or record/upload 10–15 s of someone
  speaking, and save it. Give any personality a voice and its replies are spoken aloud, lip-synced.
- **Read aloud**: turn a long script into one audio file in any saved voice.
- **Scenes**: write `Name: line` dialogue for 2–8+ characters, pick a voice for each, and get one finished conversation.
- **Storage**: see what the generated audio takes up and delete single files or everything at once.

Nothing leaves your computer: chat runs on [Ollama](https://ollama.com), voices on
[Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) (Apache-2.0) via
[faster-qwen3-tts](https://pypi.org/project/faster-qwen3-tts/). The server only listens on `127.0.0.1`.

## Requirements
- Windows 10/11, an NVIDIA GPU with **12 GB VRAM** (tested on an RTX 3080 Ti; smaller cards are untested), recent driver
- Python 3.10–3.12 (with the `py` launcher), [Ollama](https://ollama.com/download)
- ~30 GB free disk (an SSD makes model loading much faster)

## Install
1. Download or clone this repo into the folder you want it in (everything installs inside that folder).
2. Start the Ollama app.
3. Double-click **`setup.bat`**. It creates `.venv`, installs PyTorch (CUDA), downloads the voice models into
   `models\tts`, pulls `qwen3:14b`, `qwen3:8b` and `nomic-embed-text` with Ollama, and runs a quick test.
4. Double-click **`start.bat`**. It starts Ollama if it isn't running yet, then opens the app at http://127.0.0.1:8765.
   Closing the AI Studio window also closes Ollama, if `start.bat` was the one that started it.

Setup never changes where Ollama keeps its models.

## Voice modes (bottom-left of the app)
| Mode | Chat model | Voice model | What it's like |
|---|---|---|---|
| **High quality** (default) | the personality's own (e.g. qwen3:14b) | 1.7B | Best writing and voice. The text appears first, speech starts ~2 s later; models take turns on the GPU. |
| **Fast** | `qwen3:8b` (`fast_chat_model` in `config.yaml`) | 0.6B | Speech starts ~1–2 s after you send, while the text is still being written (the first reply after switching takes ~10 s to load). Both fit on the GPU together. |

Measured on an RTX 3080 Ti (12 GB): the voice generates at ~2–2.5× real time, the first audio is ready ~0.3 s after
a sentence is complete, and playback had no gaps in either mode.

## Tips
- Voice descriptions: say age, gender, texture (raspy, breathy, deep), pace, energy and mood.
- Each "Create voice" is a new take; keep creating until you like one, then save it. Saved voices sound the same every time.
- Recording: 10–15 s, quiet room, natural speech, and type exactly what you said.
- In Scenes, `[notes]` and a `(direction)` at the start of a line are skipped. Emotion comes from the words;
  save mood versions of a voice (e.g. `Mia angry`) and use `Mia angry:` to switch.

## Folders
`personas/` your personalities · `data/` chats & memories · `voices/` saved voices · `outputs/` audio from Read aloud
and Scenes · `documents/` files the AI can search · `workspace/` files the AI may read/write · `models/` voice models ·
`cache/` everything temporary. All of these stay out of git.

## More
`docs/architecture.md` (how it works), `docs/troubleshooting.md`, `docs/lessons.md` (gotchas), `docs/testing.md`,
`docs/changelog.md`.

## License
MIT for this app's code. Fonts: Inter and Space Grotesk (SIL OFL, in `app/static/fonts`). Models keep their own licenses
(Qwen3-TTS: Apache-2.0; check each Ollama model's license).
