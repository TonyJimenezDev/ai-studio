@echo off
rem Shared settings: keep every cache and temp file inside this folder.
set "AISTUDIO=%~dp0"
set "AISTUDIO=%AISTUDIO:~0,-1%"
set "HF_HOME=%AISTUDIO%\cache\hf"
set "HF_HUB_OFFLINE=1"
set "TORCH_HOME=%AISTUDIO%\cache\torch"
set "PIP_CACHE_DIR=%AISTUDIO%\cache\pip"
set "TEMP=%AISTUDIO%\cache\tmp"
set "TMP=%AISTUDIO%\cache\tmp"
set "HF_HUB_DISABLE_SYMLINKS_WARNING=1"
set "PYTHONIOENCODING=utf-8"
if not exist "%TEMP%" mkdir "%TEMP%"
