#!/bin/bash
# Double-click (or run in Terminal) to start LDA in Simulation mode on macOS.
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  PY=""
  for c in python3.13 python3.12 python3.11 /usr/local/bin/python3.13 /usr/local/bin/python3.12 \
           /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11; do
    if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
  done
  if [ -z "$PY" ]; then
    echo "Python 3.11–3.13 is required (python.org or Homebrew). The macOS system Python 3.9 is too old."
    read -r; exit 1
  fi
  echo "Creating Python environment with $PY (first start only)…"
  "$PY" -m venv .venv || { read -r; exit 1; }
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt || { echo "Installing dependencies failed."; read -r; exit 1; }
fi
if ! .venv/bin/python -c "from PIL import Image" 2>/dev/null; then
  .venv/bin/python -m pip install -r requirements.txt || exit 1
fi
.venv/bin/python main.py --simulation
