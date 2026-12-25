import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def pytest_configure(config):
    import tempfile

    config.addinivalue_line("markers", "real_message_prompts: exercise question/exec with explicit dismissal")
    # Camera subprocesses inherit this run's lock directory, including spawn.
    locks = tempfile.TemporaryDirectory(prefix="lda-camera-locks-")
    config.add_cleanup(locks.cleanup)
    os.environ["LDA_SIM_CAMERA_LOCK_DIR"] = locks.name
    if not (os.environ.get("LDA_HOME") or os.environ.get("LDA_STUDIO_HOME")):
        os.environ["LDA_HOME"] = tempfile.mkdtemp(prefix="lda-home-")


@pytest.fixture(autouse=True)
def guard_message_boxes(monkeypatch, request):
    """Capture unexpected modal messages, including those raised in Qt callbacks."""
    from PySide6.QtWidgets import QMessageBox

    messages = []

    def capture(kind, answer):
        def record(parent, title, text, *args, **kwargs):
            messages.append(f"{kind} [{title}]\n{text}")
            return answer
        return staticmethod(record)

    for kind in ("critical", "warning", "information", "about"):
        monkeypatch.setattr(QMessageBox, kind, capture(kind, QMessageBox.Ok))

    # The dialog ownership test drives these two real prompts with QTimer.
    if request.node.get_closest_marker("real_message_prompts") is None:
        monkeypatch.setattr(QMessageBox, "question", capture("question", QMessageBox.No))

        def reject(box):
            title = box.windowTitle() or "(untitled)"
            messages.append(f"exec [{title}]\n{box.text()}")
            return QMessageBox.Cancel

        monkeypatch.setattr(QMessageBox, "exec", reject)

    yield
    if messages:
        pytest.fail("Unexpected QMessageBox\n" + "\n\n".join(messages), pytrace=False)


@pytest.fixture
def ui_sim_clock(monkeypatch):
    """Let UI tests catch up in small blocks after a scheduling pause."""
    from lda.hardware.simulated_daq import SimulatedDAQ

    elapsed = SimulatedDAQ._elapsed_samples

    def clock(device):
        # Keep real-time pacing normally. After a stall expose at most 50 ms
        # of unread input per read, well inside the default 250 ms AO lead.
        # Both sides still use this same clock and all AO checks stay enabled.
        return min(elapsed(device), device._delivered + int(device.rate * .05))

    monkeypatch.setattr(SimulatedDAQ, "_elapsed_samples", clock)


@pytest.fixture
def pausable_sim_clock(ui_sim_clock, monkeypatch):
    """The clock above, which a test can also hold still.

    The simulated DAQ turns current into volts with the gain of the moment, on its own thread. A
    test that changes the gain holds the clock first, so that no block is being produced and the
    change falls exactly between two samples. Keep a hold well below the 5 s no-data limit.
    """
    import contextlib
    import threading
    import time

    from lda.hardware.simulated_daq import SimulatedDAQ

    running = SimulatedDAQ._elapsed_samples
    lock = threading.Lock()
    state = {"held": False, "at": None}

    def clock(device):
        with lock:
            if not state["held"]:
                return running(device)
            if state["at"] is None:
                state["at"] = running(device)
            return state["at"]

    monkeypatch.setattr(SimulatedDAQ, "_elapsed_samples", clock)

    @contextlib.contextmanager
    def hold(acquisition):
        with lock:
            state.update(held=True, at=None)
        try:
            deadline, last, since = time.time() + 2, None, time.time()
            while time.time() - since < .06:
                now = (acquisition.next_index, acquisition.ring.end)
                if now != last:
                    last, since = now, time.time()
                assert time.time() < deadline, "the simulated DAQ did not come to rest"
                time.sleep(.005)
            yield acquisition.next_index
        finally:
            with lock:
                state.update(held=False, at=None)

    return hold
