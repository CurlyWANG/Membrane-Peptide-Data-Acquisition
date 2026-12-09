@echo off
rem Starts LDA with the last used hardware profile.
cd /d "%~dp0"
if exist .venv if not exist .venv\Scripts\python.exe (
  echo Removing a Python environment copied from another computer...
  rmdir /s /q .venv
)
if not exist .venv\Scripts\python.exe (
  echo Creating Python environment ^(first start only^)...
  py -3.12 -m venv .venv || py -3.13 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt
)
.venv\Scripts\python -c "from PIL import Image; from zoneinfo import ZoneInfo; ZoneInfo('America/New_York')" >nul 2>&1
if errorlevel 1 (
  .venv\Scripts\python -m pip install -r requirements.txt || exit /b 1
)
.venv\Scripts\python main.py %*
rem Any non-zero code, including a negative crash code such as -1073741819, keeps this window open.
if %errorlevel% neq 0 (
  echo.
  echo LDA stopped with exit code %errorlevel%. Help ^> About shows the log folder.
  pause
)
