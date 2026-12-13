#!/bin/bash
# Prepare a development checkout (Orca worktree or a plain clone) on macOS/Linux.
#
# - Creates this checkout's own .venv from requirements-lock.txt (the versions the
#   automated tests use). Each worktree gets a separate environment so a dependency
#   experiment never changes the main checkout's .venv.
# - Creates .lda-home/, the per-checkout settings folder used by run_simulation.sh,
#   so development runs never read or change the real LDA settings, hardware
#   profiles or protocols in ~/Library/Application Support/LDA.
#
# Safe to run again: an existing, importable .venv is kept.
# Orca runs this through orca.yaml (scripts.setup) when a new worktree is created.
set -euo pipefail
cd "$(dirname "$0")/../.."

if [ -x .venv/bin/python ] && .venv/bin/python -c "import PySide6, numpy, nptdms, pytest" 2>/dev/null; then
  echo "setup: .venv already complete ($(.venv/bin/python --version))"
else
  PY=""
  for c in python3.13 python3.12 python3.11 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 \
           /opt/homebrew/bin/python3.11 /usr/local/bin/python3.13 /usr/local/bin/python3.12 /usr/local/bin/python3.11; do
    if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
  done
  if [ -z "$PY" ]; then
    echo "setup: Python 3.11-3.13 not found (python.org or Homebrew). The macOS system Python 3.9 is too old." >&2
    exit 1
  fi
  echo "setup: creating .venv with $PY"
  "$PY" -m venv .venv
  .venv/bin/python -m pip install --quiet --upgrade pip
  .venv/bin/python -m pip install --quiet -r requirements-lock.txt
fi

mkdir -p .lda-home
echo "setup: done. Tests: tools/dev/run_tests.sh   Simulation: tools/dev/run_simulation.sh"
