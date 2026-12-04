"""Quick install check: GPU, voice engine and one spoken sentence. Run: .venv\\Scripts\\python.exe tests\\selftest.py"""
import sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import os  # noqa: E402
os.environ.setdefault("AI_STUDIO_VOICES_DIR", str(ROOT / "cache" / "selftest_voices"))
import soundfile as sf  # noqa: E402
import torch  # noqa: E402
from app.voice import engine as E  # noqa: E402

print("GPU:", torch.cuda.is_available() and torch.cuda.get_device_name(0), "| torch", torch.__version__)
ok, why = E.available()
print("voice engine:", "ready" if ok else why)
if not ok:
    sys.exit(1)
kind = "base_small" if E.MODEL_PATHS["base_small"].exists() else "base"
w, sr = sf.read(str(ROOT / "tests" / "fixtures" / "test_voice.wav"), dtype="float32")
E.save_voice("selftest", w, sr, "Hello! Your new text to speech system is installed and working.",
             overwrite=True, build_for=kind)
t, total = time.time(), []
secs = E.stream_piece("selftest", "AI Studio is installed, and this voice is working.", kind, total.append)
el = time.time() - t
print(f"spoke {secs:.1f}s of audio in {el:.1f}s ({secs / el:.1f}x real time)")
E.delete_voice("selftest")
print("SELFTEST OK")
