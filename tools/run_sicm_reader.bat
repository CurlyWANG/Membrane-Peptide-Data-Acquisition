@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0xe_stage_preview.ps1" -Network %*
if errorlevel 1 pause
