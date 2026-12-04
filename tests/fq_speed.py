"""Benchmark faster-qwen3-tts (CUDA graphs) on this GPU. Run:  .venv\\Scripts\\python.exe tests\\fq_speed.py"""
import inspect, sys, time, subprocess
from pathlib import Path
import numpy as np, soundfile as sf, torch
from faster_qwen3_tts import FasterQwen3TTS

ROOT = Path(__file__).resolve().parents[1]
REF = str(ROOT / "tests" / "fixtures" / "test_voice.wav")
REF_TEXT = "Hello! Your new text to speech system is installed and working."
TEXT = "So I was thinking we could try that new pasta place downtown tonight, if you're up for it. What do you think?"


def smi():
    return subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                          capture_output=True, text=True).stdout.strip()


print("generate_voice_clone_streaming", inspect.signature(FasterQwen3TTS.generate_voice_clone_streaming))
print("generate_voice_clone", inspect.signature(FasterQwen3TTS.generate_voice_clone))
for name in ("Qwen3-TTS-12Hz-1.7B-Base", "Qwen3-TTS-12Hz-0.6B-Base"):
    print(f"== {name}   (GPU used before: {smi()} MiB)")
    t = time.time()
    m = FasterQwen3TTS.from_pretrained(str(ROOT / "models" / "tts" / name), local_files_only=True)
    print(f"  load {time.time() - t:.1f}s")
    t = time.time(); m.warmup(prefill_len=100); print(f"  warmup/graph capture {time.time() - t:.1f}s  GPU {smi()} MiB")
    for run in range(2):
        torch.cuda.synchronize(); t = time.time(); first = None; chunks = []
        for audio, sr, timing in m.generate_voice_clone_streaming(text=TEXT, language="English", ref_audio=REF,
                                                                  ref_text=REF_TEXT, chunk_size=8):
            if first is None:
                first = time.time() - t
            chunks.append(np.asarray(audio, dtype=np.float32).reshape(-1))
        el = time.time() - t
        wav = np.concatenate(chunks); dur = len(wav) / sr
        print(f"  streaming run {run + 1}: first audio {first:.2f}s, total {el:.1f}s for {dur:.1f}s audio -> "
              f"{dur / el:.2f}x real time")
    sf.write(str(ROOT / "cache" / f"fq_{name}.wav"), wav, sr)
    t = time.time()
    wavs, sr = m.generate_voice_clone(text=TEXT, language="English", ref_audio=REF, ref_text=REF_TEXT)
    el = time.time() - t; dur = len(np.asarray(wavs[0]).reshape(-1)) / sr
    print(f"  non-streaming: {el:.1f}s for {dur:.1f}s -> {dur / el:.2f}x real time   GPU {smi()} MiB "
          f"| torch peak {torch.cuda.max_memory_allocated() / 1e9:.2f} GB")
    del m; torch.cuda.empty_cache(); torch.cuda.reset_peak_memory_stats()
