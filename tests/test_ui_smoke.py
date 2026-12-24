"""Offscreen UI smoke test: the main window builds, monitors, runs a protocol and closes cleanly."""
import time

import pytest

pytest.importorskip("PySide6")


def test_main_window_runs_protocol(tmp_path, ui_sim_clock):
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
    w.session.trial_label.setText("bare")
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
    assert ws.recording.last_session.path.name == "0000-IV bare-000-SIM.tdms"
    # A stale checked Record button can send Stop just after a timed file finishes.
    w.toggle_recording(False)
    assert ws.recording.active is None
    assert w._active_acquisition_details() == ""
    w.toggle_recording(True)
    manual = ws.recording.active
    assert manual.name in w._active_acquisition_details()
    assert "Protocol (" not in w._active_acquisition_details()
    w.toggle_recording(True)
    assert ws.recording.active is manual
    w.toggle_recording(False)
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


def test_library_voltage_presets_and_manual_return(tmp_path, ui_sim_clock):
    from pathlib import Path
    import numpy as np
    from PySide6.QtWidgets import QApplication
    from lda.core.workstation import Workstation
    from lda.protocols.waveform_generator import render
    from lda.ui.panels.tabs import LibraryTab
    from lda.ui.theme import Theme

    app = QApplication.instance() or QApplication([])
    ws = Workstation(data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    examples = Path(__file__).resolve().parents[1] / "examples" / "protocols"
    ws.library.install_examples(examples)
    assert ws.library.install_examples(examples / "membrane_voltage", empty_only=False) == 3
    assert ws.library.install_examples(examples / "membrane_voltage", empty_only=False) == 0
    step = ws.library.load("EP staircase 0 to 1000 mV (50 mV steps)")
    np.testing.assert_array_equal(render(step, 100), np.repeat(np.arange(0, 1001, 50), 200))
    tab = LibraryTab(ws, Theme())
    tab.run_protocol.connect(ws.run_protocol)
    ws.start_monitoring()
    try:
        ws.arm_output(True)
        tab.refresh("EP ramp 0 to 500 mV and hold")
        assert not tab.back_b.isHidden()
        tab._run()

        def wait_for_hold(value):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                ws.poll()
                if not ws.protocols.active and ws.output_value("ao_cmd") == value:
                    return
                app.processEvents()
                time.sleep(0.01)
            pytest.fail(f"Output did not settle at {value} mV")

        wait_for_hold(500)
        time.sleep(0.1)
        assert ws.output_value("ao_cmd") == 500
        tab.back_b.click()
        assert ws.protocols.run.protocol.segments[0].p("start") == 500
        wait_for_hold(0)
    finally:
        ws.shutdown()
        tab.close()


def test_ep_step_runs_one_continuous_staircase(tmp_path):
    import numpy as np
    from PySide6.QtWidgets import QApplication
    from lda.core.workstation import Workstation
    from lda.ui.panels.quick_control import StepPanel
    from lda.ui.theme import Theme
    from lda.protocols.waveform_generator import render
    from types import SimpleNamespace

    app = QApplication.instance() or QApplication([])
    ws = Workstation(data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    panel = StepPanel(SimpleNamespace(ws=ws, theme=Theme()))
    panel.configure(ws.profile)
    panel.start.setValue(0)
    panel.ladder.click()
    panel.update_state(True, False)
    assert panel.run_b.text() == "Run Steps" and not panel.next_b.isEnabled()
    assert not panel.mode.isEnabled()
    captured = []
    ws.run_protocol = captured.append
    panel.run_b.click()
    protocol, = captured
    np.testing.assert_array_equal(render(protocol, 100), np.repeat(np.arange(0, 1001, 50), 200))
    assert protocol.end_behavior == "defined" and protocol.end_value == 0
    assert protocol.record and protocol.trial_type == "EP"


def test_measured_z_and_metadata_amplifier(tmp_path):
    from unittest.mock import Mock
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path, library_dir=tmp_path / "lib")
    window = MainWindow(ws, QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat))
    try:
        trace = Mock(path="test trace")
        trace.status.return_value = ("18398.5 µm", "decoded")
        trace.latest.return_value = (time.time(), 18398.5, "decoded", "", {"Piezo Z": -6.95})
        ws.recording.stage_trace = trace
        window._update_ui()
        assert window.rsplit.count() == 2
        for key, expected in (("Motor Z", "18398.5 µm"), ("Piezo Z", "-6.95 µm")):
            value = window.measure.rows[key]
            assert window.measure.mv.isAncestorOf(value)
            assert value.text() == expected
        window.tabs.setCurrentWidget(window.metadata_tab)
        window.show()
        app.processEvents()
        from PySide6.QtWidgets import QAbstractButton, QComboBox, QLineEdit
        card = window.metadata_tab.amp_card
        assert card.isVisible()
        for kind in (QAbstractButton, QComboBox, QLineEdit):
            assert not card.findChildren(kind)
        profile = ws.profile.copy()
        profile.amplifier.beta = 0.1
        ws.set_profile(profile)
        window._apply_profile_to_ui()
        assert window.metadata_tab.amp_values["beta"].text() == "0.1"
    finally:
        window.close()


