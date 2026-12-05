import json
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog

from lda.core.workstation import Workstation
from lda.hardware.config import default_profile
from lda.reports.experiment import generate_report
from lda.storage.file_manager import ExperimentManager
from lda.storage.report_files import journal_dir
from lda.storage.file_notes import ACQUISITION_NOTE, NoteTarget, read_file_notes
from lda.ui.main_window import MainWindow


def test_edit_during_rollover_and_review_specific_file(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    w = MainWindow(ws, QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    w.show()
    session = w.session
    def until(check):
        end = time.monotonic() + 6
        while not check() and time.monotonic() < end:
            ws.poll()
            app.processEvents()
            time.sleep(.012)
        assert check()
    try:
        assert not session.file_note.isEnabled()
        ws.record_options.mode = "segmented"
        ws.record_options.duration_s = .35
        ws.record_options.repeat_count = 2
        ws.start_monitoring()
        ws.start_recording()
        first = session.note_target
        assert first.path == ws.recording.active.path
        session.file_note.setFocus()
        session.file_note.insert("第一卷 <观察>")
        until(lambda: ws.recording.idle and ws.recording.last_session.path != first.path)
        assert session.note_target == first
        QTest.keyClick(session.file_note, Qt.Key_Return)
        last = session.note_target
        assert last != first and last.path == ws.recording.last_session.path
        assert not session.file_note.text()
        session.file_note.insert("停录后补记")
        session.trial_label.setFocus()
        app.processEvents()
        assert read_file_notes(first) == {first.path.name: "第一卷 <观察>", last.path.name: "停录后补记"}
        assert not ws.experiment.trial_label
        w.tabs.setCurrentWidget(w.recording_tab)
        tab = w.recording_tab
        until(lambda: tab.files.rowCount() == 2)
        headers = [tab.files.horizontalHeaderItem(i).text() for i in range(tab.files.columnCount())]
        assert headers == ["File", "Note", "Type", "Duration", "Size", "Time"]
        row = next(i for i in range(2) if tab.files.item(i, 0).text() == first.path.name)
        assert tab.files.item(row, 1).text() == "第一卷 <观察>"
        tab.files.selectRow(row)
        monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("复核 <现场>", True))
        tab.edit_note.click()
        assert tab.files.item(row, 1).text() == "复核 <现场>"
        assert session.file_note.text() == "停录后补记"
        result = generate_report(first.path.parent.parent)
        cards = result.read_text(encoding="utf-8").split('<section id="tl">')[1].split('</section>')[0]
        assert "实验期间备注" in cards and "复核 &lt;现场&gt;" in cards and "第一卷" not in cards
        monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("", True))
        tab.files.cellDoubleClicked.emit(row, 1)
        tab.files.cellDoubleClicked.emit(row, 0)
        assert w.viewer.file.path == first.path
        ws.experiment.new_pipette()
        session.refresh()
        assert session.note_target == last
        reopened = Workstation(default_profile(), data_root=ws.experiment.data_root, library_dir=tmp_path / "lib")
        reopened.experiment.restore(ws.experiment.state())
        try:
            assert reopened.file_note_target() == last
            assert reopened.experiment.file_note(first) == ""
            assert reopened.experiment.file_note(last) == "停录后补记"
        finally:
            reopened.shutdown()
        cards = generate_report(first.path.parent.parent).read_text(encoding="utf-8").split('<section id="tl">')[1].split('</section>')[0]
        assert "复核" not in cards and "停录后补记" in cards
        records = [json.loads(line) for line in (journal_dir(first.path.parent) / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        edits = [r for r in records if r["type"] == ACQUISITION_NOTE]
        assert [r["description"] for r in edits] == ["第一卷 <观察>", "停录后补记", "复核 <现场>", ""]
        assert all(r["note_kind"] == "acquisition" and r["pipette"] == 1 and r["sample_index"] is None for r in edits)
    finally:
        ws.stop_monitoring()
        w.close()


def test_failed_write_is_not_reported_as_saved(tmp_path, monkeypatch):
    exp = ExperimentManager(tmp_path)
    exp.save()
    path = exp.next_file("IV")
    path.touch()
    t = NoteTarget(path, exp.experiment_id, exp.pipette)
    exp.set_file_note(t, "before")
    def no_space(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(exp, "_append_jsonl", no_space)
    with pytest.raises(OSError, match="disk full"):
        exp.set_file_note(t, "after")
    assert exp.file_note(t) == "before"
    assert [e["description"] for e in exp.events] == ["before"]


def test_recover_note_after_partial_log_and_keep_analysis_separate(tmp_path):
    exp = ExperimentManager(tmp_path)
    exp.save()
    path = exp.next_file("IV")
    path.touch()
    target = NoteTarget(path, exp.experiment_id, exp.pipette)
    log = path.parent / "events.jsonl"
    log.write_bytes(b'{"interrupted":')
    exp.set_file_note(target, "recorded at bench")
    exp.add_event("Analysis note", "post-processing", recording=path.name, extra={"note_kind": "analysis"})
    assert read_file_notes(target) == {path.name: "recorded at bench"}
    assert exp.set_file_note(target, "recorded at bench") is None
    # Generic observations from older LDA versions continue to appear as observations.
    exp.add_event("Note", "legacy observation", recording=path.name)
    exp.add_event("Note", "general event")
    assert exp.file_note(target) == "recorded at bench · legacy observation"
    assert read_file_notes(target)[path.name] == exp.file_note(target)
    result = generate_report(path.parent.parent).read_text(encoding="utf-8")
    assert "legacy observation" in result
    card = result.split('<article class="row file')[1].split("</article>")[0]
    assert "recorded at bench · legacy observation" in card
    assert "post-processing" not in card and "general event" not in card


def test_last_file_on_restart_respects_experiment_in_custom_layout(tmp_path):
    from nptdms import RootObject, TdmsWriter
    from lda.storage.file_notes import latest_saved_recording
    exp = ExperimentManager(tmp_path)
    exp.folder_pattern = "{experiment}-{pipette}"
    exp.metadata["experiment"]["id"] = "Tube-018"
    exp.save()
    first = exp.next_file("IV")
    with TdmsWriter(first) as f:
        f.write_segment([RootObject({"metadata_json": json.dumps(exp.metadata)})])
    exp.metadata["experiment"]["id"] = "Tube-019"
    exp.save()
    other = exp.next_file("IV")
    with TdmsWriter(other) as f:
        f.write_segment([RootObject({"metadata_json": json.dumps(exp.metadata)})])
    assert latest_saved_recording(first.parent, "Tube-018", 1).path == first
