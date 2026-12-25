"""What the operator reads on screen: names, live and last values, faults and unapplied settings."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from lda.ui.widgets.common import file_label


def settle():
    for _ in range(8):
        QApplication.processEvents()


@pytest.fixture
def window(tmp_path, ui_sim_clock):
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    w = MainWindow(ws, QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    w.show()
    w.ui_timer.stop()
    app.processEvents()
    w.resize(1536, 824)     # showing fits the window to the small offscreen screen
    settle()
    yield w
    ws.shutdown()
    ws.poll()
    w.close()
    settle()


# ---------------------------------------------------------------- names and wording

@pytest.mark.parametrize(("name", "shown"), [
    ("0000-IV-000.tdms", "0000-IV-000"), ("0000-IV-000-SIM.tdms", "0000-IV-000-SIM"), ("A.TDMS", "A"),
    ("0000-IV-000", "0000-IV-000"), ("a.tdms-copy", "a.tdms-copy"), ("a.tdms.tdms", "a.tdms"), ("", "")])
def test_file_label_drops_only_the_last_extension(name, shown):
    assert file_label(name) == shown


def test_recording_names_have_no_extension_on_screen_only(window):
    w, ws = window, window.ws
    w._update_ui()
    assert w.record_b.toolTip() == "0000-IV-000-SIM" == w.record_tile.toolTip()
    assert w.quick.iv.next_file.toolTip() == "0000-IV-000-SIM"
    assert w.recording_tab.status.text().endswith("Next file: 0000-IV-000-SIM")

    w.toggle_monitoring(True)
    w.toggle_recording(True)
    w._update_ui()
    w.session.sync_note()
    assert w.record_b.toolTip() == "0000-IV-000-SIM"
    assert "Recording 0000-IV-000-SIM\n" in w.recording_tab.status.text()
    assert w.session.file_note.placeholderText() == "Recording · 0000-IV-000-SIM"
    path = ws.recording.active.path
    assert path.name == "0000-IV-000-SIM.tdms", "the file keeps its extension"
    w.toggle_recording(False)
    w._update_ui()
    assert "Last file: 0000-IV-000-SIM (" in w.recording_tab.status.text()
    assert path.is_file()


def test_file_lists_drop_the_extension_but_keep_the_path(window):
    from types import SimpleNamespace
    folder = window.ws.experiment.folder()
    row = SimpleNamespace(path=folder / "0001-IV-001.tdms", trial=1, label="", duration=1.0, size=1e6, clock="10:00",
                          note="")
    window.navigate("data")
    root = window.ws.experiment.report_root()
    window._show_recording_files((folder, root, {root: "Exp"}, {folder: [row]}))
    cell = window.recording_tab.files.item(0, 0)
    assert cell.text() == "0001-IV-001" and cell.data(Qt.UserRole) == str(row.path)
    item = window.data_files.item(1)
    assert item.text().startswith("0001-IV-001\n") and item.toolTip() == str(row.path)
    window._filter_data_files("0001-IV-001.tdms")     # pasted from the file manager
    assert not item.isHidden()
    window._filter_data_files("0002")
    assert item.isHidden()


def test_step_panel_counts_trials(window):
    step = window.quick.step
    assert step.run_b.text() == "Run Trial"
    n = len(window.ws.sweep.values)
    value = window.ws.sweep.current_value
    assert step.status.text() == f"Trial 1 / {n} · {value:g} mV"
    window.ws.sweep.completed.add(0)
    step.update_trial()
    assert step.status.text() == f"Trial 1 / {n} · {value:g} mV · done"
    step.mode.setCurrentIndex(1)
    assert step.run_b.text() == "Run All"
