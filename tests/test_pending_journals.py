import json

import pytest

from lda.reports.experiment import experiment_folders
from lda.storage.file_manager import ExperimentManager
from lda.storage.report_files import journal_dir


def entries(path):
    return list(map(json.loads, path.read_text(encoding="utf-8").splitlines()))


@pytest.mark.parametrize("pattern", ["{experiment}/Pipette-{pipette:02d}", "{experiment}-P{pipette:02d}"])
def test_toolbar_switch_is_one_edit_and_reopens_last_pipette(tmp_path, pattern):
    manager = ExperimentManager(tmp_path)
    manager.folder_pattern = pattern
    manager.metadata["pipette"]["number"] = 7
    old = manager.experiment_id
    original = manager.claim_file("IV").parent
    manager.select_experiment("New", 123)
    assert manager.pipette == 1 and not manager.counters
    assert len(manager.events) == 1
    first = manager.claim_file("IV").parent
    assert entries(journal_dir(first, manager.report_root()) / "events.jsonl") == manager.events
    assert manager.events[0]["pipette"] == 1 and manager.events[0]["sample_index"] == 123
    assert manager.events[0]["fields"] == ["experiment.id", "pipette.number"]
    assert not list(tmp_path.rglob("*New*07*")) and not list((tmp_path / "New").rglob("*07*"))
    manager.select_experiment(old)
    assert manager.pipette == 7 and manager.folder() == original
    assert manager.next_number("IV") == 1


def test_pending_until_claim_and_no_empty_report_pipette(tmp_path):
    manager = ExperimentManager(tmp_path / "data")
    manager.journal_fallback = tmp_path / "fallback"
    manager.add_event("Note", "before")
    manager.new_pipette()
    md = manager.snapshot()
    md["custom"] = {str(i): str(i) for i in range(15)}
    md["lipid"]["type"] = "A"
    changed = manager.update(md)
    manager.log_protocol_run({"run_id": "pending"})
    expected = manager.events.copy()
    assert not manager.data_root.exists()
    assert manager.retry_unsaved(force=True) == 0 and not manager.journal_error
    assert [json.loads(e["entry"]) for e in entries(manager.journal_fallback)] == expected + [{"run_id": "pending"}]
    assert expected[1]["fields"] == changed and len(changed) == 16
    assert expected[1]["description"] == ", ".join(changed[:12])
    folder = manager.claim_file("IV").parent
    assert entries(journal_dir(folder) / "events.jsonl") == expected
    assert [ev["pipette"] for ev in expected] == [1, 2]
    assert entries(journal_dir(folder) / "protocol_runs.jsonl") == [{"run_id": "pending"}]
    md["lipid"]["type"] = "B"
    manager.update(md)
    assert manager.folder() != folder
    folder = manager.folder()
    assert entries(journal_dir(folder) / "events.jsonl") == manager.events
    manager.new_pipette()
    manager.add_event("Note", "never claimed")
    assert experiment_folders(folder.parent, {}, manager.experiment_id) == [folder]


def test_pending_flush_failure_enters_retry_queue(tmp_path, monkeypatch):
    manager = ExperimentManager(tmp_path)
    manager.add_event("Note", "before")
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError("offline")
        patch.setattr(manager, "_write_journal", fail)
        folder = manager.claim_file("IV").parent
        manager.add_event("Note", "after")
        assert manager.unsaved_entries == 2 and "offline" in manager.journal_error
    assert manager.retry_unsaved(force=True) == 0
    assert entries(journal_dir(folder) / "events.jsonl") == manager.events


def test_unrecorded_experiment_does_not_contaminate_new_first_event(tmp_path):
    manager = ExperimentManager(tmp_path)
    old = manager.experiment_id
    manager.new_pipette()
    previous = manager.add_event("New pipette")
    manager.select_experiment("New")
    folder = manager.claim_file("IV").parent
    assert entries(journal_dir(folder) / "events.jsonl") == [manager.events[-1]]
    assert manager.events[-1]["pipette"] == 1
    manager.select_experiment(old)
    folder = manager.claim_file("IV").parent
    assert entries(journal_dir(folder) / "events.jsonl")[0] == previous


