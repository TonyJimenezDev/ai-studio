"""Football page in a real browser (Microsoft Edge, headless, throwaway profile — Playwright's own Chromium can't play
H.264), on generated test clips only. Checks: empty state, add a folder, list + game days, playback, frame steps,
spotlight click, keyboard review (Y/H/4/I/O, arrows), chips, notes autosave, game name, filters, speed, player
number on the badge, light + dark screenshots -> cache/shots/football_*.png. Run:
  $env:PLAYWRIGHT_BROWSERS_PATH="<root>\\cache\\ms-playwright"
  .\\tests\\run_api_test.ps1 -Test football_ui_test.py -Python cache\\pw_venv\\Scripts\\python.exe
"""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799"
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "cache" / "test_scratch" / "football_ui_src"
SHOTS = ROOT / "cache" / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)
FF = ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def http(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"null")


def clip(name, when, seconds, colour):
    subprocess.run([str(FF), "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=size=1920x1080:rate=60000/1001:duration={seconds}", "-f", "lavfi", "-i",
                    f"color=c={colour}:size=300x300:rate=60000/1001:duration={seconds}", "-f", "lavfi", "-i",
                    f"sine=frequency=330:duration={seconds}", "-filter_complex", "[0][1]overlay=200:300",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "pcm_s16le", "-metadata", f"creation_time={when}",
                    "-shortest", str(SRC / name)], check=True)


SRC.mkdir(parents=True, exist_ok=True)
clip("PIC_0016.MOV", "2025-09-06T16:03:19.000000Z", 4, "navy")
clip("PIC_0061_Kickreturn.MOV", "2025-09-13T09:59:56.000000Z", 3, "gold")
clip("PIC_0079_Int.MOV", "2025-09-13T11:11:58.000000Z", 3, "red")


def review_of(name):
    films = http("GET", "/api/football/collections")
    d = http("GET", f"/api/football/collections/{films[0]['id']}")
    return next(c for c in d["items"] if c["name"] == name)["review"]