def test_sicm_front_panel_timing(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.hardware.sicm_link import SicmLink
    from lda.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path, library_dir=tmp_path / "lib")
    w = MainWindow(ws, QSettings(str(tmp_path / "front.ini"), QSettings.IniFormat))
    monkeypatch.setattr(SicmLink, "_start", lambda self: None)
    trace = SicmLink()
    try:
        ws.recording.stage_trace = trace
        w.show()
        app.processEvents()
        now = time.time()
        rows = [dict(seq=i+1, stage_um=123.4, status="decoded", image="", axes={},
                     wall_time=datetime.fromtimestamp(now + 1 + i*.2, timezone.utc).isoformat())
                for i in range(2)]
        trace._accept(dict(session="c"*32, rows=rows), timing=(1, .004))
        w._update_ui()
        w.navigate("hw")
        assert w.measure.sicm_timing.isVisible()
        assert "SICM +1000.0 ms" in w.measure.sicm_timing.text()
        assert "Capture 5.0 Hz · target 5 Hz · panel 5 Hz" in w.measure.sicm_timing.text()
        trace._error = "Reconnecting"
        w._update_ui()
        assert "Waiting for fresh data" in w.measure.sicm_timing.text()
    finally:
        w.close()


def test_quick_defaults_are_explicit_and_survive_restart(tmp_path):
    from PySide6.QtCore import QSettings, QTimer
    from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QPushButton, QSpinBox
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    def open_window():
        ws = Workstation(default_profile(), data_root=tmp_path, library_dir=tmp_path / "lib")
        return MainWindow(ws, QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat))

    w = open_window()
    try:
        panels = w.quick.by_key
        panels["bias"].target.setValue(75)
        panels["iv"].by_dur.setChecked(True)
        panels["iv"].dur.setValue(3)
        panels["step"].ladder.setChecked(True)
        panels["function"].freq.setValue(5)
        panels["cycle"].table.item(0, 0).setText("-25")
        expected = {}
        for key, panel in panels.items():
            def click_save():
                dlg = app.activeModalWidget()
                if key == "bias":
                    dlg.findChild(QSpinBox).setValue(180)
                if key == "function":
                    dlg.findChild(QDoubleSpinBox).setValue(45)
                next(b for b in dlg.findChildren(QPushButton) if b.text() == "Set as default").click()
            QTimer.singleShot(0, click_save)
            panel.options()
            expected[key] = panel.state()
        panels["bias"].target.setValue(25)
    finally:
        w.close()
    w = open_window()
    try:
        assert {key: p.state() for key, p in w.quick.by_key.items()} == expected
        assert w.quick.by_key["function"].phase == 45
        bias = w.quick.by_key["bias"]
        assert bias.target.value() == 75
        assert bias.history_seconds == 180
        bias.samples.extend([(10, -150), (100, 150), (160, 0)])
        bias.set_history_window(60)
        assert list(bias.plot.curve.xData) == [-60, 0]
        bias.set_history_window(180)
        assert list(bias.plot.curve.xData) == [-150, -60, 0]
        assert bias.plot.viewRange()[0] == [-180, 0]
        assert not w.ws.output.armed and not w.ws.monitoring
    finally:
        w.close()


