import json
import sqlite3
import time
from pathlib import Path

import numpy as np
import pytest

from lda.reports.experiment import generate_report
from lda.storage.export_sources import Layout, discover
from lda.storage.file_manager import ExperimentManager
from lda.storage.file_notes import NoteTarget
from lda.storage.media_index import register, relative
from lda.storage.report_files import journal_dir
from tools.dev.report_conditions import write_tdms


def correct(em, lipid="DPhPC"):
    md = em.snapshot()
    md["lipid"]["type"] = lipid
    em.update(md)


def journal(folder):
    return [json.loads(line) for line in (journal_dir(folder) / "events.jsonl").read_text().splitlines()]


def test_move_and_report(tmp_path):
    em = ExperimentManager(tmp_path / "Data")
    path = em.claim_file("IV")
    old = path.parent
    index = em.media_index()
    ref = relative(index, old)
    write_tdms(path, np.arange(20), metadata={"media": {"index": ref}})
    original = path.read_bytes()
    register(index, "tdms", path, em.experiment_id, 1, "Cell1")
    em.set_file_note(NoteTarget(path, em.experiment_id, 1), "existing")
    layout = Layout(em.data_root, index.parent.parent)
    generate_report(old.parent)
    assert discover(layout)[0].report == ""
    time.sleep(.02)
    correct(em)
    new = em.folder()
    assert new.name == "Pipette-01__DPhPC"
    assert not old.exists() and not journal_dir(old).exists()
    assert (new / path.name).read_bytes() == original
    assert (new / ref).resolve() == index
    with sqlite3.connect(index) as db:
        assert db.execute("SELECT path FROM files").fetchone()[0] == relative(new / path.name, index.parent)
    assert em.file_note(NoteTarget(new / path.name, em.experiment_id, 1)) == "existing"
    assert em.state()["counter_folder"] == str(new)
    event = journal(new)[-1]
    assert event["type"] == "Folder renamed" and event["reason"] == "correction"
    assert event["old_name"] == old.name and event["new_name"] == new.name
    assert event["description"] == f"{old.name} → {new.name}"
    assert discover(layout)[0].report == "outdated"
    html = generate_report(new.parent).read_text()
    assert f"由 {old.name} 改为 {new.name}，此前录的文件内部和文件名仍记原条件。" in html
    assert discover(layout)[0].report == ""
    assert em.claim_file("IV") == new / "0001-IV-001.tdms"


@pytest.mark.parametrize("logs", [False, True])
def test_occupied_or_log_rollback_and_retry(tmp_path, monkeypatch, logs):
    em = ExperimentManager(tmp_path)
    old = em.claim_file("IV").parent
    rename = Path.rename
    blocked = journal_dir(old) if logs else old
    def busy(self, target):
        if self == blocked:
            raise PermissionError("busy")
        return rename(self, target)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", busy)
        correct(em)
    assert em.folder() == old and old.exists()
    event = journal(old)[-1]
    assert event["type"] == "Folder renamed" and event["new_name"] == old.name
    assert str(blocked) in event["error"] and "Kept the original name" in em.rename_error
    assert "save metadata again" in em.rename_error
    em.add_event("Note", "busy file released")
    correct(em)
    assert em.folder() != old and not em.rename_error


def test_double_failure_rejoins_logs_on_restart(tmp_path, monkeypatch, caplog):
    em = ExperimentManager(tmp_path)
    old = em.claim_file("IV").parent
    rename = Path.rename
    def busy(self, target):
        if self != old:
            raise PermissionError("busy")
        return rename(self, target)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", busy)
        correct(em)
        em.add_event("Note", "after split")
    actual = em.folder()
    assert actual.exists() and actual != old and str(actual) in caplog.text and str(journal_dir(old)) in caplog.text
    reopened = ExperimentManager(tmp_path)
    assert reopened.folder() == actual
    reopened.add_event("Note", "recovered")
    assert [ev["description"] for ev in journal(actual)[-2:]] == ["after split", "recovered"]
    assert not journal_dir(old).exists()


