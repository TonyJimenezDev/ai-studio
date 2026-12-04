"""READ-ONLY browser pass over the user's real data (no messages sent, nothing saved). Screenshots -> cache/shots/real_*.png"""
import sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = sys.argv[1]
SHOTS = Path(__file__).resolve().parents[1] / "cache" / "shots"
fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


with sync_playwright() as pw:
    b = pw.chromium.launch()
    for scheme in ("dark", "light"):
        page = b.new_page(viewport={"width": 1440, "height": 900}, color_scheme=scheme)
        errors = []
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("request", lambda r: r.method not in ("GET", "HEAD") and errors.append(f"unexpected {r.method} {r.url}"))
        page.goto(BASE + "/#chat")
        page.wait_for_selector("#personaSelect option", state="attached")
        ids = page.eval_on_selector_all("#personaSelect option", "els => els.map(e => e.value)")
        for pid in ids:
            page.select_option("#personaSelect", pid)
            time.sleep(0.6)
            page.screenshot(path=str(SHOTS / f"real_{pid}_{scheme}.png"))
        check(len(ids) >= 1, f"personas: {ids}")
        pic = page.evaluate("(state.personas.find(p => p.image_url) || {}).id")
        if not pic:
            print("  (no personality with a picture; skipping picture checks)")
            pic = ids[0]
        page.select_option("#personaSelect", pic)
        time.sleep(0.5)
        check(page.locator("#portrait img").count() >= 1, f"{pic}: picture shows in the companion panel")
        page.click('[data-open="personaDialog"]')
        page.click(f'#personaList [data-pid="{pic}"]')
        time.sleep(0.8)
        check(page.evaluate("document.querySelector('#appearance').classList.contains('has-pic')"), "editor shows picture mode")
        page.screenshot(path=str(SHOTS / f"real_editor_{pic}_{scheme}.png"))
        page.keyboard.press("Escape")
        page.click('[data-open="memoriesDialog"]')
        time.sleep(0.6)
        check(page.locator("#memoryList li").count() >= 1, "memories dialog lists memories")
        page.screenshot(path=str(SHOTS / f"real_memories_{scheme}.png"))
        page.keyboard.press("Escape")
        page.click('[data-open="docsDialog"]')
        time.sleep(0.6)
        page.screenshot(path=str(SHOTS / f"real_docs_{scheme}.png"))
        page.keyboard.press("Escape")
        for view in ("voices", "read", "scenes"):
            page.click(f'.nav-item[data-view="{view}"]')
            time.sleep(0.5)
        check(not errors, f"no console errors / no writes ({scheme}): {errors[:3]}")
        page.close()
    b.close()
print("\nRESULT:", "PASS" if not fails else f"{len(fails)} FAILED: {fails}")
