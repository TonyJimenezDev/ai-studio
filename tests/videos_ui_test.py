"""Video page in headless Edge (Playwright's Chromium can't play H.264), WITHOUT the GPU: fake videos (made with
ffmpeg) and fake pictures are dropped into the scratch outputs folder, and making a video is faked by answering
/api/videos/generate in the browser. Checks: API (list, file + Range, starting picture, path traversal, bad input,
delete removes every companion file, Storage counts + Delete all), options, chips, starting picture (from your
pictures, upload, remove, from the Images viewer), the request a Make video sends, gallery, player, "Use these
settings", delete, Storage window, light/dark, phone width. Screenshots -> cache/shots/videos_*.png. Run:
  $env:PLAYWRIGHT_BROWSERS_PATH="<root>\\cache\\ms-playwright"
  .\\tests\\run_api_test.ps1 -Test videos_ui_test.py -Python cache\\pw_venv\\Scripts\\python.exe
"""
import base64
import json
import struct
import subprocess
import sys
import urllib.error
import urllib.request
import zlib
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799"
ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "cache" / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)
OUT = ROOT / "cache" / "test_scratch" / "outputs"        # run_api_test.ps1's scratch outputs
VIDS, PICS = OUT / "videos", OUT / "images"
FFMPEG = ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def http(method, path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def png(w, h, rgb):
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def mp4(path, colour, w=416, h=240):
    subprocess.run([str(FFMPEG), "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s={w}x{h}:d=1:r=24",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)], check=True)


FAKES = [("2026-01-01_120000_video.mp4", "red", "A red robot walks on a beach", "landscape", "draft", "short", True),
         ("2026-01-02_120000_video.mp4", "blue", "Blue waves roll in slowly", "portrait", "full", "normal", False)]


def make_fakes():
    VIDS.mkdir(parents=True, exist_ok=True)
    PICS.mkdir(parents=True, exist_ok=True)
    for name, colour, prompt, shape, quality, length, with_start in FAKES:
        p = VIDS / name
        mp4(p, colour, *((416, 240) if shape == "landscape" else (240, 416)))
        meta = {"prompt": prompt, "negative": "", "shape": shape, "quality": quality, "length": length,
                "width": 832, "height": 480, "frames": 49 if length == "short" else 121, "fps": 24, "steps": 20,
                "seed": 1234, "model": "Wan 2.2 TI2V-5B", "seconds": 95.0, "from_picture": with_start}
        p.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
        if with_start:
            p.with_name(p.stem + ".start.png").write_bytes(png(64, 36, (200, 60, 50)))
    (PICS / "2026-01-01_100000_green-test.png").write_bytes(png(64, 64, (40, 160, 80)))
    (PICS / "2026-01-01_100000_green-test.json").write_text(json.dumps({"prompt": "a green field"}), encoding="utf-8")


make_fakes()
print("== API")
st, _, body = http("GET", "/api/videos/info")
info = json.loads(body)
check(st == 200 and [s["key"] for s in info["shapes"]] == ["landscape", "portrait"]
      and [q["key"] for q in info["qualities"]] == ["draft", "full"] and [l["frames"] for l in info["lengths"]] == [49, 121],
      "info lists shapes, qualities, lengths")
lst = json.loads(http("GET", "/api/videos")[2])
check([v["name"] for v in lst] == [FAKES[1][0], FAKES[0][0]], "list: newest first")
check(lst[1]["start_url"] and not lst[0]["start_url"], "start_url only where a starting picture was saved")
st, h, data = http("GET", f"/api/videos/file/{FAKES[0][0]}")
check(st == 200 and h.get("content-type") == "video/mp4" and data[4:8] == b"ftyp", "video file served as video/mp4")
st, h, data = http("GET", f"/api/videos/file/{FAKES[0][0]}", headers={"Range": "bytes=0-99"})
check(st == 206 and len(data) == 100, "Range requests work (seeking in the player)")
st, h, _ = http("GET", f"/api/videos/start/{FAKES[0][0]}")
check(st == 200 and h.get("content-type") == "image/png", "starting picture served")
check(http("GET", f"/api/videos/start/{FAKES[1][0]}")[0] == 404, "no starting picture -> 404")
for bad in ("..%2F..%2Fdata%2Fcompanion.db", "x.png", "a%20b.mp4"):
    check(http("GET", f"/api/videos/file/{bad}")[0] == 404 and http("DELETE", f"/api/videos/file/{bad}")[0] in (404, 405),
          f"bad name refused: {bad}")
