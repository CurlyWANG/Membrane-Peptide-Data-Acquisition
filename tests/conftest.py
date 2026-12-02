import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def pytest_configure(config):
    import tempfile
    os.environ.setdefault("LDA_STUDIO_HOME", tempfile.mkdtemp(prefix="lda-home-"))
