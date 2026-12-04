"""Run with:  .venv\\Scripts\\python -m app"""
import os
import threading
import webbrowser

import uvicorn

from .config import CONFIG

if __name__ == "__main__":
    url = f"http://{CONFIG['host']}:{CONFIG['port']}"
    print(f"\n  AI Studio is starting at {url}\n  Close this window to stop it.\n")
    if os.environ.get("AISTUDIO_STARTED_OLLAMA") == "1":
        # start.bat started Ollama for this session: close it again when AI Studio stops
        from .ollama_watch import start_watcher
        start_watcher()
        print("  Ollama was started for this session and will close when AI Studio closes.\n")
    if CONFIG.get("open_browser", True) and not os.environ.get("AI_STUDIO_NO_BROWSER"):
        threading.Timer(2.0, lambda: webbrowser.open(url)).start()
    uvicorn.run("app.main:app", host=CONFIG["host"], port=int(CONFIG["port"]), log_level="warning")