with sync_playwright() as pw:
    browser = pw.chromium.launch(channel="msedge", headless=True)
    for scheme in ("dark", "light"):
        print(f"== {scheme}")
        page = browser.new_page(viewport={"width": 1500, "height": 980}, color_scheme=scheme)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/#football")
        page.wait_for_selector("#fbEmpty:not([hidden]), #fbMain:not([hidden])", timeout=15000)
        if scheme == "dark":
            check(page.is_visible("#fbEmpty") and "folder" in page.inner_text("#fbEmpty"), "empty state invites to add a folder")
            page.screenshot(path=str(SHOTS / "football_empty.png"))
            page.click("[data-fb-add]")
            page.fill("#fbAddFolder", str(SRC) + "_missing")
            page.click("#fbAddForm button[type=submit]")
            page.wait_for_function("document.querySelector('#fbAddStatus').textContent.includes('not found')", timeout=10000)
            check(True, "missing folder message shown")
            page.fill("#fbAddFolder", str(SRC))
            page.fill("#fbAddName", "UI test film")
            page.click("#fbAddForm button[type=submit]")
            page.wait_for_selector("#fbMain:not([hidden])", timeout=15000)
            page.wait_for_function("document.querySelectorAll('.fb-clip .fb-thumb[style]').length === 3", timeout=90000)
            check(True, "3 clips with thumbnails after previews were made")
            page.fill("#fbPlayerName", "Test")
            page.fill("#fbPlayerNum", "7")
            page.press("#fbPlayerNum", "Tab")
            page.wait_for_function("document.querySelector('#fbPresentQ').textContent.includes('#7')", timeout=5000)
            check(True, "player name + number in the question")
        else:
            page.wait_for_selector(".fb-clip", timeout=15000)

        check(len(page.query_selector_all(".fb-day")) == 2, "clips grouped into 2 game days")
        # play the first clip
        page.click(".fb-clip[data-id] >> nth=0")
        page.wait_for_function("document.querySelector('#fbVideo').readyState >= 2", timeout=15000)
        page.click("#fbPlay")
        page.wait_for_timeout(700)
        t = page.evaluate("document.querySelector('#fbVideo').currentTime")
        check(t > 0.2, f"video plays in the browser (t={t:.2f})")
        page.click("#fbPlay")
        page.keyboard.press("ArrowRight")
        t2 = page.evaluate("document.querySelector('#fbVideo').currentTime")
        check(abs(t2 - t) > 0.005 and page.evaluate("document.querySelector('#fbVideo').paused"), f"frame step ({t:.3f} -> {t2:.3f})")

        if scheme == "dark":
            # spotlight: click on the coloured square (overlay at 200..500 x 300..600 of 1920x1080)
            box = page.eval_on_selector("#fbSpot", "c => { const r = c.getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; }")
            vb = page.evaluate("(() => { const v = document.querySelector('#fbVideo'); const W = v.clientWidth, H = v.clientHeight, s = Math.min(W / v.videoWidth, H / v.videoHeight); return {x: (W - v.videoWidth * s) / 2, y: (H - v.videoHeight * s) / 2, w: v.videoWidth * s, h: v.videoHeight * s}; })()")
            check(page.get_attribute("#fbMarkMode [data-v=spot]", "aria-checked") == "true", "new clip: clicks mark the spotlight")
            page.mouse.click(box["x"] + vb["x"] + vb["w"] * 350 / 1920, box["y"] + vb["y"] + vb["h"] * 450 / 1080)
            check(page.get_attribute("#fbMarkMode [data-v=moment]", "aria-checked") == "true", "after the spotlight: next click = key moment")
            for _ in range(20):
                page.keyboard.press("ArrowRight")
            page.mouse.click(box["x"] + vb["x"] + vb["w"] * 1500 / 1920, box["y"] + vb["y"] + vb["h"] * 300 / 1080)
            page.keyboard.press("y")
            page.keyboard.press("h")
            page.keyboard.press("4")
            page.keyboard.press("i")
            page.keyboard.press("Shift+ArrowRight")
            page.keyboard.press("o")
            page.click("#fbKind [data-v=defense]")
            page.click("#fbPlays [data-play='Big hit']")
            page.fill("#fbNotes", "Corner blitz, drove the tackle into the lead blocker")
            page.wait_for_function("document.querySelector('#fbSaved').textContent === 'Saved'", timeout=5000)
            page.wait_for_timeout(300)
            r = review_of("PIC_0016.MOV")
            print("  saved:", r)
            check(r["present"] == "yes" and r["keep"] == "highlight" and r["rating"] == 4 and r["kind"] == "defense",
                  "keyboard + buttons saved (Y, H, 4, Defense)")
            check(r["plays"] == ["Big hit"] and r["notes"].startswith("Corner blitz"), "chip + notes saved")
            check(abs(r["spot_x"] - 350 / 1920) < 0.02 and abs(r["spot_y"] - 450 / 1080) < 0.02,
                  f"spotlight spot where clicked ({r['spot_x']:.3f}, {r['spot_y']:.3f})")
            check(r["moment_t"] is not None and r["moment_t"] > r["spot_t"] and abs(r["moment_x"] - 1500 / 1920) < 0.02
                  and abs(r["moment_y"] - 300 / 1080) < 0.02, f"key moment saved later in the play ({r['moment_t']}, {r['moment_x']})")
            check(r["t_in"] is not None and r["t_out"] is not None and r["t_out"] > r["t_in"], f"trim saved ({r['t_in']} -> {r['t_out']})")
            row = page.inner_text(".fb-clip.cur")
            check("#7" in row and "REEL" in row.upper(), f"row shows #7 + reel badge ({row!r})")
            check(page.is_visible(".fb-marks .fb-trim") and page.is_visible(".fb-marks .fb-spotmark") and page.is_visible(".fb-marks .fb-momentmark"),
                  "trim, spotlight and key-moment marks on the timeline")
            check("Key moment at" in page.inner_text("#fbMomentInfo"), "key moment shown in the form")
            # spotlight drawn at the spot time
            page.evaluate("(() => { const v = document.querySelector('#fbVideo'); v.currentTime = %f; })()" % r["spot_t"])
            page.wait_for_timeout(400)
            lit = page.evaluate("""(() => { const c = document.querySelector('#fbSpot'); const g = c.getContext('2d');
                const d = g.getImageData(0, 0, c.width, c.height).data; let n = 0;
                for (let i = 0; i < d.length; i += 4) if (d[i] > 200 && d[i + 1] > 170 && d[i + 2] < 120 && d[i + 3] > 100) n++;
                return n; })()""")
            check(lit > 50, f"spotlight ring drawn ({lit} px)")
            page.evaluate("(() => { const v = document.querySelector('#fbVideo'); v.currentTime = %f; })()" % r["moment_t"])
            page.wait_for_timeout(400)
            mint = page.evaluate("""(() => { const c = document.querySelector('#fbSpot'); const g = c.getContext('2d');
                const d = g.getImageData(0, 0, c.width, c.height).data; let n = 0;
                for (let i = 0; i < d.length; i += 4) if (d[i] < 120 && d[i + 1] > 170 && d[i + 2] > 130 && d[i + 3] > 100) n++;
                return n; })()""")
            check(mint > 50, f"key-moment ring drawn ({mint} px)")
            page.screenshot(path=str(SHOTS / "football_review_dark.png"))
            # game name
            page.fill(".fb-day input >> nth=0", "Home vs Test High")
            page.press(".fb-day input >> nth=0", "Tab")
            page.wait_for_timeout(500)
            films = http("GET", "/api/football/collections")
            check(http("GET", f"/api/football/collections/{films[0]['id']}")["games"].get("2025-09-06") == "Home vs Test High", "game name saved")
            # next clip with the keyboard, then skip it
            page.focus("#fbPlay")
            page.keyboard.press("ArrowDown")
            page.wait_for_function("document.querySelector('#fbClipName').textContent.includes('PIC_0061')", timeout=5000)
            check(True, "Down arrow -> next clip")
            page.keyboard.press("x")
            page.wait_for_function("document.querySelector('#fbSaved').textContent === 'Saved'", timeout=5000)
            check(review_of("PIC_0061_Kickreturn.MOV")["keep"] == "skip", "X = skip saved")
            # filters
            page.click("#fbFilter [data-v=highlight]")
            check(len(page.query_selector_all(".fb-clip")) == 1, "Reel filter shows 1 clip")
            page.click("#fbFilter [data-v=todo]")
            check(len(page.query_selector_all(".fb-clip")) == 1, "To review shows 1 clip")
            page.click("#fbFilter [data-v=all]")
            # speed
            page.click("#fbSpeed [data-v='0.5']")
            check(page.evaluate("document.querySelector('#fbVideo').playbackRate") == 0.5, "half speed")
            page.click("#fbSpeed [data-v='1']")
            check("1 of 3 reviewed" not in page.inner_text("#fbCounts") and "2 of 3 reviewed" in page.inner_text("#fbCounts"),
                  f"counts ({page.inner_text('#fbCounts')})")
        else:
            page.click(".fb-clip[data-id] >> nth=0")
            page.wait_for_timeout(600)
            page.screenshot(path=str(SHOTS / "football_review_light.png"))
            check(page.is_visible("#fbNotes") and page.input_value("#fbNotes").startswith("Corner blitz"), "notes still there after reload")
        check(not errors, f"no page errors {errors}")
        page.close()
    # narrow window
    page = browser.new_page(viewport={"width": 900, "height": 900}, color_scheme="dark")
    page.goto(BASE + "/#football")
    page.wait_for_selector(".fb-clip", timeout=15000)
    page.screenshot(path=str(SHOTS / "football_narrow.png"), full_page=False)
    page.close()
    browser.close()

print("\nFAILED: " + "; ".join(fails) if fails else "\nALL OK")
sys.exit(1 if fails else 0)
