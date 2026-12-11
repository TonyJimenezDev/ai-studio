"""Reel builder (app/football_reel.py) on generated clips — no server, no GPU, never the user's footage.
A plain green "field" with a moving white box, so the yellow rings and the gold REPLAY tag can be found by colour.
Checks: spotlight on the first frame of the trim (freeze + ring), untrimmed play runs to the clip end, key-moment ring
without a spotlight, replay tag + ring, portrait phone clip cropped to 16:9, total length, audio track.
Run: .venv\\Scripts\\python.exe tests\\football_reel_check.py
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import football_reel as fr  # noqa: E402

WORK = ROOT / "cache" / "test_scratch_reel"
FF = ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
FP = ROOT / "tools" / "ffmpeg" / "bin" / "ffprobe.exe"
fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def clip(name, w, h, seconds, rate="60000/1001"):
    bw, bh = int(w * 0.04), int(h * 0.1)
    subprocess.run([str(FF), "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c=0x2e7d32:s={w}x{h}:r={rate}:d={seconds}", "-f", "lavfi", "-i",
                    f"color=c=white:s={bw}x{bh}:r={rate}:d={seconds}", "-filter_complex",
                    f"[0][1]overlay=x='{w * 0.2:.0f}+t*{w * 0.08:.1f}':y={h * 0.45:.0f}",
                    "-c:v", "libx264", "-preset", "ultrafast", str(WORK / name)], check=True)


def frame(video, t):
    out = WORK / f"f_{t:.2f}.png"
    subprocess.run([str(FF), "-hide_banner", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
                    str(out)], check=True)
    from PIL import Image
    return Image.open(out).convert("RGB")


def count(img, test, box=None):
    import numpy as np
    a = np.asarray(img.crop(box) if box else img).astype(int)
    return int(test(a[..., 0], a[..., 1], a[..., 2]).sum())


yellow = lambda r, g, b: (r > 220) & (g > 180) & (b < 110)            # ring (255, 210, 63)
gold = lambda r, g, b: (r > 210) & (g > 150) & (g < 215) & (b < 90)           # REPLAY tag (242, 182, 50)

if WORK.exists():
    shutil.rmtree(WORK)
WORK.mkdir(parents=True)
clip("cam.mov", 1920, 1080, 6)
clip("phone.mp4", 576, 1024, 4, "30")
clip("capture.mp4", 1530, 800, 3, "30")     # like a screen recording of a web player: wider than 16:9

plays = [
    # 1: spotlight exactly on the trim start (the bug the user found), key moment with replay
    fr.Play(path=str(WORK / "cam.mov"), duration=6.0, t_in=1.0, spot=(1.0, 0.28, 0.5), moment=(3.0, 0.44, 0.5),
            caption="TEST PLAY ONE", subcaption="JV · TEST", replay=True, number="21"),
    # 2: only a key moment, untrimmed -> starts 5 s before it, runs to the clip end, ring at normal speed
    fr.Play(path=str(WORK / "cam.mov"), duration=6.0, moment=(4.0, 0.52, 0.5), caption="TEST PLAY TWO", number="21"),
    # 3: portrait phone clip cropped to a 16:9 band, spotlight
    fr.Play(path=str(WORK / "phone.mp4"), duration=4.0, spot=(1.0, 0.3, 0.5), number="21",
            crop=(0, 350, 576, 324), source_size=(576, 1024)),
    # 4: wide screen recording, bottom 50 px cut (player timer), fitted whole with a blurred fill; spotlight on the box
    fr.Play(path=str(WORK / "capture.mp4"), duration=3.0, spot=(1.0, (0.2 * 1530 + 0.08 * 1530 * 1.0 + 0.02 * 1530) / 1530,
            (0.45 * 800 + 0.05 * 800) / 800), number="21", crop=(0, 0, 1530, 750), source_size=(1530, 800)),
]
title = [("TEST TITLE", 100, "bold"), ("#7", 50, "gold")]
end = [("TEST END", 90, "bold")]
out = WORK / "reel.mp4"
res = fr.build(plays, out, title, end)
print(" ", json.dumps(res))
probe = json.loads(subprocess.run([str(FP), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(out)],
                                  capture_output=True, text=True).stdout)
dur = float(probe["format"]["duration"])
kinds = sorted(s["codec_type"] for s in probe["streams"])
check(kinds == ["audio", "video"], f"video + audio tracks ({kinds})")
check(abs(dur - res["seconds"]) < 0.35, f"length matches the plan ({dur:.2f} s vs {res['seconds']} s)")
# expected timeline
t_title = 3.5
p1_a = 0.05 + 1.1                      # first frame, then the 1.1 s freeze
p1_b = 6.0 - 1.05                      # rest of the clip (runs to the end)
p1_r = (min(6.0, 3.0 + 1.0) - (3.0 - 1.3)) / 0.4
p1 = p1_a + p1_b + p1_r
p3 = 4.0 + 1.1
check(abs(res["seconds"] - (t_title + p1 + 6.0 + p3 + 3.0 + 1.1 + 4.5)) < 0.3, "play lengths: untrimmed plays run to the clip end")

f = frame(out, t_title + 0.6)          # play 1 frozen at the snap: ring + darkened frame
check(count(f, yellow) > 800, f"play 1: spotlight ring on the first frame ({count(f, yellow)} px)")
check(sum(f.getpixel((60, 60))) < sum((46, 125, 50)) - 40, "play 1: frame darkened around the spotlight")
check(count(f, lambda r, g, b: (r > 240) & (g > 240) & (b > 240), (40, 900, 900, 1040)) > 200, "play 1: caption shown")
f = frame(out, t_title + p1_a + p1_b + 0.6)   # replay starts
check(count(f, gold, (30, 30, 400, 130)) > 600, f"play 1: REPLAY tag ({count(f, gold, (30, 30, 400, 130))} px)")
f = frame(out, t_title + p1_a + p1_b + (3.0 - 1.7) / 0.4)
check(count(f, yellow) > 800, "play 1: ring at the key moment in the replay")
f = frame(out, t_title + p1 + (4.0 - 0.0) - 0.3)  # play 2: ring shortly before its key moment
check(count(f, yellow) > 800, f"play 2: ring at the key moment without a spotlight ({count(f, yellow)} px)")
f = frame(out, t_title + p1 + 1.5)
check(count(f, yellow, (0, 0, 1920, 850)) < 50, "play 2: no ring long before the key moment (caption area ignored)")
f = frame(out, t_title + p1 + 6.0 + 1.0 + 0.5)    # play 3 frozen
check(count(f, yellow) > 800, "play 3: phone clip cropped to 16:9 with its spotlight")
t4 = t_title + p1 + 6.0 + p3 + 0.0 + 0.6          # play 4 frozen at its spotlight (s = 0, freeze at 1.0)
f = frame(out, t4 + 1.0)
import numpy as np
a = np.asarray(f).astype(int)
ox, oy, fw, fh = fr._placement(plays[3], fr.Style())
check(oy > 40 and fh < 1080, f"play 4: wide clip fitted whole (picture {fw:.0f}x{fh:.0f}, bands {oy:.0f} px)")
band = a[5:int(oy) - 5, 200:1700]
check(band[..., 1].mean() > 25 and band[..., 1].mean() > band[..., 0].mean(), f"play 4: bands filled with the blurred picture (green {band[..., 1].mean():.0f})")
x, y = fr._to_frame(plays[3], plays[3].spot[1], plays[3].spot[2], fr.Style())
r = int(1080 * 0.075)
ring = count(f, yellow, (int(x - r - 12), int(y - r - 12), int(x + r + 12), int(y + r + 12)))
check(ring > 600, f"play 4: ring drawn around the player's position ({ring} px at {x:.0f},{y:.0f})")
box = a[int(y) - 10:int(y) + 10, int(x) - 10:int(x) + 10]
check(box.mean() > 150, f"play 4: the player (white box) is inside the ring (brightness {box.mean():.0f})")
check(frame(out, dur - 1.0).getpixel((960, 540))[2] > 30, "end card at the end")

print("== vertical short")
sh = fr.render_short(plays[0], WORK / "short.mp4", [("HOOK", 90, "bold")], [("NAME  #7", 60, "bold")], [("END", 90, "bold")])
pr = json.loads(subprocess.run([str(FP), "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                                str(WORK / "short.mp4")], capture_output=True, text=True).stdout)
v = next(s for s in pr["streams"] if s["codec_type"] == "video")
check((v["width"], v["height"]) == (1080, 1920), f"short is 1080x1920 ({v['width']}x{v['height']})")
check(abs(float(pr["format"]["duration"]) - sh["seconds"]) < 0.35, f"short length matches ({pr['format']['duration']} vs {sh['seconds']})")
fs = frame(WORK / "short.mp4", 0.6)
check(count(fs, yellow, (0, 640, 1080, 1248)) > 150, "short: spotlight ring inside the video band")
check(count(fs, lambda r, g, b: (r > 240) & (g > 240) & (b > 240), (0, 0, 1080, 600)) > 500, "short: hook text above the band")
fr_ = frame(WORK / "short.mp4", (plays[0].spot[0] - 1.0) + 1.1 + (6.0 - 1.05) + (3.0 - 1.7) / 0.4)
check(count(fr_, yellow) > 1500, "short: full-height replay with the ring at the key moment")
multi = fr.render_short([(plays[1], [("FIRST PLAY", 40, "gold")]), (plays[0], [("SECOND PLAY", 40, "gold")])],
                        WORK / "short_multi.mp4", [("HOOK", 90, "bold")], [("NAME", 60, "bold")], None)
md = float(json.loads(subprocess.run([str(FP), "-v", "error", "-print_format", "json", "-show_format", str(WORK / "short_multi.mp4")],
                                     capture_output=True, text=True).stdout)["format"]["duration"])
check(multi["plays"] == 2 and abs(md - multi["seconds"]) < 0.35, f"multi-play short: 2 plays, length {md:.2f} vs {multi['seconds']}")
fm = frame(WORK / "short_multi.mp4", 1.0)
check(count(fm, gold, (0, 480, 1080, 640)) > 200, "multi-play short: the play's own line above the band")

print("== camera pan, breakdown arrows, story cards")
import numpy as np  # noqa: E402
from PIL import Image, ImageFilter  # noqa: E402
rng = np.random.default_rng(7)
Image.fromarray(rng.integers(0, 255, (1080, 2400), dtype=np.uint8)).filter(ImageFilter.GaussianBlur(3)).convert("RGB") \
    .save(WORK / "texture.png")
subprocess.run([str(FF), "-hide_banner", "-v", "error", "-y", "-loop", "1", "-framerate", "60000/1001", "-t", "4", "-i",
                str(WORK / "texture.png"), "-vf", r"crop=1920:1080:x='min(t*120\,480)':y=0", "-c:v", "libx264",
                "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(WORK / "pan.mp4")], check=True)
dx, dy, q = fr.camera_shift(fr.Play(path=str(WORK / "pan.mp4"), duration=4.0), 0.5, 2.5, fr.Style(), WORK)
check(abs(dx + 240) < 25 and abs(dy) < 10 and q > 0.12,
      f"camera_shift: a 240 px pan to the right is found ({dx:.0f}, {dy:.0f}, match {q:.2f})")
bd = WORK / "bd.mp4"
n = fr.render_breakdown_freeze(plays[0], bd, WORK, "HEADER", "START", "END", fr.Style(), seconds=3.0)
check(count(frame(bd, 0.4), yellow, (640, 470, 870, 600)) < 50, "breakdown: no arrow before it starts to grow")
check(count(frame(bd, 2.9), yellow, (640, 470, 870, 600)) > 600, "breakdown: arrow drawn from the ring to the key-moment spot")
bv = WORK / "bdv.mp4"
fr.render_breakdown_freeze(plays[0], bv, WORK, "", "START", "END", fr.Style(), seconds=3.0, vertical=True,
                           hook=[("HOOK", 90, "bold")])
pv = json.loads(subprocess.run([str(FP), "-v", "error", "-print_format", "json", "-show_streams", str(bv)],
                               capture_output=True, text=True).stdout)["streams"][0]
check((pv["width"], pv["height"]) == (1080, 1920) and count(frame(bv, 2.9), yellow) > 4000,
      f"breakdown vertical: 1080x1920, full-screen ring + arrow ({pv['width']}x{pv['height']})")
try:
    fr.render_breakdown_freeze(plays[0], WORK / "bdw.mp4", WORK, "", "A", "B", fr.Style(), end_xy=(1850, 540), vertical=True)
    check(False, "breakdown vertical refuses an arrow wider than the window")
except ValueError:
    check(True, "breakdown vertical refuses an arrow wider than the window")
sc = WORK / "card.mp4"
fr.render_story_card(sc, [("CHAPTER", 110, "gold"), ("A LINE", 60, "bold")], 2.0, fr.Style(), plays[0], 1.0, WORK)
check(count(frame(sc, 1.0), gold, (560, 340, 1360, 740)) > 800, "story card: gold chapter text over the slowed clip")
fr.join([sc, bd], WORK / "joined.mp4")
pj = json.loads(subprocess.run([str(FP), "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                                str(WORK / "joined.mp4")], capture_output=True, text=True).stdout)
check(abs(float(pj["format"]["duration"]) - (2.0 + n)) < 0.3 and any(s["codec_type"] == "audio" for s in pj["streams"]),
      f"join: parts back to back ({float(pj['format']['duration']):.2f} s vs {2.0 + n:.2f}) + audio track")

print("\nFAILED: " + "; ".join(fails) if fails else "\nALL OK")
sys.exit(1 if fails else 0)
