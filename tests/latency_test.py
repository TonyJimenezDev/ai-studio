"""Steady-state speech latency: 3 chat turns per voice mode against a running test server."""
import json, sys, time
from pathlib import Path
import httpx
import soundfile as sf
import io

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799"
ROOT = Path(__file__).resolve().parents[1]
c = httpx.Client(base_url=BASE, timeout=600)

c.post("/api/voices/upload", params={"name": "zz Ryan", "transcript": "Hello! Your new text to speech system is installed and working.",
                                      "language": "english", "replace": True}, content=(ROOT / "tests" / "fixtures" / "test_voice.wav").read_bytes())
mia = next(p for p in c.get("/api/personas").json()["personas"] if p["id"] == "mia")
c.put("/api/personas/mia", json={**mia, "voice": "zz Ryan"})
msgs = ["Hey! How's your day going so far?", "Nice. What should I cook for dinner tonight? Give me one idea.",
        "Sounds good. Any tips to make it taste better?"]
for quality in ("high", "fast"):
    c.put("/api/settings", json={"voice_quality": quality})
    conv = None
    print(f"== {quality}")
    for msg in msgs:
        t0, marks, audio_s, reply, pieces = time.time(), {}, 0.0, "", []
        with c.stream("POST", "/api/chat", json={"persona_id": "mia", "conversation_id": conv, "message": msg, "speak": True}) as r:
            for line in r.iter_lines():
                if not line.strip():
                    continue
                e = json.loads(line)
                marks.setdefault(e["type"], round(time.time() - t0, 1))
                if e["type"] == "conversation":
                    conv = e["id"]
                elif e["type"] == "token":
                    reply += e["text"]
                elif e["type"] == "audio":
                    d = sf.info(io.BytesIO(c.get(e["url"]).content)).duration
                    audio_s += d
                    pieces.append((time.time() - t0, d))
                elif e["type"] in ("error", "notice"):
                    print("   ", e)
        end, gaps = None, 0.0   # simulate the browser playing pieces back to back
        for at, d in pieces:
            start = at if end is None else max(at, end)
            if end is not None:
                gaps += max(0.0, at - end)
            end = start + d
        print(f"  pauses while playing: {gaps:.1f}s over {len(pieces)} pieces | finished talking at {end or 0:.1f}s")
        print(f"  first word {marks.get('token')}s | text done {marks.get('text_done')}s | first audio {marks.get('audio')}s"
              f" | all audio ready {marks.get('done')}s | {audio_s:.1f}s of speech | {len(reply)} chars")
        time.sleep(4)   # like a person reading/typing; lets the post-reply work finish
c.delete("/api/voices/zz Ryan")
