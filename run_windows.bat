@echo off
rem Starts LDA Studio with the last used hardware profile.
cd /d "%~dp0"
if not exist .venv (
  echo Creating Python environment ^(first start only^)...
  py -3.12 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt
)
.venv\Scripts\python main.py %*
if errorlevel 1 pause
