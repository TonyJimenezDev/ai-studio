@echo off
setlocal
title AI Studio - setup
call "%~dp0_env.bat"
set "HF_HUB_OFFLINE="
cd /d "%AISTUDIO%"
echo ==============================================================
echo   AI Studio setup  -  installs into: %AISTUDIO%
echo   Downloads ~30 GB: Python packages, 3 voice models and 3 chat models.
echo   Safe to re-run: finished steps are skipped.
echo ==============================================================
echo.

where nvidia-smi >nul 2>&1
if errorlevel 1 (
  echo ERROR: No NVIDIA driver found. An NVIDIA GPU with a recent driver is required.
  goto fail
)

set "PYV="
for %%v in (3.12 3.11 3.10) do if not defined PYV py -%%v -c "import sys" >nul 2>&1 && set "PYV=%%v"
if not defined PYV (
  echo ERROR: Python 3.10 - 3.12 not found. Install it from https://www.python.org/downloads/windows/
  echo        and make sure the "py launcher" option is ticked, then run setup.bat again.
  goto fail
)
echo [1/6] Using Python %PYV%
if not exist ".venv\Scripts\python.exe" (
  py -%PYV% -m venv .venv || goto fail
)
".venv\Scripts\python.exe" -m pip install -U pip || goto fail

echo.
echo [2/6] Installing PyTorch with CUDA - about 3 GB...
".venv\Scripts\python.exe" -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu128 || goto fail

echo.
echo [3/6] Installing AI Studio's packages...
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto fail
".venv\Scripts\python.exe" -c "import torch,sys; ok=torch.cuda.is_available(); print('   torch', torch.__version__, '- GPU OK' if ok else '- GPU NOT AVAILABLE'); sys.exit(0 if ok else 1)" || goto fail

echo.
echo [4/6] Downloading voice models (Qwen3-TTS) into models\tts...
for %%m in (1.7B-Base 1.7B-VoiceDesign 0.6B-Base) do (
  if not exist "models\tts\Qwen3-TTS-12Hz-%%m\model.safetensors" (
    echo    Qwen3-TTS-12Hz-%%m
    ".venv\Scripts\python.exe" -c "import sys; from huggingface_hub import snapshot_download; snapshot_download(sys.argv[1], local_dir=sys.argv[2])" "Qwen/Qwen3-TTS-12Hz-%%m" "models\tts\Qwen3-TTS-12Hz-%%m" || goto fail
  ) else (
    echo    Qwen3-TTS-12Hz-%%m already downloaded
  )
)

echo.
echo [5/6] Chat models (Ollama)...
where ollama >nul 2>&1
if errorlevel 1 (
  echo    Ollama is not installed. Get it from https://ollama.com/download, start it, then run setup.bat again.
  echo    The voice parts work without it; chat needs it.
) else (
  rem Pulled into Ollama's own model folder. AI Studio never changes where Ollama keeps its models.
  for %%m in (qwen3:14b qwen3:8b nomic-embed-text) do (
    echo    ollama pull %%m
    ollama pull %%m
  )
)

echo.
echo [6/6] Test...
".venv\Scripts\python.exe" tests\selftest.py || goto fail

echo.
echo ==============================================================
echo   Setup complete!  Double-click start.bat to open AI Studio.
echo ==============================================================
pause
exit /b 0

:fail
echo.
echo Setup did not finish. Read the messages above, fix the problem, and run setup.bat again.
pause
exit /b 1
