"""Football page API, end to end, on generated test videos (never the user's footage or data).
Makes 5 small clips with ffmpeg (camera-like 1080p60 .MOV with PCM audio, a renamed copy = duplicate, a portrait
phone clip, a broken file), adds the folder, waits for previews, then checks clips, labels, duplicates, Range video,
thumbnails, reviews (+ bad input), game names, rescan (new + missing file) and "forget" — and that the original
files were never changed. Run: .\\tests\\run_api_test.ps1 -Test football_api_test.py
"""
import hashlib
import json
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799"
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "cache" / "test_scratch" / "football_src"          # run_api_test.ps1 clears cache\test_scratch
DATA = ROOT / "cache" / "test_scratch" / "data" / "football"
FF = ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def http(method, path, body=None, headers=None, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            content = r.read()
            return (r.status, dict(r.headers), content) if raw else (r.status, json.loads(content or b"null"))
    except urllib.error.HTTPError as e:
        content = e.read()
        return (e.code, dict(e.headers), content) if raw else (e.code, json.loads(content or b"null"))


def make(name, args):
    subprocess.run([str(FF), "-hide_banner", "-v", "error", "-y", *args, str(SRC / name)], check=True)


def fingerprint():
    return {p.name: (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha1(p.read_bytes()).hexdigest())
            for p in sorted(SRC.rglob("*")) if p.is_file()}


print("== test clips")
SRC.mkdir(parents=True, exist_ok=True)
(SRC / "sub").mkdir(exist_ok=True)
def cam(when, seconds=3):     # like a typical camera: 1080p 59.94 fps H.264 + PCM audio in a .MOV
    return ["-f", "lavfi", "-i", f"testsrc2=size=1920x1080:rate=60000/1001:duration={seconds}", "-f", "lavfi", "-i",
            f"sine=frequency=440:duration={seconds}", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "pcm_s16le",
            "-metadata", f"creation_time={when}", "-shortest"]


make("PIC_0011.MOV", cam("2025-09-06T15:33:08.000000Z"))
shutil.copy2(SRC / "PIC_0011.MOV", SRC / "PIC_0011_Catch_1.MOV")       # renamed copy -> duplicate
make("PIC_0064_Bigrun.MOV", cam("2025-09-13T10:18:37.000000Z", 2))
make("sub/phone.mp4", ["-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30:duration=2", "-c:v", "libx264",
                       "-preset", "ultrafast", "-metadata", "creation_time=2025-09-13T10:30:00.000000Z"])
make("sub/VID-20251003-WA0001.mp4", ["-f", "lavfi", "-i", "testsrc2=size=576x1024:rate=30:duration=1", "-c:v", "libx264",
                                      "-preset", "ultrafast"])          # WhatsApp-like: no recording time inside
(SRC / "broken.mov").write_bytes(b"\x00not a video" * 100)
before = fingerprint()
print(f"  {len(before)} files")

print("== old notes database (one mark per play) -> key moments")
import sqlite3
DATA.mkdir(parents=True, exist_ok=True)
old = sqlite3.connect(DATA / "football.db")
old.executescript("""
    CREATE TABLE collections(id TEXT PRIMARY KEY, name TEXT NOT NULL, folder TEXT NOT NULL, created_at REAL NOT NULL);
    CREATE TABLE clips(id TEXT PRIMARY KEY, collection_id TEXT NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
        path TEXT NOT NULL, name TEXT NOT NULL, label TEXT NOT NULL DEFAULT '', recorded TEXT NOT NULL DEFAULT '',
        day TEXT NOT NULL DEFAULT '', duration REAL NOT NULL DEFAULT 0, width INTEGER, height INTEGER, fps REAL,
        size INTEGER NOT NULL DEFAULT 0, mtime REAL NOT NULL DEFAULT 0, dup_of TEXT, missing INTEGER NOT NULL DEFAULT 0,
        error TEXT NOT NULL DEFAULT '');
    CREATE TABLE reviews(clip_id TEXT PRIMARY KEY REFERENCES clips(id) ON DELETE CASCADE,
        present TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '', plays TEXT NOT NULL DEFAULT '[]',
        rating INTEGER NOT NULL DEFAULT 0, keep TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
        t_in REAL, t_out REAL, spot_t REAL, spot_x REAL, spot_y REAL, updated_at REAL NOT NULL);
    INSERT INTO collections VALUES('oldfilm00001', 'Old film', 'C:\\nowhere', 1);
    INSERT INTO clips(id, collection_id, path, name, day, duration) VALUES('00000000000000aa', 'oldfilm00001', 'C:\\nowhere\\a.mov', 'a.mov', '2026-01-01', 10);
    INSERT INTO clips(id, collection_id, path, name, day, duration) VALUES('00000000000000bb', 'oldfilm00001', 'C:\\nowhere\\b.mov', 'b.mov', '2026-01-01', 10);
    INSERT INTO reviews(clip_id, present, spot_t, spot_x, spot_y, updated_at) VALUES('00000000000000aa', 'yes', 6.5, 0.25, 0.75, 1);
    INSERT INTO reviews(clip_id, present, updated_at) VALUES('00000000000000bb', 'no', 1);
    INSERT INTO clips(id, collection_id, path, name, day, duration) VALUES('00000000000000cc', 'oldfilm00001', 'C:\nowhere\c.mov', 'c.mov', '2026-01-01', 10);
    INSERT INTO reviews(clip_id, present, spot_t, spot_x, spot_y, updated_at) VALUES('00000000000000cc', 'yes', 1.5, 0.4, 0.5, 1);
""")
old.commit()
old.close()
st, d = http("GET", "/api/football/collections/oldfilm00001")
mig = {c["name"]: c["review"] for c in d["items"]}
check(mig["a.mov"]["moment_t"] == 6.5 and mig["a.mov"]["moment_x"] == 0.25 and mig["a.mov"]["spot_t"] is None,
      f"late mark became the key moment, spotlight cleared ({mig['a.mov']})")
check(mig["b.mov"]["moment_t"] is None and mig["b.mov"]["present"] == "no", "play without a mark unchanged")
check(mig["c.mov"]["spot_t"] == 1.5 and mig["c.mov"]["moment_t"] is None, f"early mark stays the spotlight ({mig['c.mov']})")
check(http("DELETE", "/api/football/collections/oldfilm00001")[0] == 200, "old test film removed")

print("== info + player")
st, info = http("GET", "/api/football/info")
check(st == 200 and info["ffmpeg"] is True, f"ffmpeg found ({info})")
st, p = http("PUT", "/api/football/player", {"name": "Test Player", "number": "#7x"})
check(st == 200 and p == {"name": "Test Player", "number": "7"}, f"player saved, number cleaned ({p})")
check(http("GET", "/api/football/info")[1]["player"]["number"] == "7", "player persists")

print("== add folder")
st, bad = http("POST", "/api/football/collections", {"folder": str(SRC / "nope")})
check(st == 400, f"missing folder refused ({st})")
st, film = http("POST", "/api/football/collections", {"folder": str(SRC), "name": "Test film"})
check(st == 200 and film["name"] == "Test film", f"film added ({st})")
fid = film["id"]
st, again = http("POST", "/api/football/collections", {"folder": str(SRC) + "\\"})
check(again.get("id") == fid, "same folder twice -> same film")
t0 = time.time()
while time.time() - t0 < 120:
    f = next(x for x in http("GET", "/api/football/collections")[1] if x["id"] == fid)
    if f["job"] and f["job"]["stage"] in ("done", "error"):
        break
    time.sleep(1)
print(f"  job {f['job']} after {time.time() - t0:.1f} s")
check(f["job"]["stage"] == "done", "preview job finished")

st, d = http("GET", f"/api/football/collections/{fid}")
items = {c["name"]: c for c in d["items"]}
print("  clips:", {k: (v["label"], v["preview"], v["day"], v["error"][:40]) for k, v in items.items()})
check(set(items) == {"PIC_0011_Catch_1.MOV", "PIC_0064_Bigrun.MOV", "phone.mp4", "VID-20251003-WA0001.mp4", "broken.mov"},
      "5 clips listed; the unnamed duplicate is hidden")
check(items["VID-20251003-WA0001.mp4"]["day"] == "2025-10-03", f"date from a WhatsApp file name ({items['VID-20251003-WA0001.mp4']['recorded']})")
check(d["duplicates"] == 1, "1 duplicate counted")
check(items["PIC_0011_Catch_1.MOV"]["label"] == "Catch 1" and items["PIC_0064_Bigrun.MOV"]["label"] == "Bigrun",
      "labels from file names")
check(items["PIC_0011_Catch_1.MOV"]["day"] == "2025-09-06" and items["PIC_0011_Catch_1.MOV"]["recorded"] == "2025-09-06 15:33:08",
      "recording time from the camera's metadata")
check(items["phone.mp4"]["width"] == 1080 and items["phone.mp4"]["height"] == 1920, "portrait size kept")
check(items["broken.mov"]["error"] != "" and not items["broken.mov"]["preview"], "broken file listed with a problem")
check(all(items[n]["preview"] and items[n]["thumb"] for n in ("PIC_0011_Catch_1.MOV", "PIC_0064_Bigrun.MOV", "phone.mp4", "VID-20251003-WA0001.mp4")),
      "previews + thumbnails made")
check(abs(items["PIC_0011_Catch_1.MOV"]["fps"] - 59.94) < 0.01, "frame rate read (59.94)")
check(d["previews"] == 4 and d["clips"] == 5, f"summary counts ({d['previews']} previews, {d['clips']} clips)")

cid = items["PIC_0011_Catch_1.MOV"]["id"]
st, h, body = http("GET", f"/api/football/clips/{cid}/video", headers={"Range": "bytes=0-99"}, raw=True)
check(st == 206 and len(body) == 100 and h.get("content-type") == "video/mp4", f"preview streams with Range ({st}, {len(body)} bytes)")
pv = DATA / "proxies" / f"{cid}.mp4"
probe = subprocess.run([str(FF).replace("ffmpeg.exe", "ffprobe.exe"), "-v", "error", "-show_entries",
                        "stream=codec_name,width,height,r_frame_rate", "-of", "compact", str(pv)], capture_output=True, text=True).stdout
check("h264" in probe and "width=1280" in probe and "height=720" in probe and "aac" in probe and "60000/1001" in probe,
      f"preview = 720p H.264 + AAC, 60 fps kept ({probe.strip()})")
pp = DATA / "proxies" / f"{items['phone.mp4']['id']}.mp4"
probe = subprocess.run([str(FF).replace("ffmpeg.exe", "ffprobe.exe"), "-v", "error", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0", str(pp)], capture_output=True, text=True).stdout.strip()
check(probe == "720,1280", f"portrait preview 720x1280 ({probe})")
st, h, body = http("GET", f"/api/football/clips/{cid}/thumb", raw=True)
check(st == 200 and body[:2] == b"\xff\xd8", "thumbnail is a JPEG")
check(http("GET", "/api/football/clips/../../x/video", raw=True)[0] == 404, "bad clip id refused")
check(http("GET", f"/api/football/clips/{items['broken.mov']['id']}/video", raw=True)[0] == 404, "no preview -> 404")

print("== reviews")
rev = {"present": "yes", "kind": "defense", "plays": ["Interception", "Big hit"], "rating": 5, "keep": "highlight",
       "notes": "Read the QB, jumped the route", "t_in": 0.5, "t_out": 2.5, "spot_t": 0.8, "spot_x": 0.42, "spot_y": 0.61,
       "moment_t": 1.9, "moment_x": 0.55, "moment_y": 0.48}
st, r = http("PUT", f"/api/football/clips/{cid}/review", rev)
check(st == 200 and r["plays"] == ["Interception", "Big hit"] and r["rating"] == 5 and r["updated_at"], "review saved")
check(http("PUT", f"/api/football/clips/{cid}/review", {**rev, "present": "maybe"})[0] == 400, "unknown choice refused")
check(http("PUT", f"/api/football/clips/{cid}/review", {**rev, "spot_x": 1.5})[0] == 400, "spot outside the picture refused")
check(http("PUT", f"/api/football/clips/{cid}/review", {**rev, "moment_y": -0.1})[0] == 400, "key moment outside the picture refused")
check(http("PUT", "/api/football/clips/0000000000000000/review", rev)[0] == 404, "unknown clip refused")
http("PUT", f"/api/football/clips/{items['phone.mp4']['id']}/review", {"present": "no", "keep": "skip"})
st, d = http("GET", f"/api/football/collections/{fid}")
got = {c["name"]: c["review"] for c in d["items"]}
check(got["PIC_0011_Catch_1.MOV"]["spot_x"] == 0.42 and got["PIC_0011_Catch_1.MOV"]["moment_t"] == 1.9
      and got["PIC_0011_Catch_1.MOV"]["notes"] == rev["notes"], "review read back (spotlight + key moment)")
check(d["reviewed"] == 2 and d["highlights"] == 1, f"counts: reviewed {d['reviewed']}, reel {d['highlights']}")

print("== games")
st, g = http("PUT", f"/api/football/collections/{fid}/games/2025-09-06", {"title": "Home vs Test High"})
check(st == 200 and http("GET", f"/api/football/collections/{fid}")[1]["games"]["2025-09-06"] == "Home vs Test High", "game name saved")
check(http("PUT", f"/api/football/collections/{fid}/games/notaday", {"title": "x"})[0] == 404, "bad day refused")

print("== rescan")
(SRC / "PIC_0064_Bigrun.MOV").rename(SRC / "moved_away.bin")          # 'missing' (not a video extension any more)
make("PIC_0100_Kickreturn.MOV", cam("2025-09-13T11:00:00.000000Z", 1))
before2 = fingerprint()
http("POST", f"/api/football/collections/{fid}/rescan")
t0 = time.time()
while time.time() - t0 < 60:
    f = next(x for x in http("GET", "/api/football/collections")[1] if x["id"] == fid)
    if f["job"]["stage"] in ("done", "error"):
        break
    time.sleep(1)
st, d = http("GET", f"/api/football/collections/{fid}")
names = {c["name"] for c in d["items"]}
check("PIC_0100_Kickreturn.MOV" in names and "PIC_0064_Bigrun.MOV" not in names, f"rescan: new clip in, missing clip out ({sorted(names)})")
check(next(c for c in d["items"] if c["name"] == "PIC_0011_Catch_1.MOV")["review"]["rating"] == 5, "reviews survive a rescan")
check(fingerprint() == before2, "original files unchanged after rescan")
after = {k: v for k, v in before2.items()}
check(all(before[k] == after[k] for k in before if k in after), "original files unchanged since the start")

print("== forget")
proxies = list((DATA / "proxies").glob("*.mp4"))
st, r = http("DELETE", f"/api/football/collections/{fid}")
check(st == 200 and r["forgot"] >= 6, f"film forgotten ({r})")
check(not list((DATA / "proxies").glob("*.mp4")) and proxies, "its previews removed")
check(fingerprint() == before2, "original files still there and unchanged")
check(http("GET", f"/api/football/collections/{fid}")[0] == 404, "film gone")

print("\nFAILED: " + "; ".join(fails) if fails else "\nALL OK")
sys.exit(1 if fails else 0)
