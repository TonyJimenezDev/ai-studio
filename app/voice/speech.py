"""Live speech for chat replies.

SpeechWorker runs in its own thread, takes text segments (sentences) in order, turns them into audio and posts
{"type": "audio", "url": ...} events onto an asyncio queue. In Fast mode it is fed sentence by sentence while the
reply is still being written; in High quality mode it gets the whole reply once the chat model is done.

GPU lock ownership: the chat request holds gpu.LOCK. If the browser disconnects while the worker is still
generating, the request hands the lock to the worker (hand_over_lock) and the worker releases it when it stops,
so the lock is never released while a voice model is still running.
"""
from __future__ import annotations

import asyncio
import queue
import re
import threading
import uuid

import soundfile as sf

from ..config import SPEECH_DIR
from . import engine, gpu

_END = object()


class SpeechWorker(threading.Thread):
    def __init__(self, voice: str, kind: str, loop: asyncio.AbstractEventLoop, out: asyncio.Queue):
        super().__init__(daemon=True, name="speech")
        self.voice, self.kind, self.loop, self.out = voice, kind, loop, out
        self.segments: "queue.Queue" = queue.Queue()
        self.cancelled = False
        self.key = uuid.uuid4().hex[:16]
        self.dir = SPEECH_DIR / self.key
        self._mx = threading.Lock()
        self._finished = False
        self._release_on_exit = False
        self.count = 0
        self._pending = 0                       # fed segments not spoken yet (see wait_idle)
        self._idle = threading.Condition()

    # ---- called from the request side
    def feed(self, text: str) -> None:
        text = text.strip()
        if text:
            with self._idle:
                self._pending += 1
            self.segments.put(text)

    def close(self) -> None:
        self.segments.put(_END)

    def cancel(self) -> None:
        self.cancelled = True
        self.segments.put(_END)

    def wait_idle(self, timeout: float = 120.0) -> bool:
        """Wait until everything fed so far has been spoken (or the worker stopped). Then no voice model is in use,
        so another GPU job (a picture) may park it; the next sentence loads it again."""
        with self._idle:
            return self._idle.wait_for(lambda: self._pending <= 0 or self._finished, timeout)

    def hand_over_lock(self) -> bool:
        """Ask the worker to release gpu.LOCK when it stops. False if it already stopped (caller releases)."""
        with self._mx:
            if self._finished:
                return False
            self._release_on_exit = True
            return True

    # ---- worker thread
    def _post(self, ev) -> None:
        try:
            self.loop.call_soon_threadsafe(self.out.put_nowait, ev)
        except RuntimeError:  # event loop closed
            pass

    def run(self) -> None:
        try:
            lang = engine.voice_info(self.voice).get("language", "auto")
            self.dir.mkdir(parents=True, exist_ok=True)

            def emit(chunk):
                # Streamed chunks of one piece join seamlessly (the browser schedules them back to back with
                # Web Audio), so they are written as-is: no fades, which would make the volume dip every 0.8 s.
                if self.cancelled:
                    return
                self.count += 1
                path = self.dir / f"part_{self.count:03d}.wav"
                sf.write(str(path), chunk, engine.SR)
                self._post({"type": "audio", "url": f"/api/speech/{self.key}/{path.name}", "index": self.count})

            while not self.cancelled:
                seg = self.segments.get()        # wait for the next sentence(s)
                if seg is _END:
                    break
                try:
                    for piece, _ in engine.split_text(seg, limit=200, do_clean=False):
                        if self.cancelled:
                            break
                        engine.stream_piece(self.voice, piece, self.kind, emit, cancel=lambda: self.cancelled,
                                            language=lang)
                finally:
                    with self._idle:
                        self._pending -= 1
                        self._idle.notify_all()
        except Exception as e:
            self._post({"type": "notice", "text": f"Voice failed: {type(e).__name__}: {e}"})
        finally:
            self._post(_END)
            with self._mx:
                self._finished = True
                release = self._release_on_exit
            with self._idle:
                self._idle.notify_all()
            if release:
                gpu.release()


class Segmenter:
    """Cuts streamed reply text into speakable sentences (skipping code blocks)."""
    _BOUNDARY = re.compile(r"[.!?…](?:[\"'”’)\]]*)\s+|\n\s*\n")

    def __init__(self, min_chars: int = 30):
        self.buf = ""
        self.min_chars = min_chars

    def feed(self, text: str) -> list[str]:
        self.buf += text
        if self.buf.count("```") % 2 == 1:      # inside a code block: wait for it to close
            return []
        out, last = [], 0
        for m in self._BOUNDARY.finditer(self.buf):
            if m.end() - last >= self.min_chars:
                out.append(self.buf[last:m.end()])
                last = m.end()
        self.buf = self.buf[last:]
        return [s for s in (engine.speech_text(x) for x in out) if s]

    def flush(self) -> list[str]:
        rest, self.buf = self.buf, ""
        s = engine.speech_text(rest)
        return [s] if s else []


def end_marker():
    return _END
