"""Offscreen UI smoke test: the main window builds, monitors, runs a protocol and closes cleanly."""
import time

import pytest

pytest.importorskip("PySide6")


def test_main_window_runs_protocol(tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from lda.core.models import ProtocolState
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    p = default_profile()
    p.sample_rate = 20_000
    ws = Workstation(p, data_root=tmp_path / "d", library_dir=tmp_path / "lib")
    w = MainWindow(ws, QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    w.show()
    w.toggle_monitoring(True)
    w.arm_b.setChecked(True)
    w.toggle_arm()
    iv = w.quick.iv
    iv.by_dur.setChecked(True)
    iv.dur.setValue(0.2)
    iv.run()
    t0 = time.time()
    while time.time() - t0 < 5:
        app.processEvents()
        ws.poll()
        run = ws.protocols.run
        if run and run.state == ProtocolState.COMPLETED and ws.recording.active is None:
            break
        time.sleep(0.01)
    assert ws.protocols.run.state == ProtocolState.COMPLETED
    assert ws.recording.last_session.path.name.startswith("IV-001")
    w._update_ui()
    w.plots.refresh()
    for key in ("data", "proto", "exp"):
        w.navigate(key)
    for i in range(w.tabs.count()):
        w.tabs.setCurrentIndex(i)
    w.close()
    assert not ws.monitoring
