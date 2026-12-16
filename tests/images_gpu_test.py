"""Real pictures on the GPU through a scratch server (run_api_test.ps1). Needs the graphics card free; the chat parts
need Ollama (start it with _ollama.bat first and close it afterwards).

Checks: a first picture (cold engine), two more (warm), Stop in the middle, VRAM peak and what the idle engine keeps,
"Improve description", the chat tool (a personality makes a picture), a spoken reply right after a picture, and
closing the engine. Run:  .\\tests\\run_api_test.ps1 -Test images_gpu_test.py
"""
import json
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799"
ROOT = Path(__file__).resolve().parents[1]
PICS = ROOT / "cache" / "test_scratch" / "outputs" / "images"
fails, timings = [], {}


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def http(method, path, body=None, raw=None, params="", timeout=900):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(BASE + path + params, data=data, method=method,
                                 headers={} if raw is not None else {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"null")


def stream(path, body, stop_after=None):
    """POST and read NDJSON events. stop_after(ev) -> True closes the connection (like pressing Stop)."""
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    evs = []
    with urllib.request.urlopen(req, timeout=1800) as r:
        for line in r:
            if line.strip():
                ev = json.loads(line)
                ev["_t"] = time.time()
                evs.append(ev)
                if stop_after and stop_after(ev):
                    break
    return evs


def vram_mb() -> int:
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout
    return int(out.strip().splitlines()[0])


class Peak(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.peak, self.run_flag = 0, True

    def run(self):
        while self.run_flag:
            self.peak = max(self.peak, vram_mb())
            time.sleep(0.5)


def png_size(p: Path):
    b = p.read_bytes()[:24]
    return int.from_bytes(b[16:20], "big"), int.from_bytes(b[20:24], "big")


meta = http("GET", "/api/meta")
ollama_ok = meta["ollama_ok"]
print("Ollama running:", ollama_ok)
before = vram_mb()
print("VRAM used before:", before, "MB")

print("== 1. first picture (engine cold)")
pk = Peak(); pk.start()
t0 = time.time()
evs = stream("/api/images/generate", {"prompt": "a red apple on a wooden kitchen table, soft window light, photo",
                                      "size": "square", "quality": "quick", "count": 1})
timings["first_picture_s"] = round(time.time() - t0, 1)
imgs = [e for e in evs if e["type"] == "image"]
errs = [e for e in evs if e["type"] == "error"]
check(not errs, f"no error {errs[:1]}")
check(len(imgs) == 1, "one picture arrives")
check(any(e["type"] == "progress" for e in evs), "step-by-step progress arrives")
check(evs and evs[-1]["type"] == "done", "stream ends with done")
print("   stages:", [e["text"] for e in evs if e["type"] == "stage"])
if imgs:
    f = PICS / imgs[0]["item"]["name"]
    check(f.is_file() and png_size(f) == (1024, 1024), "PNG saved at 1024 x 1024")
    check(f.with_suffix(".json").is_file(), "settings saved next to it")
    words = [w for w in imgs[0]["item"].get("prompt", "").lower().split() if len(w) > 3]
    check(f.name.endswith("_picture.png") and not any(w in f.name.lower() for w in words),
          f"plain file name, no words of the description ({f.name})")
    data = f.read_bytes()
    check(b"tEXt" not in data and not any(w.encode() in data.lower() for w in words[:3]), "no prompt inside the PNG")
    timings["first_paint_s"] = imgs[0]["item"]["seconds"]

print("== 2. two portrait pictures (engine warm)")
t0 = time.time()
evs = stream("/api/images/generate", {"prompt": "full body character reference of a young woman in a green travel "
                                                "cloak, standing, plain light grey background",
                                      "size": "portrait", "quality": "normal", "count": 2, "seed": 777})
timings["two_normal_portraits_s"] = round(time.time() - t0, 1)
imgs = [e for e in evs if e["type"] == "image"]
check(len(imgs) == 2, "two pictures arrive")
check([i["item"]["seed"] for i in imgs] == [777, 778], "seeds 777 and 778")
for i in imgs:
    check(png_size(PICS / i["item"]["name"]) == (832, 1216), f"{i['item']['name']} is 832 x 1216")
timings["normal_paint_s"] = [i["item"]["seconds"] for i in imgs]
pk.run_flag = False; pk.join()
timings["vram_peak_mb"] = pk.peak
time.sleep(3)
idle = vram_mb()
timings["vram_idle_engine_mb"] = idle
print(f"   VRAM peak {pk.peak} MB, with the idle engine {idle} MB (before: {before} MB)")
check(pk.peak < 12000, "no VRAM overflow (peak below 12 GB)")

print("== 3. Stop in the middle")
t0 = time.time()
evs = stream("/api/images/generate", {"prompt": "a lighthouse on a cliff in a storm", "quality": "best"},
             stop_after=lambda e: e["type"] == "progress" and e["value"] >= 3)
freed = False
for _ in range(30):
    time.sleep(1)
    if not http("GET", "/api/images/info")["engine_busy"]:
        freed = True
        break
check(freed, f"engine free again {round(time.time() - t0, 1)} s after Stop")
n_before = len(http("GET", "/api/images"))
evs = stream("/api/images/generate", {"prompt": "a small blue bird on a branch", "quality": "quick"})
check(any(e["type"] == "image" for e in evs), "next picture works after a Stop")
check(len(http("GET", "/api/images")) == n_before + 1, "the stopped picture wasn't saved")

if ollama_ok:
    print("== 4. Improve description")
    t0 = time.time()
    r = http("POST", "/api/images/improve", {"text": "knight, rainy castle"})
    timings["improve_s"] = round(time.time() - t0, 1)
    print("   ->", r["prompt"][:200])
    check(len(r["prompt"]) > 60 and "knight" in r["prompt"].lower(), "a longer description that keeps the idea")

    print("== 5. a personality makes a picture in the chat")
    mia = next(p for p in http("GET", "/api/personas")["personas"] if p["id"] == "mia")
    http("PUT", "/api/personas/mia", {**mia, "tools": sorted(set(mia["tools"]) | {"generate_image"})})
    t0 = time.time()
    evs = stream("/api/chat", {"persona_id": "mia", "message": "Please make me a picture of a small wooden cabin in "
                                                               "a snowy forest at dusk."})
    timings["chat_picture_s"] = round(time.time() - t0, 1)
    tools = [e for e in evs if e["type"] == "tool" and e["name"] == "generate_image"]
    check(any(e["type"] == "tool_start" and e["name"] == "generate_image" for e in evs), "tool_start event")
    check(len(tools) == 1 and "/api/images/file/" in tools[0]["result"], "the picture tool ran and returned a URL")
    check(any(e["type"] == "token" for e in evs) and evs[-1]["type"] == "done", "the reply finished normally")
    if tools:
        print("   description written by the model:", tools[0]["args"].get("description", "")[:200])
    conv = next(e["id"] for e in evs if e["type"] == "conversation")
    msgs = http("GET", f"/api/conversations/{conv}")["messages"]
    check(any(t["name"] == "generate_image" for m in msgs for t in (m.get("meta") or {}).get("tools", [])),
          "the picture is stored with the message (shows again after reload)")

    print("== 6. a spoken reply right after a picture (voice model comes back)")
    http("POST", "/api/voices/upload", raw=(ROOT / "tests" / "fixtures" / "test_voice.wav").read_bytes(),
         params="?name=zz%20Ryan&transcript=Hello!%20Your%20new%20text%20to%20speech%20system%20is%20installed%20and%20working.&language=english&replace=true")
    mia = next(p for p in http("GET", "/api/personas")["personas"] if p["id"] == "mia")
    http("PUT", "/api/personas/mia", {**mia, "voice": "zz Ryan"})
    http("PUT", "/api/settings", {"voice_quality": "high"})
    t0 = time.time()
    evs = stream("/api/chat", {"persona_id": "mia", "message": "Say hi in one short sentence.", "speak": True})
    audio = [e for e in evs if e["type"] == "audio"]
    check(len(audio) > 0, "speech arrives after a picture")
    if audio:
        timings["first_audio_after_picture_s"] = round(audio[0]["_t"] - t0, 1)
    check(not [e for e in evs if e["type"] == "error"], "no error in the spoken reply")
else:
    print("== 4-6 skipped: Ollama isn't running")

print("== 7. close the engine")
time.sleep(5)
r = http("POST", "/api/images/engine/stop")
check(r["ok"] and not http("GET", "/api/images/info")["engine_running"], "engine closes on request")
print("TIMINGS:", json.dumps(timings))
print("RESULT:", "PASS" if not fails else f"FAIL ({len(fails)}): " + "; ".join(fails))
sys.exit(1 if fails else 0)
