"""Browser test of the voice-creation flows + High quality speech, on scratch data (run via run_api_test.ps1).
No autoplay flag: audio must work from real clicks. Fake microphone via Chromium flags."""
import json, sys, time
from pathlib import Path
import urllib.request
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799"
ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "test_voice.wav"
SHOTS = ROOT / "cache" / "shots"; SHOTS.mkdir(parents=True, exist_ok=True)
fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as r:
        return json.loads(r.read())


def put(path, body):
    req = urllib.request.Request(BASE + path, json.dumps(body).encode(), method="PUT", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def voices():
    return [v["name"] for v in get("/api/voices")]


put("/api/settings", {"voice_quality": "high"})
with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark", permissions=["microphone"])
    page = ctx.new_page()
    errors = []
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: d.accept())
    page.goto(BASE + "/#voices")
    page.wait_for_selector("#dLang option", state="attached")

    print("== Voices: describe -> create -> save")
    page.click("#dIdeas button >> nth=0")
    page.click("#dCreate")
    page.wait_for_selector("#createPlayer .player", timeout=240000)
    check(not page.is_disabled("#saveVoice"), "Save enabled after a design preview")
    page.fill("#saveName", "zz Narrator")
    page.click("#saveVoice")
    page.wait_for_function("document.querySelector('#createStatus').classList.contains('good') && /Saved|saved/.test(document.querySelector('#createStatus').textContent)", timeout=120000)
    page.wait_for_selector('.voice-card[data-voice="zz Narrator"]', timeout=10000)
    check("zz Narrator" in voices(), "designed voice saved and listed")
    page.screenshot(path=str(SHOTS / "flow_design_saved.png"))

    print("== Voices: record with (fake) microphone")
    page.click('.tab[data-tab="record"]')
    page.click("#recBtn")
    time.sleep(4)
    page.click("#recBtn")
    page.wait_for_selector("#createPlayer .player", timeout=10000)
    check("Recording" in page.text_content("#recInfo"), f"recording captured: {page.text_content('#recInfo')!r}")
    page.check("#rNoText")
    page.fill("#saveName", "zz Mic")
    page.click("#saveVoice")
    page.wait_for_selector('.voice-card[data-voice="zz Mic"]', timeout=120000)
    check("zz Mic" in voices(), "recorded voice saved (no transcript mode)")

    print("== Voices: upload a file")
    page.set_input_files("#recFile", str(FIXTURE))
    page.wait_for_selector("#createPlayer .player", timeout=10000)
    page.uncheck("#rNoText")
    page.fill("#rText", "Hello! Your new text to speech system is installed and working.")
    page.fill("#saveName", "zz Upload")
    page.click("#saveVoice")
    page.wait_for_selector('.voice-card[data-voice="zz Upload"]', timeout=120000)
    check("zz Upload" in voices(), "uploaded voice saved")

    print("== Persona editor: design a voice and use it")
    page.click('.nav-item[data-view="chat"]')
    page.select_option("#personaSelect", "sage")
    page.click('[data-open="personaDialog"]')
    page.wait_for_selector('#personaList [data-pid="sage"].active')
    page.click("#pVoiceNew")
    page.fill("#pdDesc", "Calm older woman, low warm voice, measured and thoughtful.")
    page.click("#pdCreate")
    page.wait_for_selector("#pdUse:not([disabled])", timeout=240000)
    page.click("#pdUse")
    page.wait_for_function("/given to/.test(document.querySelector('#pdStatus').textContent)", timeout=120000)
    sage = next(p for p in get("/api/personas")["personas"] if p["id"] == "sage")
    check(sage.get("voice") == "Sage" and page.input_value("#pVoice") == "Sage", f"Sage now speaks with voice {sage.get('voice')!r}")
    page.screenshot(path=str(SHOTS / "flow_persona_voice.png"))
    page.keyboard.press("Escape")

    print("== Voice mode switch (clicks)")
    if not page.evaluate("document.querySelector('#speakToggle').classList.contains('on')"):
        page.click("#speakToggle")
    page.click('[data-quality="fast"]')
    page.wait_for_function("document.querySelector('[data-quality=fast]').getAttribute('aria-checked') === 'true'", timeout=10000)
    check(get("/api/meta")["voice_quality"] == "fast" and "fast voice" in page.text_content("#modelBadge"), f"Fast saved, badge: {page.text_content('#modelBadge')!r}")
    page.click('[data-quality="high"]')
    page.wait_for_function("document.querySelector('[data-quality=high]').getAttribute('aria-checked') === 'true'", timeout=10000)
    check(get("/api/meta")["voice_quality"] == "high", "High saved again")

    print("== High quality chat turn (no autoplay flag)")
    check(page.get_attribute('[data-quality="high"]', "aria-checked") == "true", "High quality selected")
    if not page.evaluate("document.querySelector('#speakToggle').classList.contains('on')"):
        page.click("#speakToggle")
    page.fill("#input", "Hello Sage, introduce yourself in two short sentences.")
    page.keyboard.press("Enter")
    try:
        page.wait_for_selector("#companion.speaking", timeout=180000)
        check(True, "speech plays in High quality mode")
    except Exception:
        check(False, "speech plays in High quality mode")
        print("   state:", page.evaluate("""() => ({cls: document.querySelector('#companion').className, speak: state.speak,
            voice: persona().voice, persona: state.personaId, streaming: !!state.streaming, status: document.querySelector('#status').textContent,
            last: [...document.querySelectorAll('.msg-row')].slice(-2).map(r => r.className + ': ' + r.textContent.trim().slice(0, 120))})"""))
    page.wait_for_function("!document.querySelector('#companion').classList.contains('speaking')", timeout=180000)

    print("== Play button: replay, then Stop")
    page.click(".msg-row.assistant [data-act=play] >> nth=-1")
    page.wait_for_selector("#companion.speaking", timeout=120000)
    check(True, "Play replays the message")
    time.sleep(0.5)
    page.click(".msg-row.assistant [data-act=play] >> nth=-1")
    time.sleep(0.6)
    check("speaking" not in page.get_attribute("#companion", "class"), "Stop silences it")
    check(not errors, f"no console errors: {errors[:3]}")
    ctx.close()
    browser.close()

for v in ("zz Narrator", "zz Mic", "zz Upload", "Sage"):
    try:
        urllib.request.urlopen(urllib.request.Request(BASE + "/api/voices/" + urllib.request.quote(v), method="DELETE"), timeout=30)
    except Exception:
        pass
print("\nRESULT:", "PASS" if not fails else f"{len(fails)} FAILED: {fails}")