def test_toolbar_new_experiment_without_recording_on_exit(tmp_path):
    from PySide6.QtWidgets import QApplication
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.panels.session_bar import SessionBar
    from lda.ui.theme import Theme

    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    ws.experiment.metadata["pipette"]["number"] = 8
    ws.experiment.set_counter(ws.trial_type, 14)
    ws.experiment.journal_fallback = tmp_path / "fallback"
    bar = SessionBar(ws, Theme("light"))
    try:
        bar.exp.setEditText("New")
        bar.exp.lineEdit().editingFinished.emit()
        assert bar.pip.value() == 1 and bar.trial_no.value() == 0
        assert [ev["pipette"] for ev in ws.experiment.events] == [1]
    finally:
        bar.close()
        ws.shutdown()
    assert not (tmp_path / "data").exists()
    assert json.loads(entries(tmp_path / "fallback")[0]["entry"])["pipette"] == 1


def test_legacy_recording_recovers_number_without_manifest(tmp_path):
    manager = ExperimentManager(tmp_path)
    folder = tmp_path / "Legacy" / "Pipette-06"
    folder.mkdir(parents=True)
    (folder / "first.tdms").touch()
    manager.select_experiment("Legacy")
    assert manager.pipette == 6
    assert entries(journal_dir(folder) / "events.jsonl") == manager.events


def test_return_to_recorded_pipette_flushes_pending_before_new_events(tmp_path):
    import time

    em = ExperimentManager(tmp_path)
    folder = em.claim_file("IV").parent
    em.add_event("Note", "A")
    md = em.snapshot()
    md["pipette"]["number"] = 2
    em.update(md)
    em.add_event("Note", "B")
    time.sleep(.01)  # wall_time has millisecond resolution
    md["pipette"]["number"] = 1
    em.update(md)
    em.add_event("Note", "C")
    before_claim = entries(journal_dir(folder) / "events.jsonl")
    assert em.claim_file("IV").parent == folder
    saved = entries(journal_dir(folder) / "events.jsonl")
    times = [event["wall_time"] for event in saved]
    assert times == sorted(times)
    assert [e["pipette"] for e in saved if e["type"] == "Metadata changed"] == [2, em.pipette]
    assert before_claim == saved == em.events


def test_legacy_events_without_recording_reset_to_first_pipette(tmp_path):
    em = ExperimentManager(tmp_path)
    em.metadata["pipette"]["number"] = 7
    em.claim_file("IV")
    old_log = tmp_path / "Legacy" / "Reports" / "Logs" / "Pipette-07"
    old_log.mkdir(parents=True)
    (old_log / "events.jsonl").write_text("{}\n")
    em.select_experiment("Legacy")
    assert em.pipette == 1 and not em.counters
    assert em.events[-1]["pipette"] == 1
    assert not (tmp_path / "Legacy" / "Pipette-01").exists()


def test_durable_note_does_not_pass_a_pending_entry_on_transient_failure(tmp_path, monkeypatch):
    from lda.storage.file_notes import NoteTarget

    em = ExperimentManager(tmp_path)
    path = em.claim_file("IV")
    path.touch()
    target = NoteTarget(path, em.experiment_id, 1)
    em.new_pipette()
    pending = em.add_event("Note", "before")
    write = em._write_journal
    attempts = []

    def once(*args):
        attempts.append(args)
        if len(attempts) == 1:
            raise OSError("transient")
        write(*args)

    monkeypatch.setattr(em, "_write_journal", once)
    note = em.set_file_note(target, "later")
    assert em.retry_unsaved(force=True) == 0
    assert entries(journal_dir(path.parent) / "events.jsonl") == [pending, note]
