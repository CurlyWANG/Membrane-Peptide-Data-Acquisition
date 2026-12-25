"""What the Data list knows about a file without reading its samples."""
import json

from nptdms import TdmsFile

from lda.storage.file_notes import ACQUISITION_NOTE
from lda.ui.panels.recording_files import RecordingFiles
from tools.dev.data_page_samples import build_experiment, write_recording


def read(root, folder, name="SIM-A22"):
    catalog = RecordingFiles(None)
    try:
        _, _, _, groups = catalog._read(folder, name, None, True)
        return {row.path: row for rows in groups.values() for row in rows}
    finally:
        catalog.shutdown()


def test_header_only_read(tmp_path, monkeypatch):
    paths = build_experiment(tmp_path, long_seconds=3)

    def refuse(*args, **kwargs):
        raise AssertionError("the list must not read samples")
    for name in ("data_chunks", "as_dataframe"):
        monkeypatch.setattr(TdmsFile, name, refuse)
    from nptdms.tdms import TdmsChannel
    for name in ("__getitem__", "read_data", "data_chunks"):
        monkeypatch.setattr(TdmsChannel, name, refuse)
    rows = read(tmp_path, tmp_path / "SIM-A22" / "Pipette-02")
    assert set(rows) == set(paths.values()) and not any(row.error for row in rows.values())
    assert rows[paths["long"]].duration == 3


def test_summary_has_status_conditions_experiment_pipette(tmp_path):
    paths = build_experiment(tmp_path, long_seconds=3)
    rows = read(tmp_path, tmp_path / "SIM-A22" / "Pipette-02")
    iv, seal, bad = (rows[paths[key]] for key in ("iv", "seal", "incomplete"))
    assert (iv.trial, iv.status, iv.integrity, iv.fault) == ("IV", "completed", "ok", "")
    assert iv.conditions == dict(peptide="Alamethicin 0.5 µM", lipid="DPhPC", electrolyte="150 mM KCl")
    assert (iv.experiment, iv.pipette, iv.alpha, iv.simulated) == ("SIM-A22", 2, "1", True)
    assert seal.conditions["peptide"] == "" and seal.pipette == 1
    assert (bad.fault, bad.issues) == ("incomplete", "DAQ fault")


def test_in_progress_file_marked(tmp_path):
    folder = tmp_path / "SIM-A22" / "Pipette-01"
    path = write_recording(folder / "0000-Detection-000.tdms", [0.] * 10, [0.] * 10, file_status="incomplete")
    broken = folder / "0001-Detection-001.tdms"
    broken.write_bytes(b"not a TDMS file")
    rows = read(tmp_path, folder)
    assert rows[path].fault == "incomplete"
    assert rows[broken].fault == "unreadable" and rows[broken].error and rows[broken].duration is None


def test_notes_loaded_per_folder(tmp_path):
    paths = build_experiment(tmp_path, long_seconds=3)
    for pipette, name, text in ((1, "0000-IV-000-SIM.tdms", "good seal"), (2, "0000-IV-000-SIM.tdms", "second tip")):
        event = dict(id=f"e{pipette}", type=ACQUISITION_NOTE, recording=name, description=text, experiment="SIM-A22",
                     pipette=pipette)
        (tmp_path / "SIM-A22" / f"Pipette-{pipette:02d}" / "events.jsonl").write_text(
            json.dumps(event) + "\n", encoding="utf-8")
    rows = read(tmp_path, tmp_path / "SIM-A22" / "Pipette-02")
    assert (rows[paths["seal"]].note, rows[paths["iv"]].note, rows[paths["long"]].note) == ("good seal", "second tip", "")
