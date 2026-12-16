"""Storage: delete single generated files and whole groups (scratch data via run_api_test.ps1)."""
import json, sqlite3, sys, time
from pathlib import Path
import urllib.error, urllib.request
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799"
ROOT = Path(__file__).resolve().parents[1]
fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def req(method, path, body=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    r = urllib.request.Request(BASE + path, data, method=method, headers={} if raw is not None else {"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=600) as x:
        txt = x.read()
    try:
        return json.loads(txt or b"null")
    except ValueError:   # NDJSON stream
        return [json.loads(l) for l in txt.decode().splitlines() if l.strip()]


def status(path, method="DELETE"):
    try:
        urllib.request.urlopen(urllib.request.Request(BASE + path, method=method), timeout=30)
        return 200
    except urllib.error.HTTPError as e:
        return e.code


def counts():
    return {c["key"]: c["count"] for c in req("GET", "/api/storage")["categories"]}


GENERATED = ("scripts", "conversations", "designs", "other", "speech", "images")
SECRET = b"ZEBRA-SECRET-4417"
DB = ROOT / "cache/test_scratch/data/companion.db"


def seed_chat():
    """A chat with a recognisable secret, written straight into the scratch database (no Ollama needed)."""
    c = sqlite3.connect(DB)
    c.execute("INSERT INTO conversations(id, persona_id, title, created_at, updated_at) VALUES ('zzsecret','mia','t',0,0)")
    for i in range(20):
        c.execute("INSERT INTO messages(conversation_id, role, content, created_at) VALUES ('zzsecret','user',?,0)",
                  ((SECRET.decode() + " ") * 40,))
    c.commit()
    c.close()


def secret_copies():
    return sum(p.read_bytes().count(SECRET) for p in (DB, Path(str(DB) + "-wal")) if p.exists())


print("== make some audio")
req("POST", "/api/voices/upload?name=zz%20Store&transcript=Hello!%20Your%20new%20text%20to%20speech%20system%20is%20installed%20and%20working.&language=english&replace=true",
    raw=(ROOT / "tests/fixtures/test_voice.wav").read_bytes())
for i in range(2):
    req("POST", "/api/studio/read", {"voice": "zz Store", "text": f"Reading number {i + 1}. Short and sweet."})
req("POST", "/api/studio/scene", {"script": "Ann: Hi there.\nBob: Hello!", "cast": {"Ann": "zz Store", "Bob": "zz Store"}})
for i in range(2):
    req("POST", "/api/voices/design", {"description": "Calm young man, soft voice.", "text": f"Testing design {i}.", "language": "english"})
req("POST", "/api/speak", {"text": "A spoken chat reply for the cache.", "voice": "zz Store"})
seed_chat()
req("POST", "/api/memories", {"text": SECRET.decode() + " likes tea"})
req("POST", "/api/documents/upload?name=zz_notes.txt", raw=b"private notes " + SECRET)
c = counts()
check(c["chats"] == 1 and c["memories"] == 1 and c["documents"] == 1, f"chats/memories/documents counted {c}")
check(c["scripts"] == 2 and c["conversations"] == 1 and c["designs"] == 2 and c["speech"] >= 1, f"storage counts {c}")

print("== safety")
check(status("/api/outputs/../data/companion.db") == 404, "can't delete outside outputs (path traversal)")
job = next((ROOT / "cache/test_scratch/outputs/scripts").glob("*/part_*.wav"), None)
if job:
    check(status("/api/outputs/scripts/" + job.parent.name + "/" + job.name) == 404, "can't delete a piece inside a job folder")

with sync_playwright() as pw:
    b = pw.chromium.launch()
    page = b.new_page(viewport={"width": 1440, "height": 900}, color_scheme="dark")
    errors = []
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: d.accept())
    page.goto(BASE + "/#read")
    page.wait_for_selector("#readRecent .recent-item")
    check(page.locator("#readRecent .recent-item").count() == 2, "Read aloud recent list shows 2")

    print("== delete one from the Recent list")
    page.click("#readRecent .recent-item >> nth=0 >> .del")
    page.wait_for_function("document.querySelectorAll('#readRecent .recent-item').length === 1")
    check(counts()["scripts"] == 1, "one reading deleted (file + its folder)")
    check(len([p for p in (ROOT / "cache/test_scratch/outputs/scripts").iterdir()]) == 2, "only 1 wav + 1 folder left on disk")

    print("== Storage window")
    page.click('[data-open="storageDialog"]')
    page.wait_for_selector('.store-cat[data-kind="designs"]')
    time.sleep(0.5)
    page.screenshot(path=str(ROOT / "cache/shots_storage.png"))
    page.click('.store-cat[data-kind="designs"] .store-toggle')
    page.wait_for_selector('.store-cat[data-kind="designs"] .store-items .recent-item')
    check(page.locator('.store-cat[data-kind="designs"] .recent-item').count() == 2, "designs list shows 2 previews")
    page.click('.store-cat[data-kind="designs"] .recent-item >> nth=0 >> .del')
    page.wait_for_function("document.querySelectorAll('.store-cat[data-kind=designs] .recent-item').length === 1")
    check(counts()["designs"] == 1 and len(list((ROOT / "cache/test_scratch/outputs/designs").glob("*.json"))) == 1,
          "one design preview deleted (wav + json)")
    page.screenshot(path=str(ROOT / "cache/shots_storage_open.png"))

    print("== Delete all (one group), then Delete everything")
    page.click('.store-cat[data-kind="speech"] [data-purge="speech"]')
    page.wait_for_function("/0 replies/.test(document.querySelector('.store-cat[data-kind=speech] .store-meta').textContent)")
    check(counts()["speech"] == 0 and counts()["scripts"] == 1, "spoken replies cleared, others kept")
    page.click("#purgeAllBtn")
    page.wait_for_function("document.querySelector('#purgeAllBtn').disabled")
    check(all(counts()[k] == 0 for k in GENERATED), f"everything generated cleared: {counts()}")
    c = counts()
    check(c["chats"] == 1 and c["memories"] == 1 and c["documents"] == 1, f"'Delete everything' kept chats/memories/documents {c}")
    check("zz Store" in [v["name"] for v in req("GET", "/api/voices")], "saved voice untouched")

    print("== privacy: delete all chats / memories / documents")
    check(page.locator("#purgeAllBtn").is_disabled(), "'Delete everything' is off when only chats/memories/documents are left")
    for kind in ("chats", "memories", "documents"):
        page.click(f'.store-cat[data-kind="{kind}"] [data-purge="{kind}"]')
        page.wait_for_function(f"document.querySelector('.store-cat[data-kind={kind}] [data-purge]').disabled")
    c = counts()
    check(c["chats"] == 0 and c["memories"] == 0 and c["documents"] == 0, f"all three deleted {c}")
    check(not list((ROOT / "cache/test_scratch/documents").rglob("*.txt")), "document file deleted from disk")
    check(secret_copies() == 0, f"deleted text is gone from the database file + journal ({secret_copies()} copies left)")
    page.screenshot(path=str(ROOT / "cache/shots_storage_privacy.png"))
    check(not errors, f"no console errors: {errors[:3]}")
    b.close()

print("== deleting a voice clears it from personalities")
mia = next(p for p in req("GET", "/api/personas")["personas"] if p["id"] == "mia")
req("PUT", "/api/personas/mia", {**mia, "voice": "zz Store"})
r = req("DELETE", "/api/voices/zz%20Store")
mia = next(p for p in req("GET", "/api/personas")["personas"] if p["id"] == "mia")
check(r.get("personas_cleared") == ["Mia"] and mia["voice"] == "", f"Mia back to text only ({r.get('personas_cleared')}, voice={mia['voice']!r})")
print("\nRESULT:", "PASS" if not fails else f"{len(fails)} FAILED: {fails}")
