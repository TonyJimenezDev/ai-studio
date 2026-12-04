"""End-to-end API test against a running server (default http://127.0.0.1:8799) started with scratch data:
    set AI_STUDIO_DATA_DIR / AI_STUDIO_PERSONA_DIR to a scratch folder (see tests/run_api_test.ps1).
Creates voices named 'zz ...' and deletes them at the end."""
import json, sys, time
from pathlib import Path
import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799"
ROOT = Path(__file__).resolve().parents[1]
c = httpx.Client(base_url=BASE, timeout=600)
fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def stream(path, body, stop_after_audio=None):
    t0, evs, marks = time.time(), [], {}
    with c.stream("POST", path, json=body) as r:
        if r.status_code != 200:
            return [{"type": "http_error", "status": r.status_code, "body": r.read().decode()[:300]}], {}
        for line in r.iter_lines():
            if not line.strip():
                continue
            e = json.loads(line)
            e["_t"] = round(time.time() - t0, 1)
            evs.append(e)
            marks.setdefault(e["type"], e["_t"])
            if stop_after_audio and sum(x["type"] == "audio" for x in evs) >= stop_after_audio:
                break
    return evs, marks


print("== basics")
meta = c.get("/api/meta").json(); check(meta["ollama_ok"], f"Ollama connected, models {meta['models']}")
st = c.get("/api/voice/status").json(); check(st["available"], f"voice available ({st['reason'] or 'ok'}), fast={st['fast_available']}")
ps = c.get("/api/personas").json(); check(len(ps["personas"]) >= 1, f"personas: {[p['name'] for p in ps['personas']]}")
check(c.get("/").status_code == 200, "UI served at /")

print("== voices")
wav = (ROOT / "tests" / "fixtures" / "test_voice.wav").read_bytes()
r = c.post("/api/voices/upload", params={"name": "zz Ryan", "transcript": "Hello! Your new text to speech system is installed and working.",
                                          "language": "english", "replace": True}, content=wav)
check(r.status_code == 200, f"upload voice: {r.json()}")
r = c.post("/api/voices/upload", params={"name": "zz bad"}, content=b"not audio")
check(r.status_code == 400, f"bad audio rejected: {r.json().get('detail', '')[:60]}")
t = time.time()
r = c.post("/api/voices/design", json={"description": "Warm, friendly young woman, calm and clear.",
                                       "text": "Hi! It's so nice to finally talk to you. How was your day?", "language": "english"})
check(r.status_code == 200, f"design preview {time.time() - t:.1f}s: {r.json()}")
design_id = r.json().get("id")
check(c.get(r.json()["url"]).status_code == 200, "design preview audio is served")
r = c.post("/api/voices/from-design", json={"id": design_id, "name": "zz Mia", "replace": True})
check(r.status_code == 200, f"save designed voice: {r.json().get('message')}")
names = [v["name"] for v in c.get("/api/voices").json()]
check({"zz Ryan", "zz Mia"} <= set(names), f"voice list: {names}")

print("== persona voice")
mia = next(p for p in ps["personas"] if p["id"] == "mia")
r = c.put("/api/personas/mia", json={**mia, "voice": "zz Mia"})
check(r.status_code == 200 and r.json()["voice"] == "zz Mia", "persona voice saved")

for quality in ("high", "fast"):
    print(f"== chat + speech ({quality})")
    c.put("/api/settings", json={"voice_quality": quality})
    evs, m = stream("/api/chat", {"persona_id": "mia", "message": "Hey Mia! Tell me in two or three sentences what you did this weekend.",
                                  "speak": True})
    types = [e["type"] for e in evs]
    audio = [e for e in evs if e["type"] == "audio"]
    notices = [e["text"] for e in evs if e["type"] == "notice"]
    errs = [e for e in evs if e["type"] in ("error", "http_error")]
    check(not errs, f"no errors {errs}")
    check("text_done" in types and audio and types[-1] == "done",
          f"first token {m.get('token')}s, text done {m.get('text_done')}s, first audio {m.get('audio')}s, "
          f"{len(audio)} audio pieces, done {m.get('done')}s; notices {notices}")
    if quality == "fast" and audio:
        gap = m.get("audio", 99) - m.get("text_done", 0)
        check(gap < 3, f"fast mode: speech starts within 3 s of the text ({gap:.1f}s)")
    for a in audio:
        rr = c.get(a["url"]); check(rr.status_code == 200 and rr.content[:4] == b"RIFF", f"audio piece served {a['url'][-30:]}")
    reply = "".join(e["text"] for e in evs if e["type"] == "token")
    print("    reply:", reply.strip()[:160].replace("\n", " "))
    time.sleep(1)

print("== replay")
evs, m = stream("/api/speak", {"text": reply, "voice": "zz Mia"})
check(any(e["type"] == "audio" for e in evs), f"replay: first audio {m.get('audio')}s, {sum(e['type']=='audio' for e in evs)} pieces")
evs, m = stream("/api/speak", {"text": reply, "voice": "zz Mia"})
check(any(e["type"] == "audio" for e in evs) and m.get("audio", 99) < 2, f"replay again is cached: first audio {m.get('audio')}s")

print("== stop mid-speech, then the GPU must be free again")
c.put("/api/settings", json={"voice_quality": "high"})
evs, m = stream("/api/chat", {"persona_id": "mia", "speak": True,
                              "message": "Tell me a short story in five or six sentences about a lighthouse keeper."},
                stop_after_audio=1)
check(any(e["type"] == "audio" for e in evs), f"got first audio at {m.get('audio')}s, then disconnected")
t = time.time()
evs, m = stream("/api/speak", {"text": "Are you still there?", "voice": "zz Ryan"})
check(any(e["type"] == "audio" for e in evs), f"next GPU job ran {time.time() - t:.1f}s later (lock released)")

print("== studio")
evs, m = stream("/api/studio/read", {"voice": "zz Ryan", "text": "This is the first paragraph. It has two sentences.\n\nAnd this is the second one."})
done = [e for e in evs if e["type"] == "done"]
check(bool(done), f"read script: {done[0]['summary'] if done else evs[-3:]}")
script = "Ryan: Hey Mia, ready to go?\nMia: Almost! Give me one minute.\nNote: this joins Mia's line.\nRyan: Okay, I'll wait in the car."
det = c.post("/api/studio/detect", json={"script": script}).json()
check(det["speakers"] == ["Ryan", "Mia", "Note"], f"detect: {det}")
evs, m = stream("/api/studio/scene", {"script": script, "cast": {"Ryan": "zz Ryan", "Mia": "zz Mia"}, "not_characters": ["Note"]})
done = [e for e in evs if e["type"] == "done"]
check(bool(done), f"conversation: {done[0]['summary'] if done else evs[-3:]}")
if done:
    check(c.get(done[0]["url"]).status_code == 200, "conversation audio served")
evs, m = stream("/api/studio/scene", {"script": script + "\nBob: hi", "cast": {"Ryan": "zz Ryan", "Mia": "zz Mia"}, "not_characters": ["Note"]})
check(any(e["type"] == "error" and "Bob" in e["message"] for e in evs), "unknown character -> clear error")
outs = c.get("/api/outputs").json(); check(len(outs) >= 2, f"outputs list: {len(outs)} files")

print("== cleanup")
for v in ("zz Ryan", "zz Mia"):
    check(c.delete(f"/api/voices/{v}").status_code == 200, f"deleted {v}")
print("\nRESULT:", "PASS" if not fails else f"{len(fails)} FAILED: {fails}")
