"""Images page in a headless browser, WITHOUT the GPU: two fake pictures are dropped into the scratch outputs folder,
then gallery, viewer, "Use these settings", delete, Storage window, chat picture rendering and light/dark are checked.
Screenshots -> cache/shots/images_*.png. Run:
  $env:PLAYWRIGHT_BROWSERS_PATH="<root>\\cache\\ms-playwright"
  .\\tests\\run_api_test.ps1 -Test images_ui_test.py -Python cache\\pw_venv\\Scripts\\python.exe
"""
import json
import sys
import time
import urllib.request
import zlib
import struct
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799"
ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "cache" / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)
PICS = ROOT / "cache" / "test_scratch" / "outputs" / "images"     # run_api_test.ps1's scratch outputs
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


def png(w, h, rgb):
    """A plain PNG without any imaging library."""
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


fake = [("2026-01-01_120000_red-test.png", (200, 60, 50), 832, 1216, "portrait",
         "A red test square for the gallery, portrait shape"),
        ("2026-01-01_120100_blue-test.png", (50, 80, 200), 1024, 1024, "square", "A blue test square")]


def make_fakes():
    PICS.mkdir(parents=True, exist_ok=True)
    for name, rgb, w, h, size, prompt in fake:
        (PICS / name).write_bytes(png(w // 8, h // 8, rgb))
        (PICS / name).with_suffix(".json").write_text(json.dumps(
            {"prompt": prompt, "negative": "text", "size": size, "width": w, "height": h, "quality": "quick",
             "steps": 12, "guidance": 4.5, "seed": 4242, "model": "FLUX.2 [klein] 9B", "seconds": 33.3}),
            encoding="utf-8")
        time.sleep(0.05)


make_fakes()

print("== API")
info = http("GET", "/api/images/info")
check(info["available"], f"picture engine available ({info.get('reason') or 'ok'})")
check([s["key"] for s in info["sizes"]] == ["square", "portrait", "landscape", "wide"], "4 shapes")
lst = http("GET", "/api/images")
check(len(lst) == 2 and lst[0]["name"].startswith("2026-01-01_120100"), "gallery lists both, newest first")
st = {c["key"]: c for c in http("GET", "/api/storage")["categories"]}
check(st.get("images", {}).get("count") == 2, "Storage window counts the pictures")
try:
    urllib.request.urlopen(BASE + "/api/images/file/..%5Cconfig.yaml", timeout=10)
    check(False, "path tricks refused")
except urllib.error.HTTPError as e:
    check(e.code == 404, "path tricks refused")

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for scheme in ("dark", "light"):
        make_fakes()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme=scheme)
        page = ctx.new_page()
        errors = []
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        page.goto(BASE + "/#images")
        page.wait_for_selector("#imgGallery .img-tile")
        time.sleep(0.5)
        print(f"== Images page ({scheme})")
        check(page.is_visible("section[data-view=images]"), "Images page shows on #images")
        check(page.evaluate("document.querySelector('.nav-item[data-view=images]').classList.contains('active')"),
              "sidebar item active")
        check(page.locator("#imgSize button").count() == 4 and page.locator("#imgQuality button").count() == 3
              and page.locator("#imgCount button").count() == 4, "shape / quality / count buttons")
        check(page.locator("#imgChips button").count() == 8, "8 description helpers")
        check(page.locator("#imgGallery .img-tile").count() == 2, "2 pictures in the gallery")
        check("Non-Commercial" in page.inner_text("#imgLicence"), "licence note shown")
        check("off" in page.inner_text("#imgEngine"), "engine shown as off")
        page.screenshot(path=str(SHOTS / f"images_page_{scheme}.png"), full_page=True)
        if scheme == "dark":
            page.click("#imgGo")
            check("Describe the picture first" in page.inner_text("#imgStatus"), "empty description is refused nicely")
            page.click("#imgSize button[data-k=portrait]")
            check(page.get_attribute("#imgSize button[data-k=portrait]", "aria-checked") == "true", "shape can be picked")
            page.fill("#imgPrompt", "a lighthouse")
            page.click("#imgChips button:has-text('Full body')")
            check(page.input_value("#imgPrompt").startswith("a lighthouse, full body shot"), "helper adds to the description")
            # viewer
            page.click("#imgGallery .img-tile >> nth=1")
            page.wait_for_selector("#imgViewer[open]")
            check("red test square" in page.inner_text("#ivPrompt"), "viewer shows the description")
            check("seed 4242" in page.inner_text("#ivMeta") and "832 × 1216" in page.inner_text("#ivMeta"),
                  "viewer shows size and seed")
            check(page.get_attribute("#ivDownload", "download") == fake[0][0], "download keeps the file name")
            page.screenshot(path=str(SHOTS / "images_viewer_dark.png"))
            page.click("#ivReuse")
            time.sleep(0.4)
            check(not page.is_visible("#imgViewer"), "viewer closes on 'Use these settings'")
            check(page.input_value("#imgPrompt").startswith("A red test square") and page.input_value("#imgSeed") == "4242"
                  and page.input_value("#imgNegative") == "text", "settings copied into the form")
            # delete one
            page.click("#imgGallery .img-tile >> nth=0")
            page.wait_for_selector("#imgViewer[open]")
            page.click("#ivDelete")
            time.sleep(0.6)
            check(page.locator("#imgGallery .img-tile").count() == 1, "delete removes the picture")
            check(len(http("GET", "/api/images")) == 1, "…and its file")
            # pictures in chat
            html = page.evaluate("""extrasHTML({tools: [{name: 'generate_image', args: {description: 'red'},
                result: '[picture] /api/images/file/2026-01-01_120000_red-test.png\\nThe picture was made'}]})""")
            check('<img src="/api/images/file/2026-01-01_120000_red-test.png"' in html, "chat shows a made picture")
            html = page.evaluate("""extrasHTML({tools: [{name: 'generate_image', args: {}, result: 'Tool generate_image failed: x'}]})""")
            check("picture failed" in html, "chat shows a failed picture as a red chip")
            # storage window + delete all
            page.click("[data-open=storageDialog]")
            page.wait_for_selector(".store-cat[data-kind=images]")
            check("1 picture" in page.inner_text(".store-cat[data-kind=images]"), "Storage window lists Pictures")
            page.screenshot(path=str(SHOTS / "images_storage_dark.png"))
            page.click(".store-cat[data-kind=images] [data-purge=images]")
            time.sleep(0.8)
            check(len(http("GET", "/api/images")) == 0, "Delete all removes the pictures")
            page.click("#storageDialog [data-close]")
            time.sleep(0.4)
            check(page.locator("#imgGallery .img-tile").count() == 0, "gallery updates after Delete all")
            # phone width
            page.set_viewport_size({"width": 390, "height": 844})
            time.sleep(0.4)
            page.screenshot(path=str(SHOTS / "images_phone_dark.png"), full_page=True)
            check(page.evaluate("document.documentElement.scrollWidth <= 400"), "no sideways scrolling on a phone")
        check(not errors, f"no console errors ({scheme}): {errors[:3]}")
        ctx.close()
    browser.close()

print("RESULT:", "PASS" if not fails else f"FAIL ({len(fails)}): " + "; ".join(fails))
sys.exit(1 if fails else 0)
