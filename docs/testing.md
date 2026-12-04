# Testing

All tests start their own server on port 8799 with **scratch data** (`cache\test_scratch`): your chats, personas,
voices and audio are never touched. Run from PowerShell in the AI Studio folder.

| Test | What it checks | Needs |
|---|---|---|
| `tests\selftest.py` | GPU + voice engine + one spoken sentence (setup.bat runs it) | — |
| `api_test.py` (default) | chat + speech in both voice modes, replay cache, GPU lock hand-off, Read aloud, Scenes | Ollama |
| `latency_test.py` | first audio and pauses per voice mode (3 turns each) | Ollama |
| `ui_test.py` | every page in light/dark, spoken chat, phone width, console errors; screenshots → `cache\shots` | Playwright |
| `ui_flows_test.py` | design → save, microphone (fake), upload, persona voice, mode switch, High-quality speech, replay/stop | Playwright, Ollama |
| `storage_test.py` | delete single files and whole groups, path safety, voice deletion clears personalities | Playwright |
| `ui_readonly_real.py` | **read-only** pass over your real data (run it against a server on a spare port yourself) | Playwright |

```powershell
cmd /c '"_ollama.bat" < nul'          # start Ollama if the test needs it
.\tests\run_api_test.ps1                              # api_test.py
.\tests\run_api_test.ps1 -Test latency_test.py
# browser tests: one-time setup of a separate Playwright venv inside cache\
py -3.10 -m venv cache\pw_venv; cache\pw_venv\Scripts\python -m pip install playwright
$env:PLAYWRIGHT_BROWSERS_PATH="$PWD\cache\ms-playwright"; cache\pw_venv\Scripts\python -m playwright install chromium
.\tests\run_api_test.ps1 -Test ui_test.py -Python cache\pw_venv\Scripts\python.exe
```

The script prints `RESULT: PASS` or the failed checks, then any server errors. Close Ollama afterwards if you don't
need it.

**Window-close behaviour** (Ollama should close with AI Studio): launch `conhost.exe cmd /c start.bat` with
`AI_STUDIO_NO_BROWSER=1`, wait for http://127.0.0.1:8765, post `WM_CLOSE` to that console window, then check
`cache\ollama_watch.log`. Don't close a Windows Terminal window for this: it may hold other tabs.

Things a test can't judge: how the voices *sound*. Listen to the joins between pieces and the voice quality yourself.
