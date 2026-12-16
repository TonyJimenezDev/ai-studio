@echo off
rem Private text-to-video (Wan 2.2, optional) - its own ComfyUI space on port 8192, separate from the Images page.
rem Needs the ComfyUI in comfy\ (see README, "Video") plus the three Wan 2.2 5B model files.
rem Everything it makes stays in comfy\video (git-ignored, never uploaded):
rem   video\output  finished videos     video\input  pictures you upload
rem   video\user    saved workflows      video\temp   previews
rem Delete it with video\delete_video_drafts.bat.
rem --offline          : the page can't reach the internet (no cloud nodes, no "deploy to cloud")
rem --disable-metadata : videos do NOT carry your prompt inside the file (safe to share a draft)
rem --database-url ... : ComfyUI's file database lives in memory only (nothing written to disk)
rem Browser: the open workflow is not kept between page loads (setting written below).
for %%I in ("%~dp0..") do set "AISTUDIO=%%~fI"
set "COMFY_ROOT=%AISTUDIO%\comfy\"
if not exist "%COMFY_ROOT%python_embeded\python.exe" (
  echo ComfyUI is not set up in "%COMFY_ROOT%" - see README, "Video".
  pause
  exit /b 1
)
set "VID=%COMFY_ROOT%video"
set "TEMP=%AISTUDIO%\cache\tmp"
set "TMP=%AISTUDIO%\cache\tmp"
set "PIP_CACHE_DIR=%AISTUDIO%\cache\pip"
set "HF_HOME=%AISTUDIO%\cache\hf"
set "HF_HUB_OFFLINE=1"
if not exist "%TEMP%" mkdir "%TEMP%"
for %%D in (input output temp user\default) do if not exist "%VID%\%%D" mkdir "%VID%\%%D"
if not exist "%VID%\user\default\comfy.settings.json" (
  > "%VID%\user\default\comfy.settings.json" echo {"Comfy.Workflow.Persist": false}
)
title ComfyUI Video (private) - http://127.0.0.1:8192
cd /d "%COMFY_ROOT%ComfyUI"
"%COMFY_ROOT%python_embeded\python.exe" -s -E main.py --listen 127.0.0.1 --port 8192 --offline --disable-metadata ^
  --input-directory "%VID%\input" --output-directory "%VID%\output" --temp-directory "%VID%\temp" ^
  --user-directory "%VID%\user" --database-url sqlite:///:memory: %*
