#!/bin/bash
# Start LDA in Simulation mode from a development checkout.
# Settings, hardware profiles, protocols and logs go to this checkout's .lda-home/
# instead of the real LDA settings folder. Hardware mode is deliberately not offered:
# real DAQ/amplifier runs belong on the lab PC with a released version.
# Simulated recordings still default to ~/LDA-Data/Simulated (file names end in -SIM);
# change the data folder in Settings if a run must stay fully inside the checkout.
set -euo pipefail
cd "$(dirname "$0")/../.."
if [ ! -x .venv/bin/python ]; then
  echo "run_simulation: .venv missing; run tools/dev/setup_worktree.sh first." >&2
  exit 1
fi
mkdir -p .lda-home
export LDA_HOME="$PWD/.lda-home"
exec .venv/bin/python main.py --simulation
