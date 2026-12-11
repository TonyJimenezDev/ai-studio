"""Closes Ollama when AI Studio stops, but only if start.bat started Ollama for this session.

AI Studio starts this as a separate, windowless process (see __main__.py). It waits for the AI Studio process to end,
however it ends (window closed, Ctrl+C, crash), then closes the Ollama app, its server and any model runners.
It only touches programs inside Ollama's own install folder. What it did is written to cache/ollama_watch.log.

Run:  python -m app.ollama_watch <ai-studio-pid>
      python -m app.ollama_watch --close     (setup.bat: close the Ollama it started for pulling models)
"""
import datetime
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
OLLAMA_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama"
LOG = ROOT / "cache" / "ollama_watch.log"


def log(msg: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 200_000:   # keep it small
            LOG.write_text("", encoding="utf-8")
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} [{os.getpid()}] {msg}\n")
    except OSError:
        pass


def start_watcher() -> None:
    """Called by AI Studio at startup when start.bat set AISTUDIO_STARTED_OLLAMA=1."""
    flags = 0
    if os.name == "nt":  # survive the console window closing; no window of its own
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    subprocess.Popen([sys.executable, "-m", "app.ollama_watch", str(os.getpid())],
                     cwd=str(ROOT), creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def ollama_processes() -> list:
    found = []
    root = str(OLLAMA_DIR).lower()
    for p in psutil.process_iter(["exe"]):
        exe = (p.info.get("exe") or "").lower()
        if exe.startswith(root + os.sep):
            found.append(p)
    return found


def other_ai_studio() -> str | None:
    """Another AI Studio server (python -m app) running from this folder? Then Ollama is still needed."""
    me = {os.getpid(), os.getppid()}
    for p in psutil.process_iter(["cmdline"]):
        cmd = p.info.get("cmdline") or []
        if p.pid in me or "app.ollama_watch" in cmd or "-m" not in cmd or "app" not in cmd:
            continue
        try:
            if Path(p.cwd()).resolve() == ROOT:
                return f"pid {p.pid}"
        except psutil.Error:
            pass
    return None


def close_ollama() -> None:
    procs = ollama_processes()
    # the tray app first, so it doesn't restart its server
    procs.sort(key=lambda p: 0 if "app" in p.name().lower() else 1)
    log("closing " + (", ".join(f"{p.name()} ({p.pid})" for p in procs) or "nothing (Ollama already closed)"))
    for p in procs:
        try:
            p.terminate()
        except psutil.Error:
            pass
    gone, alive = psutil.wait_procs(procs, timeout=10)
    log(f"done: {len(gone)} closed, {len(alive)} still running")


def main(pid: int) -> None:
    log(f"watching AI Studio (pid {pid})")
    try:
        psutil.Process(pid).wait()
    except psutil.NoSuchProcess:
        pass
    log("AI Studio stopped")
    time.sleep(1)
    other = other_ai_studio()
    if other:
        log(f"another AI Studio is still running ({other}); leaving Ollama open")
        return
    close_ollama()


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--close"]:
            log("setup is done with Ollama")
            close_ollama()
        else:
            main(int(sys.argv[1]))
    except Exception as e:  # never die silently
        log(f"error: {e!r}")
