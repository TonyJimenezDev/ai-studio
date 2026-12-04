@echo off
title AI Studio
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo AI Studio isn't installed yet. Run setup.bat first.
  pause
  exit /b 1
)
echo.
rem Start Ollama first (with its own normal settings), then load AI Studio's folder settings.
call "%~dp0_ollama.bat"
call "%~dp0_env.bat"
echo   Starting AI Studio... your browser opens by itself (default http://127.0.0.1:8765)
echo   Close this window to stop it.
echo   (Warnings about SoX, flash-attn or "Redirects" are harmless.)
echo.
".venv\Scripts\python.exe" -m app
if errorlevel 1 goto :err
exit /b 0
:err
echo.
echo Something went wrong. Make sure the Ollama app is running, then try again.
pause
