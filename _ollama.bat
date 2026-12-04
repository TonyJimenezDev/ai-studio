@echo off
rem Makes sure Ollama (the chat AI) is running. Starts the Ollama app if needed and waits until it answers.
rem Called by start.bat BEFORE _env.bat, so Ollama starts with its normal settings. Never changes Ollama's settings.
set "AISTUDIO_STARTED_OLLAMA="
set "OLLAMA_PING=curl -s -m 2 http://127.0.0.1:11434/api/version"
%OLLAMA_PING% >nul 2>&1 && exit /b 0

set "OLLAMA_APP=%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"
if exist "%OLLAMA_APP%" goto :start_app
where ollama >nul 2>&1 || goto :missing
echo   Starting Ollama...
start "Ollama" /min ollama serve
goto :wait

:start_app
echo   Starting Ollama...
start "" "%OLLAMA_APP%"

:wait
rem Tells AI Studio it may close Ollama again when it stops (Ollama that was already running is left alone).
set "AISTUDIO_STARTED_OLLAMA=1"
for /l %%i in (1,1,40) do (
  %OLLAMA_PING% >nul 2>&1 && exit /b 0
  ping -n 2 127.0.0.1 >nul
)
echo   Ollama did not answer after 40 seconds. Chat will not work until it is running; voices still work.
exit /b 1

:missing
echo   Ollama is not installed (https://ollama.com/download). Chat will not work; voices still work.
exit /b 1