def test_defer_during_recording_and_writer_drain(tmp_path):
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile

    ws = Workstation(default_profile(), data_root=tmp_path / "Data", library_dir=tmp_path / "lib")
    try:
        ws.start_monitoring()
        ws.start_recording("IV")
        em = ws.experiment
        old = em.folder()
        correct(em, "A")
        correct(em, "B")
        ws.poll()
        assert em.folder() == old and journal(old)[-1]["type"] == "Metadata changed"
        time.sleep(.1)
        ws.stop_recording()
        deadline = time.monotonic() + 5
        while em.folder() == old and time.monotonic() < deadline:
            ws.poll()
            time.sleep(.01)
        assert em.folder().name == "Pipette-01__B"
        assert ws.recording.idle and ws.file_note_target().path.is_file()
        assert ws.file_note_target().path.parent == em.folder()
        assert len([e for e in journal(em.folder()) if e["type"] == "Folder renamed"]) == 1
    finally:
        ws.shutdown()


def test_viewer_and_file_list_follow_folder(tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path / "Data", library_dir=tmp_path / "lib")
    window = MainWindow(ws, QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    try:
        em = ws.experiment
        path = em.claim_file("IV")
        write_tdms(path, np.arange(100))
        window.viewer.open(path)
        window.recording_tab.refresh_files()
        correct(em)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            app.processEvents()
            ws.poll()
            if em.folder() != path.parent and window.recording_tab.files.rowCount() and window.viewer.file:
                break
            time.sleep(.01)
        assert em.folder() != path.parent
        assert window.viewer.file.path == em.folder() / path.name
        assert window.recording_tab.files.rowCount() == 1
        assert window.session.note_target.path == em.folder() / path.name
    finally:
        window.close()


def test_release_folder_cancels_resistance_and_csv(tmp_path, monkeypatch):
    """A renamed folder must have no open readers left. An export from or into another folder goes on."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.storage import csv_export
    from lda.storage.csv_export import CsvExportJob
    from lda.storage.tdms_reader import RecordingFile
    from lda.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path / "Data", library_dir=tmp_path / "lib")
    window = MainWindow(ws, QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    monkeypatch.setattr(csv_export, "CHUNK_ROWS", 10)
    # Never ends by itself: every chunk waits until the export is cancelled.
    monkeypatch.setattr(CsvExportJob, "_progress", lambda self, rows, total: self._stop.wait())
    resistance = []
    monkeypatch.setattr(window.file_resistance, "cancel", lambda: resistance.append(True))
    try:
        path = ws.experiment.claim_file("IV")
        write_tdms(path, np.arange(100))
        with RecordingFile(path) as rec:
            refs = rec.channels
        folder = path.parent
        job = CsvExportJob(path, tmp_path / "out.csv", refs, 0, 100)
        window.viewer.start_export(job)
        assert window._release_folder(tmp_path / "Data" / "elsewhere") and not job.cancelled
        assert not window._release_folder(folder) or job.future.done()
        assert job.cancelled and len(resistance) == 2
        deadline = time.monotonic() + 5
        while not window._release_folder(folder) and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        assert job.future.done() and not list(tmp_path.glob("out.csv*"))
        path.parent.rename(folder.with_name("renamed"))
    finally:
        window.close()


def test_destination_collision_keeps_both_directories(tmp_path):
    em = ExperimentManager(tmp_path)
    old = em.claim_file("IV").parent
    destination = old.with_name(old.name + "__DPhPC")
    destination.mkdir()
    correct(em)
    assert em.folder() == old and "already exists" in em.rename_error
    assert list(destination.iterdir()) == []
    assert journal(old)[-1]["error"] == em.rename_error


def test_retry_failed_correction_after_restart_with_unchanged_metadata(tmp_path, monkeypatch):
    em = ExperimentManager(tmp_path)
    old = em.claim_file("IV").parent
    with monkeypatch.context() as patch:
        def busy(self, target):
            raise PermissionError("busy")
        patch.setattr(Path, "rename", busy)
        correct(em)
    assert em.rename_error and old.exists()
    restored = ExperimentManager(tmp_path)
    restored.restore(json.loads(json.dumps(em.state())))
    assert restored.folder() == old
    assert restored.update(restored.snapshot()) == []
    assert restored.folder().name == "Pipette-01__DPhPC"
    assert not old.exists() and not restored.corrections_pending
    assert "error" not in journal(restored.folder())[-1]


def assert_save_keeps_folder(em, folder, *, resistance=None):
    assert em.folder() == folder
    renames = [event for event in journal(folder) if event["type"] == "Folder renamed"]
    md = em.snapshot()
    if resistance is not None:
        md["pipette"]["resistance"] = resistance
    em.update(md)
    assert folder.is_dir() and em.folder() == folder
    assert not em.corrections_pending
    assert [event for event in journal(folder) if event["type"] == "Folder renamed"] == renames


def test_save_after_returning_to_experiment_keeps_original_suffix(tmp_path):
    em = ExperimentManager(tmp_path)
    correct(em)
    original = em.claim_file("IV").parent
    em.select_experiment("B")
    correct(em, "POPC")
    em.claim_file("IV")
    em.select_experiment(original.parent.name)
    assert em.metadata["lipid"]["type"] == "POPC"
    assert_save_keeps_folder(em, original)


def test_resistance_after_returning_to_pipette_keeps_original_suffix(tmp_path):
    em = ExperimentManager(tmp_path)
    correct(em)
    original = em.claim_file("IV").parent
    em.new_pipette()
    correct(em, "POPC")
    md = em.snapshot()
    md["pipette"]["number"] = 1
    em.update(md)
    assert_save_keeps_folder(em, original, resistance="25")


@pytest.mark.parametrize("name", ["Pipette-01__DPhPC_bad", "Pipette-01", "Pipette-01__DPhPC (re-run)"])
def test_resistance_after_restart_keeps_manual_or_legacy_name(tmp_path, name):
    em = ExperimentManager(tmp_path)
    correct(em)
    original = em.claim_file("IV").parent
    manual = original.rename(original.with_name(name))
    restored = ExperimentManager(tmp_path)
    restored.restore(em.state())
    restored.add_event("Note", "after restart")
    assert_save_keeps_folder(restored, manual, resistance="25")


def test_changing_data_root_keeps_folder_at_destination(tmp_path):
    other = ExperimentManager(tmp_path / "other")
    correct(other, "POPC")
    original = other.claim_file("IV").parent
    em = ExperimentManager(tmp_path / "current")
    correct(em)
    em.data_root = other.data_root
    assert_save_keeps_folder(em, original)


def test_only_latest_failed_rename_with_matching_destination_is_retried(tmp_path):
    em = ExperimentManager(tmp_path)
    original = em.claim_file("IV").parent
    blocked = original.with_name("Pipette-01__DPhPC")
    blocked.mkdir()
    correct(em)
    assert journal(original)[-1]["requested_name"] == blocked.name
    blocked.rmdir()

    def return_with(lipid):
        em.new_pipette()
        correct(em, lipid)
        md = em.snapshot()
        md["pipette"]["number"] = 1
        em.update(md)

    return_with("POPC")
    assert_save_keeps_folder(em, original)  # Latest failure requested DPhPC, not POPC.
    correct(em, "DOPC")
    renamed = em.folder()
    assert renamed.name == "Pipette-01__DOPC"
    assert journal(renamed)[-1]["type"] == "Folder renamed"
    return_with("DPhPC")
    assert_save_keeps_folder(em, renamed)  # The later success supersedes that failure.
