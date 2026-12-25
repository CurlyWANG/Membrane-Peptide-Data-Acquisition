"""File note on the Data page: which log it goes to, when it is saved, and what happens when saving fails."""
import json
import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from lda.reports.experiment import generate_report
from lda.storage.file_manager import ExperimentManager
from lda.storage.file_notes import ACQUISITION_NOTE, NoteTarget, read_file_notes
from lda.storage.report_files import journal_dir
from lda.ui.dialogs.data_viewer import NO_NOTE
from lda.ui.main_window import MainWindow
from lda.ui.panels.recording_files import FileSummary
from test_data_browser import enter, listed, open_window, wait  # noqa: F401
from tools.dev.data_page_samples import build_experiment, detection, write_recording


@pytest.fixture
def data(tmp_path):
    return build_experiment(tmp_path / "data", long_seconds=3)


@pytest.fixture
def window(open_window, data):  # noqa: F811
    w = open_window()
    enter(w)
    assert w.viewer.path == data["step"]
    return w


def choose(w, path):
    """Select a file as the arrow keys do."""
    w.data_files.setCurrentItem(w.data_files.item_for(path))


def write(w, text):
    w.viewer.note.setFocus()
    w.viewer.note.selectAll()
    w.viewer.note.insert(text)          # like typing: marks the text as modified
    assert w.viewer.note.isModified()


def saved(path, pipette=2, experiment="SIM-A22"):
    return read_file_notes(NoteTarget(path, experiment, pipette)).get(path.name)


def selected(w):
    return w.data_files.currentItem().data(Qt.UserRole)


