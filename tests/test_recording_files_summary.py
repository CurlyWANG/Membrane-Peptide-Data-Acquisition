"""What the Data list knows about a file without reading its samples."""
import json
from types import SimpleNamespace

from nptdms import TdmsFile

from lda.storage.file_notes import ACQUISITION_NOTE
from lda.ui.panels.recording_files import RecordingFiles, _short_channels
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


def test_files_without_all_their_samples(tmp_path):
    folder = tmp_path / "SIM-A22" / "Pipette-01"
    n = 50_000
    write = lambda name, count: write_recording(folder / name, [0.] * count, [0.] * count)
    good, zero, half, head = write("a.tdms", n), write("b.tdms", 0), write("c.tdms", n), write("d.tdms", n)
    data = half.read_bytes()
    half.write_bytes(data[:len(data) // 2])
    head.write_bytes(data[:data.index(b"TDSm", 4)])         # cut before the first sampled segment
    rows = read(tmp_path, folder)
    assert [rows[p].fault for p in (good, zero, half, head)] == ["", "no samples", "incomplete", "no samples"]
    assert rows[half].details.startswith("Channel lengths differ: Voltage 50,000, Current ")
    assert rows[half].details.endswith(", Voltage Command 0 (header 50,000)")
    assert rows[good].duration == 1 and .3 < rows[half].duration < .6


def test_channels_of_one_length_below_the_header_are_not_said_to_differ():
    channels = [SimpleNamespace(name=name, length=400) for name in ("Voltage", "Current")]
    assert _short_channels(channels, 1000) == "Channels shorter than the header: Voltage 400, Current 400 (header 1,000)"
    assert _short_channels(channels, 400) == "" == _short_channels(channels, None)


def test_other_file_type_has_the_same_reason_as_the_viewer(tmp_path, caplog):
    folder = tmp_path / "SIM-A22" / "Pipette-01"
    folder.mkdir(parents=True)
    for name, content in (("a", b"not a TDMS file"), ("b", b""), ("c", b"nope")):
        (folder / f"{name}.tdms").write_bytes(content)
    found = read(tmp_path, folder).values()
    assert [row.error for row in found] == ["Not a TDMS file"] * 3
    assert all("File should either start with" in row.details for row in found)
    assert caplog.text.count("File should either start with") >= 3