def test_cycle_options_edit_forty_levels(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLineEdit, QPushButton
    from lda.core.workstation import Workstation
    from lda.ui.panels.quick_control import CyclePanel
    from lda.ui.theme import Theme
    from lda.ui.widgets.cycle_levels import CycleLevelsEditor

    app = QApplication.instance() or QApplication([])
    ws = Workstation(data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    settings = QSettings(str(tmp_path / "cycle.ini"), QSettings.IniFormat)
    panel = CyclePanel(SimpleNamespace(ws=ws, theme=Theme(), settings=settings))
    panel.configure(ws.profile)
    panel.table.item(0, 0).setText("-75")
    original = panel.state()
    rows = [[str(i - 20), str((i + 1) / 4)] for i in range(40)]

    def open_options(interact):
        def run(dialog):
            dialog.show()
            app.processEvents()
            editor = dialog.findChild(CycleLevelsEditor)
            buttons = dialog.findChild(QDialogButtonBox)
            interact(dialog, editor, buttons)
            return dialog.result()
        monkeypatch.setattr(QDialog, "exec", run)
        panel.options()

    def paste_and_cancel(dialog, editor, buttons):
        table = editor.table
        assert table.levels() == original["levels"]
        assert table.horizontalHeaderItem(0).text() == f"Level ({panel.unit})"
        assert table.viewport().height() > 3 * panel.table.height()
        assert table.itemDelegateForColumn(0) is None
        assert table.mapTo(editor, table.rect().bottomLeft()).y() < editor.plot.y()
        app.clipboard().setText("\r\n".join("\t".join(row) for row in rows))
        next(b for b in editor.findChildren(QPushButton) if b.text() == "Paste levels").click()
        assert table.levels() == rows
        assert "205 s per cycle" in editor.summary.text()
        assert editor.plot.isVisible() and editor.plot.curve.yData[-1] == 19
        table.setCurrentCell(37, 0)
        app.clipboard().setText("-150\t0.5\n150\t0.75")
        editor.paste_levels()
        patched = rows[:37] + [["-150", "0.5"], ["150", "0.75"]] + rows[39:]
        assert table.levels() == patched
        assert min(editor.plot.curve.yData) == -150 and max(editor.plot.curve.yData) == 150
        app.clipboard().setText("missing duration")
        editor.paste_levels()
        assert editor.error.isVisible() and table.levels() == patched
        next(b for b in editor.findChildren(QPushButton) if b.text() == "Add level").click()
        assert table.currentRow() == 40 and table.levels()[-1] == ["0", "1"]
        next(b for b in editor.findChildren(QPushButton) if b.text() == "Remove level").click()
        assert table.levels() == patched
        assert panel.state() == original
        buttons.button(QDialogButtonBox.Cancel).click()

    def paste_and_apply(dialog, editor, buttons):
        app.clipboard().setText("\n".join("\t".join(row) for row in rows))
        editor.paste_levels()
        table = editor.table
        dialog.resize(720, 960)
        app.processEvents()
        assert table.viewport().height() >= 30 * table.rowHeight(0)
        table.setCurrentCell(39, 1)
        table.item(39, 1).setText("invalid")
        ok = buttons.button(QDialogButtonBox.Ok)
        ok.click()
        assert dialog.isVisible() and "Row 40" in editor.error.text()
        assert not editor.plot.isVisible()
        table.editItem(table.currentItem())
        entry = table.findChild(QLineEdit)
        entry.setText("2.25")
        ok.click()
        assert not dialog.isVisible()

    try:
        open_options(paste_and_cancel)
        assert panel.state() == original
        open_options(paste_and_apply)
        rows[-1][1] = "2.25"
        assert panel.table.levels() == rows
        assert [(s.p("level"), s.duration) for s in panel.build().segments] == [
            (float(v), float(d)) for v, d in rows]
        assert panel.plot.curve.yData[-1] == 19
        assert not settings.contains("quick/defaults/cycle")

        def save_default(dialog, editor, buttons):
            assert editor.table.levels() == rows
            next(b for b in dialog.findChildren(QPushButton) if b.text() == "Set as default").click()
        open_options(save_default)
        assert json.loads(settings.value("quick/defaults/cycle"))["levels"] == rows
        assert not ws.output.armed and not ws.protocols.active
    finally:
        panel.close()
        ws.shutdown()


def test_named_cycling_protocol_survives_restart(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QInputDialog, QMessageBox, QPushButton
    from lda.core.workstation import Workstation
    from lda.protocols.models import Protocol, Segment
    from lda.ui.main_window import MainWindow
    from lda.ui.widgets.cycle_levels import CycleLevelsEditor

    app = QApplication.instance() or QApplication([])
    name = "±150 mV long cycle"
    pairs = [(i - 20, 0.25 * (i + 1)) for i in range(40)]
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: (name, True))
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, message: messages.append(message))

    def window():
        ws = Workstation(data_root=tmp_path / "data", library_dir=tmp_path / "protocols")
        return MainWindow(ws, QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))

    def interact(panel, action):
        def run(dialog):
            dialog.show()
            app.processEvents()
            action(dialog, dialog.findChild(CycleLevelsEditor))
            return dialog.result()
        monkeypatch.setattr(QDialog, "exec", run)
        panel.options()

    def save_draft(dialog, editor):
        editor.table.set_levels(pairs)
        editor.cycles.setValue(7)
        editor.end.setCurrentIndex(editor.end.findData("previous"))
        editor.record.setChecked(False)
        save = next(b for b in editor.findChildren(QPushButton) if b.text() == "Save protocol…")
        save.click()
        assert editor.saved.current_name() == name and editor.saved.names() == [name]
        original = editor.library.load(name)
        assert original.trial_type == ""  # Follow the session's trial type when run.
        editor.table.item(0, 0).setText("-150")
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.No)
        save.click()
        assert editor.library.load(name) == original
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
        save.click()
        updated = editor.library.load(name)
        assert updated.id == original.id and updated.version == original.version + 1
        assert updated.segments[0].p("level") == -150
        dialog.reject()

    w = window()
    try:
        panel = w.quick.by_key["cycle"]
        initial = panel.state()
        interact(panel, save_draft)
        assert panel.state() == initial
        assert w.library_tab._name() == name and w.builder.name.findData(name) >= 0
        assert not w.ws.monitoring and not w.ws.protocols.active
    finally:
        w.close()

    w = window()
    try:
        panel = w.quick.by_key["cycle"]
        original = w.ws.library.load(name)
        assert original.record is False and original.end_behavior == "previous"
        assert len(original.segments) == 41 and original.segments[-1].p("count") == 7
        w.ws.library.save(Protocol(name="Not a cycle", kind="custom"))
        w.ws.library.save(Protocol(name="Builder cycle", kind="cycle", segments=[Segment("ramp")]))
        initial = panel.state()

        def recall(dialog, editor):
            assert editor.saved.names() == [name, "Builder cycle"]  # saved here first, Builder file after
            editor.saved.list.setCurrentRow(1)
            assert not editor.saved.load_b.isEnabled()  # listed, greyed out, cannot be loaded
            editor.load_protocol("Builder cycle")
            assert len(messages) == 1 and "Builder" in messages[0]
            # The draft has no saved source, so loading asks before replacing it.
            monkeypatch.setattr(QMessageBox, "exec", lambda box: next(
                b for b in box.buttons() if b.text() == "Load and discard changes").click())
            editor.saved.list.setCurrentRow(0)
            editor.saved.load_b.click()
            assert editor.cycles.value() == 7 and not editor.record.isChecked()
            assert editor.table.numeric_levels() == [(-150.0, pairs[0][1]), *pairs[1:]]
            assert panel.state() == initial
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()

        interact(panel, recall)
        assert panel.build() == original
        assert not w.ws.monitoring and not w.ws.protocols.active
        captured = []
        monkeypatch.setattr(w.ws, "run_protocol", captured.append)
        w._fill_run_menu()
        next(a for a in w.run_menu.actions() if a.text() == name).trigger()
        panel.run()
        assert len(captured) == 2 and captured[0] == captured[1]
        assert captured[0].name == name and captured[0].trial_type == w.ws.trial_type
    finally:
        w.close()


