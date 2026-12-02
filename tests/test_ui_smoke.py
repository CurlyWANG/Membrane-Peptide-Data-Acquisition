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


@pytest.mark.parametrize(("factor", "ao_volts"), [(100, 1), (20, 5)])
def test_command_port_and_monitor_scaling(tmp_path, factor, ao_volts):
    import numpy as np
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QPushButton
    from lda.core.ring_buffer import RingBuffer
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.dialogs.hardware_dialog import HardwareDialog
    from lda.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path, library_dir=tmp_path / "lib")
    dlg = HardwareDialog(ws)
    preset = next(b for b in dlg.findChildren(QPushButton) if b.text() == f"{factor} mV/V")
    preset.click()
    dlg._accept()
    profile = dlg.result_profile
    assert profile.validate() == []
    ws.set_profile(profile)
    w = MainWindow(ws, QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    w.show()
    app.processEvents()
    sizes = w.plots.gw.sizes()
    assert len(sizes) == 2 and abs(sizes[0] - sizes[1]) <= 1
    w.plots.gw.moveSplitter(sizes[0] // 2, 1)
    assert w.plots.gw.sizes()[0] < sizes[0]
    ws.output.configure(profile)
    ws.output.arm()
    ws.output.set_hold("ao_cmd", 100)
    raw = ws.output.initial_block()
    assert np.all(raw == ao_volts)
    ws.acquisition.ring = RingBuffer(3, 100)
    ws.acquisition.ring.append(0, np.repeat([[0.95], [0.02], [ao_volts]], 100, axis=1))
    ws.monitoring = True
    try:
        w.measure.update_values()
        assert [float(v.text().split()[0]) for v in w.measure.raw_values] == [0.95, 0.02, ao_volts]
        assert w.measure.rows["v"].text() == "95.00 mV"
    finally:
        ws.monitoring = False
        w.close()