check((ROOT / "cache/test_scratch/data/companion.db").exists(), "path traversal deleted nothing")
# without the video engine (no comfy\ set up) every request gets 503 "not set up" before its input is looked at
ok_or = (lambda code: code) if info["available"] else (lambda code: 503)
if not info["available"]:
    print("  (video engine not set up here: bad input is answered with 503 first)")
check(http("POST", "/api/videos/generate", {"prompt": "  "})[0] == ok_or(400), "empty description refused")
check(http("POST", "/api/videos/generate", {"prompt": "x", "start_data": base64.b64encode(b"not a picture").decode()})[0] == ok_or(400),
      "a starting 'picture' that isn't one refused")
check(http("POST", "/api/videos/generate", {"prompt": "x", "start_picture": "nope.png"})[0] == ok_or(404),
      "unknown picture from the gallery refused")
cats = {c["key"]: c for c in json.loads(http("GET", "/api/storage")[2])["categories"]}
check(cats["videos"]["count"] == 2 and cats["videos"]["bytes"] > 0, f"Storage counts videos {cats['videos']}")

with sync_playwright() as pw:
    browser = pw.chromium.launch(channel="msedge", headless=True)
    errors, sent = [], []
    for scheme in ("dark", "light"):
        page = browser.new_page(viewport={"width": 1440, "height": 950}, color_scheme=scheme)
        page.on("console", lambda m: m.type == "error" and errors.append(f"{m.text} [{(m.location or {}).get('url', '')}]"))
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("response", lambda r: r.status == 404 and errors.append("404 " + r.url))
        page.on("dialog", lambda d: d.accept())
        page.goto(BASE + "/#videos")
        page.wait_for_selector('#vidGallery .vid-tile')
        if scheme == "light":
            page.wait_for_timeout(800)
            page.screenshot(path=str(SHOTS / "videos_light.png"))
            page.close()
            continue
        print("== page")
        check(page.locator('.nav-item[data-view="videos"]').is_visible(), "Video is in the sidebar")
        check(page.locator("#vidGallery .vid-tile").count() == 2, "gallery shows 2 videos")
        check(page.locator("#vidShape button").count() == 2 and page.locator("#vidLength button").count() == 2, "options shown")
        page.click('#vidQuality button[data-k="full"]')
        page.click('#vidLength button[data-k="normal"]')
        check("10 minutes" in page.text_content("#vidTime"), "time hint follows the choice (Full, 5 s)")
        page.click('#vidQuality button[data-k="draft"]')
        page.click('#vidLength button[data-k="short"]')
        page.click('#vidChips button >> nth=0')
        check("tracks" in page.input_value("#vidPrompt"), "chip adds to the description")

        print("== starting picture")
        page.click("#vidPickPicture")
        page.wait_for_selector("#vidPickerGrid .img-tile")
        page.click("#vidPickerGrid .img-tile >> nth=0")
        check(page.locator("#vidStartPreview").is_visible() and not page.locator("#vidPicker").is_visible(),
              "picked picture shows as the start")
        page.click("#vidStartClear")
        check(page.locator("#vidStartPreview").is_hidden(), "Remove clears it")
        page.set_input_files("#vidUpload", files=[{"name": "up.png", "mimeType": "image/png", "buffer": png(32, 32, (10, 20, 200))}])
        page.wait_for_selector("#vidStartPreview:not([hidden])")
        check(page.get_attribute("#vidStartPreview img", "src").startswith("data:image/png"), "uploaded picture shows as the start")

        print("== make a video (faked engine)")
        item = {**lst[1], "name": "2026-01-03_120000_video.mp4", "url": lst[1]["url"], "prompt": "faked"}

        def fake_generate(route):
            sent.append(json.loads(route.request.post_data or "{}"))
            lines = [{"type": "stage", "text": "Loading"}, {"type": "progress", "value": 10, "max": 20},
                     {"type": "progress", "value": 20, "max": 20}, {"type": "video", "item": item}, {"type": "done"}]
            route.fulfill(status=200, content_type="application/x-ndjson", body="".join(json.dumps(x) + "\n" for x in lines))
        page.route("**/api/videos/generate", fake_generate)
        page.fill("#vidPrompt", "A paper boat floats down a rainy street")
        if not info["available"]:          # no engine here: the button is off and says why; switch it on for the fake
            check(page.is_disabled("#vidGo") and "set up" in page.text_content("#vidStatus"),
                  "without the engine, Make video is off and the page says why")
            page.evaluate("document.querySelector('#vidGo').disabled = false")
        page.click("#vidGo")
        page.wait_for_function("document.querySelectorAll('#vidGallery .vid-tile').length === 3")
        page.wait_for_function("/Done/.test(document.querySelector('#vidStatus').textContent)")
        b = sent[-1] if sent else {}
        check(b.get("prompt") == "A paper boat floats down a rainy street" and b.get("quality") == "draft"
              and b.get("length") == "short" and (b.get("start_data") or "").startswith("data:image/png"),
              f"Make video sends description, options and the starting picture ({ {k: str(v)[:30] for k, v in b.items()} })")
        check(page.text_content("#vidGo").strip() == "Make video", "button is back to 'Make video'")
        page.screenshot(path=str(SHOTS / "videos_page.png"))
        page.unroute("**/api/videos/generate")
        page.reload()
        page.wait_for_selector('#vidGallery .vid-tile')

        print("== player")
        page.click(f'#vidGallery [data-name="{FAKES[0][0]}"]')
        page.wait_for_selector("#vidViewer[open]")
        page.wait_for_function("document.querySelector('#vvVideo').readyState >= 1", timeout=15000)
        check(page.text_content("#vvPrompt") == FAKES[0][2], "player shows the description")
        check(page.locator("#vvStart").is_visible(), "player shows the starting picture")
        check(page.evaluate("document.querySelector('#vvVideo').duration") > 0.5, "the video plays (Edge decodes it)")
        page.screenshot(path=str(SHOTS / "videos_viewer.png"))
        page.click("#vvReuse")
        page.wait_for_selector("#vidStartPreview:not([hidden])")
        check(page.input_value("#vidPrompt") == FAKES[0][2] and page.input_value("#vidSeed") == "1234",
              "'Use these settings' fills description, seed and the starting picture")
        page.click(f'#vidGallery [data-name="{FAKES[1][0]}"]')
        page.wait_for_selector("#vidViewer[open]")
        page.click("#vvDelete")
        page.wait_for_function(f"!document.querySelector('#vidGallery [data-name=\"{FAKES[1][0]}\"]')")
        check(not list(VIDS.glob("2026-01-02_120000_video*")), "delete removes the video and its settings file")

        print("== from the Images page")
        page.goto(BASE + "/#images")
        page.wait_for_selector("#imgGallery .img-tile")
        page.click("#imgGallery .img-tile >> nth=0")
        page.wait_for_selector("#imgViewer[open]")
        page.click("#ivVideo")
        page.wait_for_selector('[data-view="videos"]:not([hidden]) #vidStartPreview:not([hidden])')
        check(page.input_value("#vidPrompt") != "", "'Make a video from it' opens Video with the picture and its description")

        print("== Storage window")
        page.click('[data-open="storageDialog"]')
        page.wait_for_selector('.store-cat[data-kind="videos"]')
        check("1 video" in page.text_content('.store-cat[data-kind="videos"] .store-meta'), "Storage lists the video")
        page.click('.store-cat[data-kind="videos"] [data-purge="videos"]')
        page.wait_for_function("/0 videos/.test(document.querySelector('.store-cat[data-kind=videos] .store-meta').textContent)")
        check(not any(VIDS.iterdir()), "Delete all removes every video file (and starting pictures)")
        page.keyboard.press("Escape")

        print("== phone")
        page.set_viewport_size({"width": 390, "height": 844})
        make_fakes()
        page.goto(BASE + "/?phone#videos")          # a different URL, so the page really reloads
        page.wait_for_selector('#vidGallery .vid-tile')
        page.screenshot(path=str(SHOTS / "videos_phone.png"), full_page=True)
        check(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "no sideways scrolling on a phone")
        page.close()
    browser.close()
errors = [e for e in errors if "favicon.ico" not in e]     # Edge asks for a tab icon; AI Studio has none
check(not errors, f"no console errors: {errors[:3]}")
print("\nRESULT:", "PASS" if not fails else f"{len(fails)} FAILED: {fails}")