def test_psd_tab_calibrated_input_spectra(tmp_path):
    import numpy as np
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from lda.core.ring_buffer import RingBuffer
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path, library_dir=tmp_path / "lib")
    w = MainWindow(ws, QSettings(str(tmp_path / "psd.ini"), QSettings.IniFormat))
    tab = w.psd_tab
    try:
        assert w.plot_split.indexOf(tab) == 1 and not w.psd_b.isChecked()
        assert tab.channel.currentData() == ws.profile.amplifier.current_channel
        assert not tab.timer.isActive()
        channels = ws.profile.inputs()
        rate = ws.profile.sample_rate
        t = np.arange(int(rate)) / rate
        # Exact FFT-bin frequencies; both signals have amplitude 4 in calibrated units.
        signals = [(i + 1) * 64 * rate / 4096 for i in range(len(channels))]
        raw = np.stack([c.to_raw(13 + 4 * np.sin(2 * np.pi * f * t)) for c, f in zip(channels, signals)])
        ws.acquisition.ring = RingBuffer(len(channels), len(t))
        ws.acquisition.ring.append(0, raw)
        ws.monitoring = True
        w.psd_b.setChecked(True)
        w.show()
        app.processEvents()
        assert tab.timer.isActive()
        for i, (c, peak) in enumerate(zip(channels, signals)):
            tab.channel.setCurrentIndex(i)
            tab.refresh()
            x, y = tab.curve.xData, tab.curve.yData
            assert x[y.argmax()] == pytest.approx(peak)
            assert sum(y) * rate / 4096 == pytest.approx(8)
            assert c.unit in tab.plot.getAxis("left").labelText
        w.psd_b.setChecked(False)
        assert not tab.timer.isActive()
    finally:
        ws.monitoring = False
        w.close()


