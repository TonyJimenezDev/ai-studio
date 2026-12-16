"""Real videos on the GPU through a scratch server (run_api_test.ps1). Needs the graphics card free and the Wan 2.2 5B
files in comfy\\ComfyUI\\models (README "Video"). Ollama isn't needed.

Checks: a Draft 2 s clip from text (cold engine) and one from a starting picture (warm), a Full 2 s clip, Stop in the
middle, VRAM peak, what's saved (MP4 without the prompt inside, settings file, starting picture, no description words
in the file name), the engine's input folder emptied, speech right after a video, closing the engine. Run:
  .\\tests\\run_api_test.ps1 -Test videos_gpu_test.py
"""
import json
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import zlib
import base64
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799"
ROOT = Path(__file__).resolve().parents[1]
VIDS = ROOT / "cache" / "test_scratch" / "outputs" / "videos"
INPUT = ROOT / "cache" / "comfy_input"
fails, timings = [], {}


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def http(method, path, body=None, timeout=900):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"null")


def stream(body, stop_after_step=None):
    """POST /api/videos/generate; returns (events, seconds). stop_after_step closes the connection (= Stop)."""
    req = urllib.request.Request(BASE + "/api/videos/generate", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    events, t0 = [], time.time()
    with urllib.request.urlopen(req, timeout=3600) as r:
        for line in r:
            if not line.strip():
                continue
            ev = json.loads(line)
            events.append(ev)
            print(f"    {time.time() - t0:6.1f}s {json.dumps(ev)[:150]}", flush=True)
            if stop_after_step and ev.get("type") == "progress" and ev.get("value", 0) >= stop_after_step:
                break
    return events, time.time() - t0


peak = [0]


def sampler(stop):
    while not stop.is_set():
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10).stdout
            peak[0] = max(peak[0], int(out.split()[0]))
        except Exception:
            pass
        stop.wait(1)


def png_gradient(w=640, h=368):
    """A sunset-like gradient picture (no imaging library needed)."""
    rows = []
    for y in range(h):
        t = y / h
        rgb = bytes((int(250 - 120 * t), int(150 - 100 * t), int(60 + 120 * t)))
        rows.append(b"\x00" + rgb * w)
    raw = b"".join(rows)
    def chunk(tag, d):
        return struct.pack(">I", len(d)) + tag + d + struct.pack(">I", zlib.crc32(tag + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def saved_ok(item, words):
    p = VIDS / item["name"]
    data = p.read_bytes() if p.exists() else b""
    check(data[4:8] == b"ftyp", f"{item['name']} is an MP4 ({len(data) // 1024} KB)")
    check(all(w.lower() not in item["name"].lower() for w in words), "no words of the description in the file name")
    check(all(w.encode() not in data for w in words) and b"class_type" not in data, "no prompt or workflow inside the MP4")
    check(p.with_suffix(".json").exists(), "settings saved next to it")


stop_ev = threading.Event()
threading.Thread(target=sampler, args=(stop_ev,), daemon=True).start()
info = http("GET", "/api/videos/info")
check(info["available"], f"video engine available ({info.get('reason')})")

print("== Draft 2 s from text (cold engine)")
words = ["lighthouse", "seagulls"]
ev, secs = stream({"prompt": "A white lighthouse on a rocky coast, seagulls fly past, waves crash below, the camera "
                             "slowly pushes in, golden hour light", "quality": "draft", "length": "short", "seed": 7})
timings["draft_2s_cold_s"] = round(secs, 1)
items = [e["item"] for e in ev if e["type"] == "video"]
check(not [e for e in ev if e["type"] == "error"], f"no error {[e for e in ev if e['type'] == 'error']}")
check(len(items) == 1 and items[0]["width"] == 832 and items[0]["frames"] == 49, "one 832 x 480, 49-frame video")
check(any(e["type"] == "progress" for e in ev), "step-by-step progress arrives")
if items:
    saved_ok(items[0], words)

print("== Draft 2 s from a starting picture (warm engine)")
ev, secs = stream({"prompt": "The sun slowly sets and the sky darkens, gentle drifting clouds", "quality": "draft",
                   "length": "short", "seed": 8,
                   "start_data": "data:image/png;base64," + base64.b64encode(png_gradient()).decode()})
timings["draft_2s_picture_s"] = round(secs, 1)
items = [e["item"] for e in ev if e["type"] == "video"]
check(len(items) == 1 and items[0].get("from_picture") and items[0].get("start_url"), "video from the picture, start saved")
if items:
    saved_ok(items[0], ["sun", "clouds"])
    check(len(list(VIDS.glob(Path(items[0]["name"]).stem + ".start.*"))) == 1, "starting picture kept next to the video")
check(not [p for p in INPUT.rglob("*") if p.is_file()], "the engine's input folder was emptied after the job")

print("== Full 2 s")
ev, secs = stream({"prompt": "A red paper boat floats down a rainy street gutter, close-up, raindrops", "quality": "full",
                   "length": "short", "seed": 9})
timings["full_2s_s"] = round(secs, 1)
items = [e["item"] for e in ev if e["type"] == "video"]
check(len(items) == 1 and items[0]["width"] == 1280 and items[0]["height"] == 704, "one 1280 x 704 video")
timings["vram_peak_mb"] = peak[0]
check(peak[0] < 12288, f"no VRAM overflow (peak {peak[0]} MB)")

print("== Stop in the middle")
before = set(p.name for p in VIDS.glob("*.mp4"))
ev, _ = stream({"prompt": "A cat walks across a kitchen floor", "quality": "full", "length": "normal"}, stop_after_step=3)
t0 = time.time()
free = False
while time.time() - t0 < 120:
    i = http("GET", "/api/videos/info")
    if not i["engine_busy"]:
        free = True
        break
    time.sleep(1)
timings["free_after_stop_s"] = round(time.time() - t0, 1)
check(free, f"engine free again {timings['free_after_stop_s']} s after Stop")
time.sleep(2)
check(set(p.name for p in VIDS.glob("*.mp4")) == before, "the stopped video wasn't saved")

print("== speech right after a video")
urllib.request.urlopen(urllib.request.Request(
    BASE + "/api/voices/upload?name=zz%20Video&transcript=Hello!%20Your%20new%20text%20to%20speech%20system%20is%20installed%20and%20working.&language=english&replace=true",
    data=(ROOT / "tests/fixtures/test_voice.wav").read_bytes(), method="POST"), timeout=300).read()
voices = http("GET", "/api/voices")
if voices:
    t0 = time.time()
    r = urllib.request.urlopen(urllib.request.Request(BASE + "/api/speak", data=json.dumps(
        {"text": "Speech after a video works.", "voice": voices[0]["name"]}).encode(), method="POST",
        headers={"Content-Type": "application/json"}), timeout=300)
    first = None
    for line in r:
        if line.strip() and first is None:
            first = time.time() - t0
    timings["speech_after_video_s"] = round(first or -1, 1)
    check(first is not None, "speech arrives after a video")
else:
    print("  (no saved voice in the scratch data: speech check skipped)")

print("== close the engine")
r = http("POST", "/api/images/engine/stop")
check(r.get("ok"), "engine closes on request")
stop_ev.set()
print("TIMINGS:", json.dumps(timings))
print("\nRESULT:", "PASS" if not fails else f"{len(fails)} FAILED: {fails}")
