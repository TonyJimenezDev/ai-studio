"""Headless browser check of the UI against a running test server (scratch data). Saves screenshots to cache/shots.
Run with the playwright venv:  cache\\pw_venv\\Scripts\\python.exe tests\\ui_test.py http://127.0.0.1:8799"""
import json, sys, time
from pathlib import Path
import urllib.request
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799"
ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "cache" / "shots"; SHOTS.mkdir(parents=True, exist_ok=True)
fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def http(method, path, body=None, raw=None, params=""):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(BASE + path + params, data=data, method=method,
                                 headers={} if raw is not None else {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read() or b"null")


# test fixtures through the API: a voice for Mia
http("POST", "/api/voices/upload", raw=(ROOT / "tests" / "fixtures" / "test_voice.wav").read_bytes(),
     params="?name=zz%20Ryan&transcript=Hello!%20Your%20new%20text%20to%20speech%20system%20is%20installed%20and%20working.&language=english&replace=true")
mia = next(p for p in http("GET", "/api/personas")["personas"] if p["id"] == "mia")
http("PUT", "/api/personas/mia", {**mia, "voice": "zz Ryan"})
http("PUT", "/api/settings", {"voice_quality": "fast"})

with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
    for scheme in ("dark", "light"):
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme=scheme)
        page = ctx.new_page()
        errors = []
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/#chat")
        page.wait_for_selector("#personaSelect option", state="attached")
        page.select_option("#personaSelect", "mia")
        time.sleep(1)
        page.screenshot(path=str(SHOTS / f"chat_empty_{scheme}.png"))
        if scheme == "dark":
            print("== chat with speech")
            page.click("#speakToggle")
            check(page.evaluate("document.querySelector('#speakToggle').classList.contains('on')"), "speaker toggle turns on")
            page.fill("#input", "Hi Mia! Say hello to me in two short sentences.")
            page.keyboard.press("Enter")
            page.wait_for_selector(".msg-row.assistant .msg-actions", timeout=120000)
            try:
                page.wait_for_selector("#companion.speaking", timeout=60000)
                check(True, "companion switches to speaking while audio plays")
                time.sleep(1.2)
                page.screenshot(path=str(SHOTS / "chat_speaking_dark.png"))
            except Exception:
                check(False, "companion switches to speaking while audio plays")
            page.wait_for_function("!document.querySelector('#companion').classList.contains('speaking')", timeout=120000)
            check(True, "speaking ends")
            check(page.locator(".msg-row.assistant [data-act=play]").count() >= 1, "Play button on the reply")
            page.screenshot(path=str(SHOTS / "chat_after_dark.png"))
        for view in ("voices", "read", "scenes"):
            page.click(f'.nav-item[data-view="{view}"]')
            time.sleep(0.8)
            if view == "voices":
                check(page.locator(".voice-card").count() >= 1, "voice library lists voices")
            if view == "scenes" and scheme == "dark":
                page.click("#sceneFind")
                page.wait_for_selector(".cast-row")
                rows = page.locator(".cast-row")
                check(rows.count() == 3, f"scene cast found {rows.count()} characters")
                for i in range(rows.count()):
                    page.locator(".cast-row select").nth(i).select_option("zz Ryan")
                page.click("#sceneGo")
                page.wait_for_selector("#scenePlayer .player", timeout=240000)
                check(True, "scene performed and player shown")
                time.sleep(1)
            if view == "read" and scheme == "dark":
                page.fill("#readText", "This is a short test. It has two sentences.\n\nAnd a second paragraph.")
                page.click("#readGo")
                page.wait_for_selector("#readPlayer .player", timeout=240000)
                check(True, "read aloud produced a player")
                time.sleep(1)
            page.screenshot(path=str(SHOTS / f"{view}_{scheme}.png"), full_page=False)
        if scheme == "dark":
            page.click('.nav-item[data-view="chat"]')
            page.click('[data-open="personaDialog"]')
            time.sleep(0.8)
            check(page.input_value("#pVoice") == "zz Ryan", "persona editor shows Mia's voice")
            page.click("#pVoiceNew")
            page.screenshot(path=str(SHOTS / "persona_voice_dark.png"))
            page.keyboard.press("Escape")
        page.set_viewport_size({"width": 420, "height": 860})
        page.click('.nav-item[data-view="chat"]')
        time.sleep(0.6)
        page.screenshot(path=str(SHOTS / f"phone_chat_{scheme}.png"))
        wide = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
        check(not wide, f"no sideways scroll at 420px ({scheme})")
        check(not errors, f"no console errors ({scheme}): {errors[:3]}")
        ctx.close()
    browser.close()

http("DELETE", "/api/voices/zz%20Ryan")
print("\nRESULT:", "PASS" if not fails else f"{len(fails)} FAILED: {fails}")
