@echo off
rem Delete private video drafts (comfy\video): videos, uploaded pictures, prompts/workflows, history.
rem Never touches anything outside comfy\video. Deleting is permanent.
title Delete video drafts
"%~dp0..\comfy\python_embeded\python.exe" -I "%~dp0video_drafts.py" %*
echo.
pause
