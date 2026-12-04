"""Measure the GPU hand-off on this machine. Run from the AI Studio folder:
    .venv\\Scripts\\python.exe tests\\gpu_measure.py
Creates and deletes a temporary voice 'zz_test_voice'. Uses Ollama models qwen3:14b and qwen3:8b."""
import subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import soundfile as sf  # noqa: E402
import torch  # noqa: E402
from app.voice import engine as E, gpu  # noqa: E402


def smi():
    return int(subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True).stdout.strip())


def t(label, fn):
    s = time.time(); r = fn(); print(f"  {label}: {time.time() - s:.1f}s   [GPU used {smi()} MiB]"); return r


def ollama_chat(model, ctx=8192):
    import httpx
    r = httpx.post(f"{gpu.BASE}/api/generate", json={"model": model, "prompt": "Say hi in three words.", "stream": False,
                   "think": False, "keep_alive": "5m", "options": {"num_ctx": ctx}}, timeout=600).json()
    return r.get("response", "").strip(), r.get("load_duration", 0) / 1e9


TEXT = "Hey! I was just thinking about you. How did the job interview go this morning?"
print("GPU used at start:", smi(), "MiB")
gpu.unload_ollama()
ref = ROOT / "tests" / "fixtures" / "test_voice.wav"
w, sr = sf.read(str(ref), dtype="float32")
with gpu.use("test"):
    # ---- High quality: 1.7B voice <-> qwen3:14b
    print("High quality (1.7B voice + qwen3:14b):")
    t("load 1.7B voice (cold)", lambda: E.get_model("base"))
    t("save test voice", lambda: E.save_voice("zz_test_voice", w, sr,
      "Hello! Your new text to speech system is installed and working.", overwrite=True))
    out = []
    t("speak reply (1.7B)", lambda: E.speak("zz_test_voice", TEXT + " Tell me everything.", "base",
                                            lambda i, p: out.append(p)))
    print("    pieces:", [f"{sf.info(str(p)).duration:.1f}s" for p in out])
    t("park voice in RAM", lambda: E.make_room_for_chat("high"))
    resp, load = t("qwen3:14b reply", lambda: ollama_chat("qwen3:14b"))
    print(f"    -> {resp!r} (Ollama load {load:.1f}s, on CPU: {gpu.ollama_on_cpu('qwen3:14b')})")
    t("unpark 1.7B voice (Ollama unloads)", lambda: E.get_model("base"))
    out.clear()
    t("speak again after round trip", lambda: E.speak("zz_test_voice", TEXT, "base", lambda i, p: out.append(p)))
    print("    pieces:", [f"{sf.info(str(p)).duration:.1f}s" for p in out])

    # ---- Fast: 0.6B voice + qwen3:8b together
    print("Fast (0.6B voice + qwen3:8b, no swapping):")
    E.make_room_for_chat("high")  # park everything first
    gpu.unload_ollama(); torch.cuda.empty_cache()
    t("load 0.6B voice", lambda: E.get_model("base_small"))
    E.make_room_for_chat("fast")  # must keep base_small on the GPU
    resp, load = t("qwen3:8b reply (voice still loaded)", lambda: ollama_chat("qwen3:8b"))
    print(f"    -> {resp!r} (load {load:.1f}s, on CPU: {gpu.ollama_on_cpu('qwen3:8b')})")
    out.clear()
    torch.cuda.reset_peak_memory_stats()
    t("speak with 0.6B (8b still loaded)", lambda: E.speak("zz_test_voice", TEXT + " Fast mode test.", "base_small",
                                                           lambda i, p: out.append(p)))
    print("    pieces:", [f"{sf.info(str(p)).duration:.1f}s" for p in out],
          "| ollama models still loaded:", [m['name'] for m in gpu.ollama_loaded()],
          "| torch peak GB", round(torch.cuda.max_memory_allocated() / 1e9, 2))
    resp, load = t("qwen3:8b again (should need no reload)", lambda: ollama_chat("qwen3:8b"))
    print(f"    -> load {load:.1f}s")
    E.delete_voice("zz_test_voice")
print("GPU used at end:", smi(), "MiB")
