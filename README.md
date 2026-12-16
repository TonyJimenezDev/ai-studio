# AI Studio

A private, fully offline AI companion **that talks back**, plus a voice studio, all in one app on your own PC.

- **Chat** with personalities you design (look, traits, backstory, tools). They remember things about you, can read your
  documents, and have an animated face.
- **Voices**: describe a voice in words ("warm old storyteller, raspy, slow") or record/upload 10–15 s of someone
  speaking, and save it. Give any personality a voice and its replies are spoken aloud, lip-synced.
- **Read aloud**: turn a long script into one audio file in any saved voice.
- **Scenes**: write `Name: line` dialogue for 2–8+ characters, pick a voice for each, and get one finished conversation.
- **Storage & privacy**: see what the generated audio, pictures and videos take up and delete single files or everything at
  once; delete all chats, memories or documents with one button each (deleted text is overwritten in the database,
  not just hidden).
- **Football**: go through folders of game clips one play at a time (the originals are only read), mark the player,
  rate and note each play, and build highlight reels.
- **Images** (optional, see below): describe a picture and it's painted on your PC; personalities can make pictures too.
- **Video** (optional, see below): describe a short clip, or start from one of your pictures, and it's made on your PC.

Nothing leaves your computer: chat runs on [Ollama](https://ollama.com), voices on
[Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) (Apache-2.0) via
[faster-qwen3-tts](https://pypi.org/project/faster-qwen3-tts/). The server only listens on `127.0.0.1`.

## Requirements
- Windows 10/11 (64-bit), an NVIDIA GPU with **12 GB VRAM** (tested on an RTX 3080 Ti; smaller cards are untested),
  recent driver
- ~30 GB free disk (an SSD makes model loading much faster) and an internet connection for the install
- Nothing else: setup brings its own Python and offers to install [Ollama](https://ollama.com/download) if it's missing.

## Install (one click)
1. Download this repo (**Code → Download ZIP**, then extract it, or `git clone`) into the folder you want it in.
   Everything installs inside that folder.
2. Double-click **`setup.bat`**. If Windows says "Windows protected your PC", click **More info → Run anyway**.
   Setup:
   - downloads a private Python 3.10 (python.org's official package, checksum checked) into `runtime\python`, so it
     doesn't matter whether or which Python is installed on the PC
   - makes `.venv` and installs PyTorch (CUDA) and the packages at the exact tested versions (`constraints.txt`)
   - downloads ffmpeg (for the Football page) into `tools\ffmpeg` and the voice models into `models\tts`
   - installs Ollama if it's missing (asks first; the installer must be signed by Ollama Inc.) and pulls `qwen3:14b`,
     `qwen3:8b` and `nomic-embed-text`
   - runs a quick voice test, offers a desktop shortcut and starts AI Studio

   Run it again at any time: finished steps are skipped, and a broken `.venv` (e.g. after moving the folder) is
   rebuilt. A log of the last run is in `cache\setup_log.txt`.
3. Next time, double-click **`start.bat`** (or the desktop shortcut). It starts Ollama if it isn't running yet, then
   opens the app at http://127.0.0.1:8765. Closing the AI Studio window also closes Ollama, if `start.bat` was the one
   that started it.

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

## Pictures (optional)
The Images page runs MOSS-Image in a private [ComfyUI](https://github.com/comfyanonymous/ComfyUI) that AI
Studio starts only when needed. Setup doesn't install it because it's big (about 16 GB of models, Apache 2.0). To use
it, put this in the `comfy` folder:
- `comfy\python_embeded\`: a Python 3.12 with ComfyUI's requirements (PyTorch with CUDA), and `comfy\ComfyUI\`
  (0.45.4 or newer)
- in `comfy\ComfyUI\models`, from [Comfy-Org/MOSS-Image](https://huggingface.co/Comfy-Org/MOSS-Image):
  `diffusion_models\moss_image_sft_int8_convrot.safetensors`, `text_encoders\qwen3.5_9b_int8_convrot.safetensors`
  and `vae\flux2-vae.safetensors` (save it as `moss_flux2-vae.safetensors`)

Without it, the page says the picture engine isn't set up; everything else works.

## Video (optional, private)
The **Video** page makes 2- or 5-second clips from a description, or from one of your pictures ("Make a video from it"
in the picture viewer, or an upload), with [Wan 2.2](https://github.com/Wan-Video/Wan2.2) TI2V-5B (Apache 2.0). It runs
in the same private ComfyUI as Pictures (set that up first), so put these in `comfy\ComfyUI\models` too (about 18 GB):
- from [Comfy-Org/Wan-2.2](https://huggingface.co/Comfy-Org/Wan-2.2): `split_files/diffusion_models/wan2.2_ti2v_5B_fp16.safetensors`
  → `diffusion_models\`, `split_files/vae/wan2.2_vae.safetensors` → `vae\`
- from [Comfy-Org/Wan_2.1_ComfyUI_repackaged](https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged):
  `split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors` → `text_encoders\`

Videos are saved in `outputs\videos` (out of git) with their description and starting picture; delete them on the
page or under Storage & privacy. The file names hold no words of the description and the MP4s carry no prompt inside.
On an RTX 3080 Ti (12 GB): Draft (832×480) 2 s ≈ 1 minute, Full (1280×704) 2 s ≈ 2 minutes, Full 5 s ≈ 10 minutes;
the card is fully busy meanwhile (peak 12.0 GB).

For full control there's also ComfyUI's own editor in a separate private space: start `video\start_video.bat`, open
http://127.0.0.1:8192 and pick Templates → **Wan 2.2 5B**. What you make there stays in `comfy\video` (the page can't
reach the internet, no prompt in the files, nothing kept in the browser); `video\delete_video_drafts.bat` deletes
everything, only the prompts/workflows, or only the videos.

## Folders
`personas/` your personalities · `data/` chats & memories · `voices/` saved voices · `outputs/` audio from Read aloud
and Scenes, pictures and videos · `documents/` files the AI can search · `workspace/` files the AI may read/write · `models/` voice models ·
`cache/` everything temporary · `runtime/` the private Python · `tools/` ffmpeg · `comfy/` the optional ComfyUI (with
your videos in `comfy/video`). All of these stay out of git.

## More
`docs/architecture.md` (how it works), `docs/troubleshooting.md`, `docs/lessons.md` (gotchas), `docs/testing.md`,
`docs/changelog.md`.

## License
MIT for this app's code. Fonts: Inter and Space Grotesk (SIL OFL, in `app/static/fonts`). Models keep their own licenses
(Qwen3-TTS: Apache-2.0; MOSS-Image: Apache-2.0; check each Ollama model's license).
ffmpeg, which setup downloads, is GPL v3.
