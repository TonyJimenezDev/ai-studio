@echo off
rem AI Studio one-click installer: double-click this file. The work is done by setup.ps1 (same folder).
rem Options: setup.bat -Unattended (no questions)   setup.bat -SkipTest (no voice test at the end)
setlocal
title AI Studio - setup
cd /d "%~dp0"
rem Remember Windows' own temp folder: if setup has to start Ollama, Ollama keeps its normal settings.
set "AIS_SYS_TEMP=%TEMP%"
set "AIS_SYS_TMP=%TMP%"
call "%~dp0_env.bat"
set "HF_HUB_OFFLINE="
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
set "RC=%ERRORLEVEL%"
echo %* | find /i "-Unattended" >nul && exit /b %RC%
echo.
pause
exit /b %RC%