def test_data_overview_after_amplifier_change(tmp_path, ui_sim_clock):
    from PySide6.QtCore import QSettings
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow
    from lda.storage.tdms_reader import RecordingFile

    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path, library_dir=tmp_path / "lib")
    w = MainWindow(ws, QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat))
    w.show()
    try:
        w.toggle_monitoring(True)
        w.toggle_recording(True)
        QTest.qWait(250)
        w.navigate("hw")
        w._set_amp("alpha", 2.0)
        QTest.qWait(250)
        w.toggle_recording(False)
        for _ in range(150):
            ws.poll()
            QTest.qWait(20)
            if ws.recording.idle:
                break
        path = ws.recording.last_session.path
        with RecordingFile(path) as file:
            assert any(marker["kind"] == "amplifier_change" for marker in file.markers)
            current = next(c for c in file.channels if c.props.get("channel_id") == ws.profile.amplifier.current_channel)
            change = next(m["file_sample"] for m in file.markers if m["kind"] == "amplifier_change")
            for index in (change - 1, change):
                assert 0 <= index < current.length
                raw = file.read(current, index, index + 1, physical=False)[0]
                factor = current.scale if index < change else ws.profile.channel(ws.profile.amplifier.current_channel).scale
                assert file.read(current, index, index + 1)[0] == pytest.approx(raw * factor + current.offset)
        w.open_in_viewer(path)
        for _ in range(100):
            QTest.qWait(20)
            if w.viewer.overview_key == path and w.data_files.currentItem() is not None:
                break
        assert w.viewer.overview_key == path
        assert ws.monitoring
        assert w.data_files.currentItem().data(256) == str(path)
        assert w.viewer.overview_curve.xData.size > 1
    finally:
        ws.stop_all()
        ws.stop_monitoring()
        w.close()
        app.processEvents()


def test_file_browser_groups_pipettes_and_reads_other_experiment(tmp_path):
    from lda.ui.panels.recording_files import RecordingFiles
    from lda.storage.file_manager import ExperimentManager
    from nptdms import RootObject, TdmsWriter
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    em = ExperimentManager(tmp_path, simulated=True)

    def save():
        em.save()
        path = em.next_file("IV")
        with TdmsWriter(path) as writer:
            writer.write_segment([RootObject({"trial_type": "IV", "trial_label": "bare",
                                             "sample_count": 2500, "sample_rate": 5000})])
        return path

    first = save()
    em.new_pipette()
    second = save()
    other = ExperimentManager(tmp_path, simulated=True)
    other.metadata["experiment"]["id"] = "Other"
    other.save()
    catalog = RecordingFiles(app)
    try:
        _, _, experiments, groups = catalog._read(second.parent, em.experiment_id, None, True)
        assert set(experiments.values()) == {em.experiment_id, "Other"}
        assert groups[first.parent][0].duration == 0.5
        assert groups[second.parent][0].label == "bare"
        assert {row.path for rows in groups.values() for row in rows} == {first, second}
    finally:
        catalog.shutdown()


def test_status_bar_uses_worker_buffer_snapshot(tmp_path, ui_sim_clock, monkeypatch):
    import threading
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), tmp_path / "data", tmp_path / "lib")
    w = MainWindow(ws, QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    w.toggle_monitoring(True)
    def backlog():
        assert threading.current_thread() is not threading.main_thread(), "GUI entered DAQ"
        return 321
    monkeypatch.setattr(ws.backend, "input_backlog", backlog)
    try:
        deadline = time.monotonic() + 1
        while ws.acquisition.stats.get("input_backlog") != 321 and time.monotonic() < deadline:
            time.sleep(.01)
        w._update_ui()
        assert "321 samples" in w.st["buf"].text()
    finally:
        ws.stop_monitoring()
        w.close()


def test_unsaved_event_log_indicator_stays_until_the_entries_are_written(tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path / "d", library_dir=tmp_path / "lib")
    ws.experiment.journal_fallback = tmp_path / "fallback.jsonl"
    w = MainWindow(ws, QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    w.show()
    app.processEvents()
    assert not w.journal_label.isVisible()
    ws.experiment.claim_file("IV")
    (tmp_path / "d").rename(tmp_path / "offline")
    (tmp_path / "d").write_text("not a folder")
    ws.add_event("Membrane formed", "")
    ws.poll()
    app.processEvents()
    assert w.journal_label.isVisible() and w.journal_label.text() == "● Event log not saved (1)"
    (tmp_path / "d").unlink()
    (tmp_path / "offline").rename(tmp_path / "d")
    assert ws.experiment.retry_unsaved(force=True) == 0
    ws.poll()
    app.processEvents()
    assert not w.journal_label.isVisible()
    w.close()
