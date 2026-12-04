"""Profile Qwen3-TTS generation speed (real-time factor) with different settings."""
import sys, time, threading, subprocess
from pathlib import Path
import torch, soundfile as sf
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qwen_tts import Qwen3TTSModel  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ref, sr = sf.read(str(ROOT / "tests" / "fixtures" / "test_voice.wav"), dtype="float32")
REF_TEXT = "Hello! Your new text to speech system is installed and working."
TEXT = "So I was thinking we could try that new pasta place downtown tonight, if you're up for it."
util = []

def poll(stop):
    while not stop.is_set():
        out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True).stdout.strip()
        util.append(int(out or 0)); time.sleep(0.2)

for attn in (None, "sdpa"):
    kw = {} if attn is None else {"attn_implementation": attn}
    m = Qwen3TTSModel.from_pretrained(str(ROOT / "models/tts/Qwen3-TTS-12Hz-1.7B-Base"), device_map="cuda:0",
                                      dtype=torch.bfloat16, **kw)
    print(f"attn={attn or 'default'} -> talker attn impl:",
          getattr(m.model.config, "_attn_implementation", "?"))
    p = m.create_voice_clone_prompt(ref_audio=(ref, sr), ref_text=REF_TEXT)
    m.generate_voice_clone(text="Warm up.", language="english", voice_clone_prompt=p)
    for bs in (1, 4):
        util.clear(); stop = threading.Event(); th = threading.Thread(target=poll, args=(stop,)); th.start()
        torch.cuda.synchronize(); t = time.time()
        wavs, srr = m.generate_voice_clone(text=[TEXT] * bs, language=["english"] * bs, voice_clone_prompt=p * bs)
        torch.cuda.synchronize(); el = time.time() - t
        stop.set(); th.join()
        audio = sum(len(w) for w in wavs) / srr
        print(f"  batch {bs}: {el:.1f}s for {audio:.1f}s audio -> {audio / el:.2f}x real time | GPU util avg "
              f"{sum(util) / max(1, len(util)):.0f}%")
    del m; torch.cuda.empty_cache()