@pytest.fixture
def broken(window, monkeypatch):
    """The event log cannot be written until broken.undo()."""
    def no_space(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(window.ws.experiment, "_append_jsonl", no_space)
    return monkeypatch


# ---------------------------------------------------------------- where a note goes

def test_saves_through_workstation_journal(window, data):
    write(window, "孔 1 稳定 <10 pA>")
    assert window.viewer.save_note()
    events = [json.loads(line) for line in (journal_dir(data["step"].parent) / "events.jsonl")
              .read_text(encoding="utf-8").splitlines()]
    notes = [e for e in events if e["type"] == ACQUISITION_NOTE]
    assert [(e["recording"], e["description"], e["note_kind"]) for e in notes] == [
        (data["step"].name, "孔 1 稳定 <10 pA>", "acquisition")]
    fresh = ExperimentManager(window.ws.experiment.data_root)
    assert fresh.file_note(NoteTarget(data["step"], "SIM-A22", 2)) == "孔 1 稳定 <10 pA>"


def test_target_uses_files_own_experiment_and_pipette(window, data):
    choose(window, data["seal"])
    assert window.viewer.note_target == NoteTarget(data["seal"], "SIM-A22", 1)     # before the file was read
    listed(window)
    assert window.viewer.note_target == NoteTarget(data["seal"], "SIM-A22", 1)
    write(window, "seal of P01")
    assert window.viewer.save_note()
    assert saved(data["seal"], 1) == "seal of P01" and saved(data["seal"], 2) is None


@pytest.mark.parametrize("folder", ["Pipette-01", "Pipette-01__DPhPC"])
def test_note_for_other_experiment_file_lands_in_its_journal_and_report_reads_it(open_window, tmp_path, folder):  # noqa: F811
    paths = build_experiment(tmp_path / "data", "SIM-OTHER", long_seconds=3)
    path = paths["seal"]
    if folder != path.parent.name:
        path.parent.rename(path.parent.parent / folder)
        path = path.parent.parent / folder / path.name
    w = open_window("SIM-A22")
    w.navigate("data")
    listed(w)
    w.data_experiment.setCurrentIndex(w.data_experiment.findText("SIM-OTHER"))
    w.data_experiment.activated.emit(w.data_experiment.currentIndex())
    listed(w)
    choose(w, path)
    listed(w)
    write(w, "other experiment <note>")
    assert w.viewer.save_note()
    log = tmp_path / "data" / "SIM-OTHER" / "Reports" / "Logs" / folder / "events.jsonl"
    assert "other experiment <note>" in log.read_text(encoding="utf-8")
    logs = [p for p in (tmp_path / "data").rglob("events.jsonl") if "other experiment" in p.read_text(encoding="utf-8")]
    assert logs == [log]
    cards = generate_report(tmp_path / "data" / "SIM-OTHER").read_text(encoding="utf-8")
    assert "other experiment &lt;note&gt;" in cards


def test_same_target_as_session_bar(open_window):  # noqa: F811
    w = open_window()
    ws = w.ws
    ws.start_monitoring()
    ws.start_recording()
    time.sleep(.2)
    ws.stop_recording()
    wait(lambda: ws.poll() or ws.recording.idle)
    ws.stop_monitoring()
    enter(w)
    w.open_in_viewer(ws.recording.last_session.path)
    listed(w)
    assert w.viewer.note_target == ws.file_note_target()


def test_external_file_note_disabled_with_reason(window, tmp_path):
    lone = tmp_path / "elsewhere" / "copy.tdms"
    lone.parent.mkdir()
    write_recording(lone, *detection(seconds=1))
    window.viewer.open(lone)                # an LDA recording, but outside an experiment folder
    listed(window)
    assert window.viewer.file and not window.viewer.note.isEnabled()
    assert window.viewer.note.placeholderText() == window.viewer.note.toolTip() == NO_NOTE
    assert window.viewer.save_note()
    assert not list(tmp_path.glob("Reports"))


def test_unchanged_text_writes_nothing(window, data):
    write(window, "once")
    assert window.viewer.save_note()
    log = journal_dir(data["step"].parent) / "events.jsonl"
    before = log.read_bytes()
    write(window, "once")
    assert window.viewer.save_note()
    choose(window, data["iv"])
    window.navigate("exp")
    assert log.read_bytes() == before


def test_pasted_lines_become_one_line(window, data):
    window.viewer.note.setFocus()
    QApplication.clipboard().setText("first\nsecond")
    window.viewer.note.paste()
    assert window.viewer.save_note()
    assert saved(data["step"]) == window.viewer.note.text() == "first second"


def move_to_data_folder(paths, key):
    path = paths[key]
    target = path.parent / "Data" / path.name
    target.parent.mkdir()
    return path.rename(target)


def make_siblings(paths, key):
    """Flat folder pattern: the pipette folder is beside the experiment folder."""
    path = paths[key]
    root = path.parent.parent
    (root / "experiment.json").write_text(json.dumps(
        dict(experiment=dict(id=root.name), pipette_layout="siblings")), encoding="utf-8")
    folder = path.parent.rename(root.parent / f"{root.name}-P01")
    return folder / path.name


@pytest.mark.parametrize("layout", [move_to_data_folder, make_siblings])
def test_note_of_a_file_opened_by_hand_reaches_the_report(open_window, tmp_path, layout):  # noqa: F811
    path = layout(build_experiment(tmp_path / "data", "SIM-OTHER", long_seconds=1), "seal")
    w = open_window("SIM-A22")
    enter(w)
    w.viewer.open(path, dialog=True)        # not in the list of this experiment
    listed(w)
    assert w.viewer.note.isEnabled()
    write(w, "opened by hand")
    assert w.viewer.save_note()
    logs = [p for p in (tmp_path / "data").rglob("events.jsonl")]
    folder = path.parent.parent if path.parent.name == "Data" else path.parent
    assert logs == [tmp_path / "data" / "SIM-OTHER" / "Reports" / "Logs" / folder.name / "events.jsonl"]
    assert "opened by hand" in generate_report(tmp_path / "data" / "SIM-OTHER").read_text(encoding="utf-8")
    assert read_file_notes(w.viewer.note_target)[path.name] == "opened by hand"


def test_listed_data_folder_note_reaches_the_report(open_window, tmp_path):  # noqa: F811
    path = move_to_data_folder(build_experiment(tmp_path / "data", long_seconds=1), "seal")
    w = open_window()
    enter(w)
    choose(w, path)
    listed(w)
    write(w, "in Data")
    assert w.viewer.save_note()
    assert "in Data" in generate_report(tmp_path / "data" / "SIM-A22").read_text(encoding="utf-8")
    w._refresh_data_files()
    listed(w)
    assert w.data_files.rows[str(path)].note == "in Data"


def test_no_note_where_the_report_would_not_find_the_file(open_window, tmp_path):  # noqa: F811
    paths = build_experiment(tmp_path / "data", "SIM-OTHER", long_seconds=1)
    stray = tmp_path / "data" / "copies" / paths["seal"].name     # beside an experiment that keeps its pipettes inside
    stray.parent.mkdir()
    paths["seal"].rename(stray)
    w = open_window("SIM-A22")
    enter(w)
    w.viewer.open(stray)
    listed(w)
    assert w.viewer.file and not w.viewer.note.isEnabled()


def test_open_other_uses_the_listed_row(window, data, monkeypatch):
    monkeypatch.setattr("lda.ui.dialogs.data_viewer.QFileDialog.getOpenFileName",
                        lambda *a, **k: (data["iv"].as_posix(), ""))
    window.open_viewer_dialog()
    assert window.viewer.path == data["iv"] and window.viewer.row is window.data_files.rows[str(data["iv"])]
    assert window.viewer.note.isEnabled()       # at once, not after the file was read


def test_note_available_when_the_listed_header_was_unreadable(window, data):
    path = data["iv"]
    window.viewer.open(path, FileSummary(path, "", "", None, 0, 0., error="still being created"))
    listed(window)
    assert window.viewer.note.isEnabled() and window.viewer.note_target == NoteTarget(path, "SIM-A22", 2)


# ---------------------------------------------------------------- when it is saved

def test_enter_saves_and_focus_returns_to_list(window, data):
    window.activateWindow()
    write(window, "enter")
    QTest.keyClick(window.viewer.note, Qt.Key_Return)
    assert saved(data["step"]) == "enter"
    wait(window.data_files.hasFocus)
    QTest.keyClick(window.data_files, Qt.Key_Down)
    listed(window)
    assert window.viewer.path != data["step"]


def test_ime_composing_enter_does_not_save(window, data):
    window.activateWindow()
    write(window, "x")
    wait(window.viewer.note.hasFocus)
    QApplication.sendEvent(window.viewer.note, QInputMethodEvent("ceshi", []))
    QTest.keyClick(window.viewer.note, Qt.Key_Return)
    assert saved(data["step"]) is None and window.viewer.note.hasFocus()
    done = QInputMethodEvent()
    done.setCommitString("测试")
    QApplication.sendEvent(window.viewer.note, done)
    QTest.keyClick(window.viewer.note, Qt.Key_Return)
    assert "测试" in saved(data["step"])


def test_saved_when_focus_leaves(window, data):
    window.activateWindow()
    write(window, "left the field")
    wait(window.viewer.note.hasFocus)
    window.data_files.setFocus()
    assert saved(data["step"]) == "left the field"


def test_unsaved_note_saved_to_previous_file_on_switch(window, data):
    write(window, "belongs to step")
    choose(window, data["iv"])
    assert saved(data["step"]) == "belongs to step" and saved(data["iv"]) is None
    assert window.viewer.note.text() == ""
    choose(window, data["step"])
    assert window.viewer.note.text() == "belongs to step"


def test_saved_on_page_change(window, data):
    write(window, "page")
    window.navigate("exp")
    assert saved(data["step"]) == "page" and window.stack.currentIndex() == 0


def test_saved_on_close(window, data):
    write(window, "close")
    assert window.close()
    assert saved(data["step"]) == "close"


def test_saved_before_folder_is_renamed(window, data):
    write(window, "before rename")
    wait(lambda: window._release_folder(data["step"].parent))
    assert saved(data["step"]) == "before rename" and window.viewer.path is None


# ---------------------------------------------------------------- failures

def test_failure_keeps_text_and_blocks_switch(window, data, broken):
    write(window, "important")
    choose(window, data["iv"])
    viewer = window.viewer
    assert viewer.path == data["step"] and viewer.note.text() == "important" and viewer.note.isModified()
    assert selected(window) == str(data["step"])
    assert viewer.note_bar.isVisible() and "disk full" in viewer.note_problem.text()
    assert viewer.note_discard.text() == "Discard note and continue"
    broken.undo()
    viewer.note_retry.click()               # saved, and then the file the operator asked for
    assert saved(data["step"]) == "important"
    assert viewer.path == data["iv"] and selected(window) == str(data["iv"]) and viewer.note_bar.isHidden()


def test_failure_with_mouse_keeps_selection(window, data, broken):
    write(window, "important")
    files = window.data_files
    QTest.mouseClick(files.viewport(), Qt.LeftButton, pos=files.visualItemRect(files.item_for(data["iv"])).center())
    assert window.viewer.path == data["step"]
    assert [item.data(Qt.UserRole) for item in files.selectedItems()] == [str(data["step"])]
    window.viewer.discard_note()


def test_discard_continues_to_the_chosen_file(window, data, broken):
    write(window, "drop me")
    choose(window, data["iv"])
    QTest.mouseClick(window.viewer.note_discard, Qt.LeftButton)
    assert window.focusWidget() is window.data_files        # the arrow keys work at once
    listed(window)
    assert window.viewer.path == data["iv"] and selected(window) == str(data["iv"])
    assert window.viewer.note.text() == "" and window.viewer.note_bar.isHidden()
    choose(window, data["step"])
    assert window.viewer.note.text() == ""


@pytest.fixture
def fails_once(window, monkeypatch):
    """The first write fails, every later one would work. Returns the texts that were tried."""
    tried, append = [], window.ws.experiment._append_jsonl

    def flaky(name, event, *args, **kwargs):
        tried.append(event["description"])
        if len(tried) == 1:
            raise OSError("disk full")
        return append(name, event, *args, **kwargs)
    monkeypatch.setattr(window.ws.experiment, "_append_jsonl", flaky)
    return tried


def fail_with_enter(w, text):
    w.activateWindow()
    write(w, text)
    wait(w.viewer.note.hasFocus)
    QTest.keyClick(w.viewer.note, Qt.Key_Return)
    assert w.viewer.note_bar.isVisible() and w.viewer.note.text() == text


def test_enter_that_fails_tries_only_once(window, fails_once):
    fail_with_enter(window, "once")
    assert fails_once == ["once"]


def fail_on_switch(w, text, other):
    """Unlike Enter, this leaves Qt with an editingFinished to emit when the box loses the focus."""
    w.activateWindow()
    write(w, text)
    wait(w.viewer.note.hasFocus)
    choose(w, other)
    assert w.viewer.note_bar.isVisible() and w.viewer.note.text() == text and w.viewer.note.hasFocus()


def test_discard_click_does_not_save_the_note(window, data, fails_once):
    fail_on_switch(window, "drop me", data["iv"])
    QTest.mouseClick(window.viewer.note_discard, Qt.LeftButton)
    assert fails_once == ["drop me"] and saved(data["step"]) is None
    assert window.viewer.path == data["iv"] and window.viewer.note.text() == "" and window.viewer.note_bar.isHidden()


def test_retry_click_saves_once(window, data, fails_once):
    fail_on_switch(window, "keep me", data["iv"])
    QTest.mouseClick(window.viewer.note_retry, Qt.LeftButton)
    assert fails_once == ["keep me"] * 2 and saved(data["step"]) == "keep me"


@pytest.mark.parametrize("way", ["button", "F12"])
@pytest.mark.parametrize("failed", [True, False])
def test_stop_all_comes_before_any_note_is_written(window, data, monkeypatch, way, failed):
    ws, order = window.ws, []
    ws.start_monitoring()
    window._update_ui()
    window.activateWindow()
    if failed:
        with monkeypatch.context() as patch:
            def no_space(*args, **kwargs):
                raise OSError("disk full")
            patch.setattr(ws.experiment, "_append_jsonl", no_space)
            fail_on_switch(window, "typed", data["iv"])
    else:
        write(window, "typed")
        wait(window.viewer.note.hasFocus)
    stop, note = ws.stop_all, ws.experiment.set_file_note
    monkeypatch.setattr(ws, "stop_all", lambda: (order.append("stop"), stop()))
    monkeypatch.setattr(ws.experiment, "set_file_note", lambda *a: (order.append("note"), note(*a))[1])
    if way == "button":
        QTest.mouseClick(window.page_stop, Qt.LeftButton)
    else:
        QTest.keyClick(window.viewer.note, Qt.Key_F12)
    assert order[:1] == ["stop"]
    window.viewer.discard_note()


def test_failure_blocks_page_change_until_discarded(window, broken):
    write(window, "drop me")
    window.nav["exp"].click()
    assert window.stack.currentWidget() is window.data_page and window.nav["data"].isChecked()
    window.viewer.note_discard.click()
    assert window.stack.currentIndex() == 0 and window.nav["exp"].isChecked()


def test_failure_blocks_close_until_discarded(window, broken):
    write(window, "drop me")
    assert not window.close() and window.isVisible()
    assert window.viewer.note_bar.isVisible() and window.viewer.note.text() == "drop me"
    window.viewer.note_discard.click()
    assert not window.isVisible()


@pytest.mark.parametrize("way", ["button", "F12"])
def test_stop_all_works_while_note_is_not_saved(window, data, monkeypatch, way):
    ws = window.ws
    ws.start_monitoring()
    ws.start_recording()
    write(window, "not saved")
    with monkeypatch.context() as patch:
        def no_space(*args, **kwargs):
            raise OSError("disk full")
        patch.setattr(ws.experiment, "_append_jsonl", no_space)
        choose(window, data["iv"])
        assert window.viewer.note_bar.isVisible() and QApplication.activeModalWidget() is None
        if way == "button":
            QTest.mouseClick(window.page_stop, Qt.LeftButton)
        else:
            window.activateWindow()
            QTest.keyClick(window, Qt.Key_F12)
        assert ws.recording.active is None and not ws.output.armed
        assert window.viewer.note.text() == "not saved" and window.viewer.note_bar.isVisible()
    window.viewer.discard_note()
    wait(lambda: ws.poll() or ws.recording.idle)


def test_missing_file_reports_error(window, data):
    write(window, "gone")
    data["step"].unlink()
    assert not window.viewer.save_note()
    assert "moved or deleted" in window.viewer.note_problem.text() and window.viewer.note.text() == "gone"
    window.viewer.discard_note()


def test_failed_note_holds_back_folder_rename(window, data, broken):
    write(window, "keep")
    assert not window._release_folder(data["step"].parent)
    assert not window._release_folder(data["step"].parent)      # polled again and again
    assert window.viewer.path == data["step"] and window.viewer.note.text() == "keep"
    window.viewer.discard_note()
    wait(lambda: window._release_folder(data["step"].parent))


# ---------------------------------------------------------------- the other note fields

def test_sync_both_directions(window, data):
    ws, target = window.ws, window.viewer.note_target
    assert window.session.note_target == target             # the last file is also in the session bar
    ws.save_file_note(target, "from session")
    window.ws.poll()
    wait(lambda: window.viewer.note.text() == "from session")
    assert "from session" in window.data_files.item_for(data["step"]).text()
    write(window, "from data page")
    window.viewer.save_note()
    wait(lambda: window.session.file_note.text() == "from data page")
    assert "from data page" in window.data_files.item_for(data["step"]).text()


def test_sync_does_not_overwrite_unsaved_text(window):
    write(window, "typing here")
    window.ws.save_file_note(window.viewer.note_target, "from session")
    wait(lambda: window.session.file_note.text() == "from session")
    assert window.viewer.note.text() == "typing here" and window.viewer.note.isModified()


def test_refresh_keeps_unsaved_note_text(window):
    write(window, "half a sen")
    window._refresh_data_files()
    listed(window)
    assert window.viewer.note.text() == "half a sen" and window.viewer.note.isModified()


def test_note_event_during_list_read_is_not_lost(window, data, monkeypatch):
    """A list read that began before the note was written must not bring the old text back."""
    import threading
    from lda.ui.panels.recording_files import RecordingFiles
    go, original = threading.Event(), RecordingFiles._with_notes
    started = threading.Event()

    def slow(files):
        result = original(files)
        started.set()
        go.wait(5)
        return result
    monkeypatch.setattr(RecordingFiles, "_with_notes", staticmethod(slow))
    window._refresh_data_files()
    wait(started.is_set)
    write(window, "new")
    window.viewer.save_note()
    go.set()
    listed(window)
    assert window.viewer.note.text() == "new"
    assert "new" in window.data_files.item_for(data["step"]).text()


def test_note_box_fits_narrow_window(window):
    window.resize(1024, 700)
    QApplication.processEvents()
    v = window.viewer
    assert v.note.width() >= 135 and v.readout.width() >= 135
    assert v.note_row.count() == 1 and v.tools.indexOf(v.note) == -1
    window.resize(1536, 824)
    QApplication.processEvents()
    assert v.note_row.count() == 0 and v.tools.indexOf(v.note) == 0
