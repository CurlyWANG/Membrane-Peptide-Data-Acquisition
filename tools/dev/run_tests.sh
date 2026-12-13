#!/bin/bash
# Run the automated tests with this checkout's .venv (Qt offscreen, Simulation only).
# tests/conftest.py points LDA_HOME at a temporary folder, so tests never touch the
# real LDA settings or data. Extra arguments go to pytest, e.g. -k calibration -q
set -euo pipefail
cd "$(dirname "$0")/../.."
if [ ! -x .venv/bin/python ]; then
  echo "run_tests: .venv missing; run tools/dev/setup_worktree.sh first." >&2
  exit 1
fi
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-offscreen}"
exec .venv/bin/python -m pytest "$@"
