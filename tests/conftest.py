import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def pytest_configure(config):
    import tempfile
    # Camera subprocesses inherit this run's lock directory, including spawn.
    locks = tempfile.TemporaryDirectory(prefix="lda-camera-locks-")
    config.add_cleanup(locks.cleanup)
    os.environ["LDA_SIM_CAMERA_LOCK_DIR"] = locks.name
    if not (os.environ.get("LDA_HOME") or os.environ.get("LDA_STUDIO_HOME")):
        os.environ["LDA_HOME"] = tempfile.mkdtemp(prefix="lda-home-")
