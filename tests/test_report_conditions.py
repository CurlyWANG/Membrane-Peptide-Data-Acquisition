"""Consumer-facing tests for the additional report JSON, using synthetic files only."""
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile

import numpy as np
from nptdms import ChannelObject, RootObject, TdmsWriter
import pytest

from lda.reports import segments
from lda.reports.experiment import generate_report
from lda.storage.tdms_reader import RecordingFile
from tools.dev.report_conditions import DEST, NAME, PIP, VERSION, build, extract, protocol, write_tdms


def exported(tmp_path, volts, **kwargs):
    folder = tmp_path / "Pipette-01"
    folder.mkdir()
    write_tdms(folder / "0013-test.tdms", volts, **kwargs)
    return extract(generate_report(tmp_path).read_text(encoding="utf-8"))["recordings"][0]


def intervals(row):
    return [(s["kind"], s["start_sample"], s["end_sample"]) for s in row["segments"]]


@pytest.fixture(scope="module")
def fixture_page(tmp_path_factory):
    dest = tmp_path_factory.mktemp("regenerated")
    build(dest)
    for name in ("report.html", "recording-conditions.json"):
        assert (dest/name).read_bytes() == (DEST/name).read_bytes()
    return (dest/"report.html").read_text(encoding="utf-8")


def test_portable_fixture_and_original_six_blocks(fixture_page):
    page = fixture_page
    assert len(page.encode()) < 300_000 and 'data-lda-report="1.0"' in page
    assert extract(page) == json.loads((DEST/"recording-conditions.json").read_text(encoding="utf-8"))
    assert "/Volumes/SIM/" in page
    for local in (Path.home().name, tempfile.gettempdir(), "/var/folders/", "/Users/", "/tmp/"):
        assert local not in page
    # Raw script bodies from the same generator run against 0f5efb6 (alpha.12).
    blocks = re.findall(r'<script type="application/json" id="([^"]+)">([^<]*)</script>', page)
    assert len(blocks) == 7
    assert {key: sha256(body.encode()).hexdigest() for key, body in blocks if key != "recording-conditions"} == {
        "report-root": "d0ccd86dc050866dcc5835d0b7a88878f148b3f8d15127e9461126b50b8a31b2",
        "report-location": "1102b8dbd9582cbf367ab0d76119cc83f7a6e609bd9dd0153b3381260eb45a5e",
        "inherited-trace": "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945",
        "curation-seed": "8ea796f63789fbf04ef51de94f0c35179c9ccd8d17f1f45c98001ef93bb27d88",
        "photo-index": "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
        "trace-seed": "a71df3d00fd9931f4f701cfe3bd233b65020c906c06cb16e37f88ea69b1be1df",
    }


def test_recording_keys_and_snapshots(fixture_page):
    data = extract(fixture_page)
    assert (data["format"], data["report_revision"], data["generated_by"]) == ("lda-report-conditions/1", "1.1", VERSION)
    assert data["experiment"] == {"id": NAME, "metadata": {"experiment": {"id": NAME, "date": "2026-12-10"}}}
    assert data["pipettes"] == [dict(label="P01", number=1, folder=PIP, experiment_id=NAME,
                                    metadata=dict(number=1, program="Sim"))]
    for row in data["recordings"]:
        assert f'id="{row["id"]}" data-type="{row["trial"]}" data-origin="{row["origin"]}"' in fixture_page
        article = fixture_page.split(f'data-origin="{row["origin"]}"', 1)[1].split(">", 1)[0]
        assert f'data-pip="{row["pipette"]}"' in article
        assert row["origin"] == row["pipette_folder"] + "/" + row["filename"]
        assert "start" not in row and "start_sample" not in row
        cursor = 0
        for i, seg in enumerate(row["segments"]):
            assert seg["index"] == i and seg["start_sample"] == cursor < seg["end_sample"]
            cursor = seg["end_sample"]
            assert (seg["command_mv"] is not None) == (seg["kind"] == "hold")
            assert (seg["min_mv"] is not None) == (seg["max_mv"] is not None) == (seg["kind"] == "sweep")
        assert cursor == row["n_samples"]
    dt, linear, ep, step, nan, gap, old = data["recordings"]
    assert dt["key_status"] == "ok" and dt["file_sequence"] == 1 and dt["trial_label"] == "pulse"
    assert dt["metadata"]["custom"] == {"batch": "SIM"}
    assert dt["metadata"]["peptide"] == {"type": "SimA", "concentration": ""}
    assert "peptide.concentration" in dt["recorded"] == sorted(dt["recorded"])
    assert "trial_label" in dt["recorded"] and "peptide.concentration" not in step["recorded"]
    assert step["metadata"]["peptide"] == {"type": "SimB"} and step["pipette_folder"] == PIP
    assert ep["start_time"] < step["start_time"] and ep["session_start_sample"] > step["session_start_sample"] == 0
    assert step["session_end_sample"] == 200
    assert [s["command_mv"] for s in dt["segments"]] == [0, 40, -30, 0]
    assert [s["markers_agree"] for s in dt["segments"]] == [None, True, False, False]
    assert dt["command_channel"] == "Bias" and dt["command_range_mv"] == [-30, 40]
    assert dt["iv_fit"] is None and dt["segments"][1]["duration_s"] == .05
    assert intervals(nan) == [("hold", 0, 50), ("unknown", 50, 100), ("hold", 100, 150)]
    assert nan["file_sequence"] == gap["file_sequence"] == 5 and nan["key_status"] == gap["key_status"] == "duplicate"
    assert old["key_status"] == "missing" and old["file_sequence"] is None
    assert old["source"] == "legacy-tdms" and old["legacy_header"] == {"04_Electrolyte": "SIM salt"}
    assert old["metadata"] is None and old["recorded"] == [] and old["sample_rate"] is None
    assert intervals(old) == [("unknown", 0, 60)] and old["segments"][0]["basis"] == "none"
    assert old["segments"][0]["duration_s"] is None


def test_protocol_intervals_and_iv_results(fixture_page):
    _, linear, ep, step, _, gap, _ = extract(fixture_page)["recordings"]
    assert intervals(linear) == [("hold", 0, 40), ("sweep", 40, 680), ("hold", 680, 720)]
    assert intervals(ep) == [("sweep", 0, 200)] and ep["iv_fit"] is None
    assert ep["segments"][0]["min_mv"] == -60 and ep["segments"][0]["max_mv"] == 0
    assert linear["protocol_bounds"] == ep["protocol_bounds"] == gap["protocol_bounds"] == "markers"
    fit = linear["iv_fit"]
    assert (fit["status"], fit["method"], fit["points"]) == ("ok", "linear", 62)
    assert fit["resistance_ohm"] == pytest.approx(1e8) and fit["r2"] == pytest.approx(1)
    assert fit["v_min_mv"] < 0 < fit["v_max_mv"] and fit["delta_i_pa"] is None
    fit = step["iv_fit"]
    assert fit["method"] == "final_step" and fit["resistance_ohm"] == 1e8
    assert (fit["delta_v_mv"], fit["delta_i_pa"], fit["r2"]) == (20, 200, None)
    assert gap["has_gaps"] and intervals(gap) == [("hold", 0, 50), ("sweep", 50, 150), ("hold", 150, 200)]
    assert gap["iv_fit"]["status"] == "failed" and gap["iv_fit"]["reason"] == "gaps"


def test_events_preserve_order_fields_and_acquisition_notes(fixture_page):
    data = extract(fixture_page)
    events = data["events"]
    assert [e["type"] for e in events] == ["Membrane formed", "Membrane breakdown", "Cell changed",
                                           "Metadata changed", "Acquisition file note"]
    assert [e["custom_field"] for e in events] == list(range(5))
    assert events[2]["recording_origin"] is None and events[2]["cell"] == "Cell2"
    assert events[4]["recording_origin"] == data["recordings"][4]["origin"]
    assert events[4]["note_kind"] == "acquisition" and events[4]["pipette_label"] == "P01"
    assert events[4]["sample_index"] == 2050 and events[4]["id"] == "sim-4"


def test_first_value_tolerance_and_twenty_ms(tmp_path):
    volts = np.repeat([0., .010, .010001, 1., 2., 3.], [20, 20, 20, 19, 19, 20])
    row = exported(tmp_path, volts)
    assert intervals(row) == [("hold", 0, 40), ("hold", 40, 60), ("sweep", 60, 98), ("hold", 98, 118)]
    assert row["segments"][0]["command_mv"] == .005
    assert (row["segments"][2]["min_mv"], row["segments"][2]["max_mv"]) == (1, 2)


@pytest.mark.parametrize("version, expected", [("4.2.0-alpha.8", None), ("bad", None),
                                               ("4.2.0-alpha.9", True), ("4.2.0", True)])
def test_calibration_and_marker_versions(tmp_path, version, expected):
    row = exported(tmp_path, np.ones(100), version=version, start=100,
                   calibration_json=json.dumps([[None, {"ao0": [10, 0]}], [150, {"ao0": [20, -50]}]]),
                   markers=[dict(kind="output_change", channel="ao0", value=-30, file_sample=48)])
    assert [s["command_mv"] for s in row["segments"]] == [10, -30]
    assert row["segments"][1]["markers_agree"] is expected


def test_inconsistent_gap_coordinates_use_detected_region(tmp_path):
    row = exported(tmp_path, np.repeat([0., 10., 30., 0.], 50), trial="IV", start=1000,
                   gaps=[[1020, 20]], end_sample=1200, markers=protocol(1000, 80, 180))
    assert row["protocol_bounds"] == "detected" and intervals(row)[1] == ("sweep", 50, 150)
    assert row["segments"][-1]["markers_agree"] is None


def test_chunk_boundaries_and_median(tmp_path, monkeypatch):
    monkeypatch.setattr(segments, "BLOCK", 64)
    original = RecordingFile.read
    sizes = []

    def read(self, channel, start, end, *args, **kwargs):
        if channel.group == "Command":
            sizes.append(end-start)
        return original(self, channel, start, end, *args, **kwargs)

    monkeypatch.setattr(RecordingFile, "read", read)
    row = exported(tmp_path, np.repeat([10., 10.008, -50., np.inf, 20.], [64, 64, 62, 8, 80]))
    assert max(sizes) <= 64
    assert intervals(row) == [("hold", 0, 128), ("hold", 128, 190), ("unknown", 190, 198), ("hold", 198, 278)]
    assert row["segments"][0]["command_mv"] == 10.004


def test_unreadable_and_absent_command(tmp_path):
    folder = tmp_path / "Pipette-01"
    folder.mkdir()
    with TdmsWriter(folder/"0001-IV.tdms") as writer:
        writer.write_segment([RootObject(dict(schema="LDA-Studio/1", trial_type="IV", file_status="completed")),
                              ChannelObject("Raw", "Voltage", np.arange(40.))])
    (folder/"0002.tdms").write_bytes(b"broken")
    row, bad = extract(generate_report(tmp_path).read_text(encoding="utf-8"))["recordings"]
    assert intervals(row) == [("unknown", 0, 40)] and row["segments"][0]["basis"] == "none"
    assert row["iv_fit"]["reason"] == "missing command"
    assert bad["source"] == "unreadable" and bad["segments"] == [] and bad["n_samples"] is None


def test_fast_ramp_does_not_consume_baselines(tmp_path, monkeypatch):
    monkeypatch.setattr(segments, "BLOCK", 250)
    row = exported(tmp_path, np.r_[np.zeros(50), np.arange(1., 801.), np.full(50, 800.)], trial="EP")
    assert intervals(row) == [("hold", 0, 50), ("sweep", 50, 849), ("hold", 849, 900)]
    assert row["protocol_bounds"] == "detected" and row["segments"][1]["max_mv"] == 799


def test_output_changes_require_channel_value_and_compacted_row(tmp_path):
    markers = [dict(kind="output_change", channel=cid, value=value, file_sample=pos)
               for cid, value, pos in [("ao0", 10, 40), ("ao1", 20, 70), ("ao0", 31, 100), ("ao0", 40, 133)]]
    row = exported(tmp_path, np.repeat([0., 10., 20., 30., 40.], 30), start=500,
                   gaps=[[510, 10]], markers=markers)
    assert [s["markers_agree"] for s in row["segments"]] == [None, True, False, False, False]


@pytest.mark.parametrize("level, reason", [(0., "no command step in view"), (1200., "current saturated")])
def test_iv_failures_report_existing_estimator_reason(tmp_path, level, reason):
    row = exported(tmp_path, np.repeat([0., level], 50), trial="IV")
    assert row["iv_fit"]["reason"] == reason and row["iv_fit"]["resistance_ohm"] is None


def test_markerless_iv_with_one_noisy_hold_has_no_detectable_protocol(tmp_path):
    # Both extremes are within tolerance of the first sample, but not each other.
    row = exported(tmp_path, np.r_[0., np.tile([.009, -.009], 80)], trial="IV")
    assert row["protocol_bounds"] is None
    assert intervals(row) == [("hold", 0, 161)]


def test_fixture_version_does_not_follow_application_version(tmp_path, monkeypatch):
    monkeypatch.setattr("lda.reports.conditions.__version__", "9.9.9")
    build(tmp_path)
    for name in ("report.html", "recording-conditions.json"):
        assert (tmp_path/name).read_bytes() == (DEST/name).read_bytes()
    root = tmp_path / "normal"
    root.mkdir()
    (root / "experiment.json").write_text("{}")
    assert extract(generate_report(root).read_text(encoding="utf-8"))["generated_by"] == "9.9.9"


def test_segmented_tail_gap_leaves_earlier_markers_usable(tmp_path):
    marks = protocol(1000, 50, 100)
    marks.append(dict(kind="output_change", channel="ao0", value=12., sample=1150, file_sample=150))
    row = exported(tmp_path, np.repeat([0., 50., 0., 12.], 50), trial="EP", start=1000, markers=marks,
                   gaps=[[1200, 30]], end_sample=1200, recording_mode="segmented")
    assert row["has_gaps"] and row["protocol_bounds"] == "markers"
    assert intervals(row)[1] == ("sweep", 50, 100)
    assert row["segments"][-1]["markers_agree"] is True


@pytest.mark.parametrize("aborted", [False, True])
def test_exclusive_end_at_gap_start_and_physical_final_value(tmp_path, aborted):
    marks = protocol(1000, 60, 110, aborted)
    marks[-1]["final_value"] = -30.
    row = exported(tmp_path, np.repeat([0., 1., -.3], 50), trial="EP", start=1000, markers=marks,
                   gaps=[[1010, 10], [1110, 30]], calibration_json=json.dumps([[None, {"ao0": [100., 0.]}]]))
    assert row["protocol_bounds"] == "markers"
    assert intervals(row) == [("hold", 0, 50), ("sweep", 50, 100), ("hold", 100, 150)]
    assert row["segments"][-1]["markers_agree"] is True


@pytest.mark.parametrize("offset, value, expected", [(2, 1.01, True), (3, 1, False), (0, 1.011, False),
                                                     (0, True, False)])
def test_final_value_tolerances_in_manual_recording(tmp_path, offset, value, expected):
    marks = [dict(kind="protocol_end", file_sample=50+offset, final_value=value, run_id="sim")]
    row = exported(tmp_path, np.repeat([2., 1.], 50), markers=marks)
    assert row["segments"][1]["markers_agree"] is expected


def test_boolean_is_not_an_output_voltage(tmp_path):
    marks = [dict(kind="output_change", channel="ao0", file_sample=50, value=True)]
    row = exported(tmp_path, np.repeat([2., 1.], 50), markers=marks)
    assert row["segments"][1]["markers_agree"] is False


@pytest.mark.parametrize("gap, marker", [
    ([[1010, 10]], dict(file_sample=60, sample=1050)),
    ([[1050, 10]], dict(file_sample=50, sample=1050)),
    ([[1010, 10], [1015, 10]], dict(file_sample=70, sample=1070)),
])
def test_unmappable_changes_are_unknown(tmp_path, gap, marker):
    marks = [dict(kind="output_change", channel="ao0", value=1, **marker)]
    row = exported(tmp_path, np.repeat([2., 1.], 50), start=1000, gaps=gap, markers=marks)
    assert row["segments"][1]["markers_agree"] is None


@pytest.mark.parametrize("target", ["conditions.segment_command", "experiment.recording_snapshot",
                                     "observations.iv_result"])
def test_new_evidence_failure_does_not_change_page_or_lose_root(tmp_path, monkeypatch, target):
    folder = tmp_path / "Pipette-01"
    folder.mkdir()
    write_tdms(folder/"0007-IV.tdms", np.repeat([0., 20.], 100), trial="IV", start=500)
    write_tdms(folder/"0007-DT.tdms", np.zeros(50), start=100)
    before = generate_report(tmp_path).read_text(encoding="utf-8")

    def fail(*args, **kwargs):
        raise RuntimeError("simulated evidence failure")

    monkeypatch.setattr("lda.reports." + target, fail)
    after = generate_report(tmp_path).read_text(encoding="utf-8")
    block = r'<script type="application/json" id="recording-conditions">[^<]*</script>'
    assert re.sub(block, "", before) == re.sub(block, "", after)
    rows = {r["trial"]: r for r in extract(after)["recordings"]}
    iv = rows["IV"]
    assert iv["source"] == "unreadable" and iv["n_samples"] is None and iv["segments"] == []
    assert iv["created"] == iv["start_time"] == "2026-12-10T12:00:00+00:00"
    assert (iv["session_start_sample"], iv["session_end_sample"]) == (500, 700)
    assert iv["file_sequence"] == 7 and iv["key_status"] == "duplicate"
    assert iv["iv_fit"]["status"] == "failed" and iv["iv_fit"]["reason"] == "unreadable"
    assert rows["DT"]["iv_fit"] is None
    if target == "observations.iv_result":
        assert rows["DT"]["source"] == "tdms"


def test_failed_waveform_keeps_already_opened_root(tmp_path, monkeypatch):
    def fail(*args):
        raise ValueError("synthetic waveform read failure")

    monkeypatch.setattr("lda.reports.experiment.waveform", fail)
    row = exported(tmp_path, np.ones(100), start=20, trial="IV")
    assert row["source"] == "unreadable" and row["session_start_sample"] == 20
    assert row["trial"] == "IV" and row["iv_fit"]["reason"] == "unreadable"


@pytest.mark.parametrize("with_command", [False, True])
def test_zero_stored_rows_have_no_segments(tmp_path, with_command):
    folder = tmp_path / "Pipette-01"
    folder.mkdir()
    objects = [RootObject(dict(schema="LDA-Studio/1", file_status="completed")),
               ChannelObject("Raw", "Current", np.array([], dtype=float))]
    if with_command:
        objects.append(ChannelObject("Command", "Bias", np.array([], dtype=float), dict(physical_unit="mV")))
    with TdmsWriter(folder/"0001.tdms") as writer:
        writer.write_segment(objects)
    row = extract(generate_report(tmp_path).read_text(encoding="utf-8"))["recordings"][0]
    assert row["source"] == "tdms" and row["n_samples"] == 0 and row["segments"] == []


@pytest.mark.parametrize("rate", [np.inf, -np.inf, np.nan])
def test_unknown_rate_uses_two_sample_minimum(tmp_path, rate):
    row = exported(tmp_path, np.repeat([0., 10., 20., 30.], [2, 1, 1, 2]), rate=rate,
                   metadata={"custom": {"a": np.inf, "b": np.nan}})
    assert row["sample_rate"] is None and row["metadata"]["custom"] == {"a": None, "b": None}
    assert intervals(row) == [("hold", 0, 2), ("sweep", 2, 4), ("hold", 4, 6)]
    assert all(s["duration_s"] is None for s in row["segments"])


def test_mappable_match_survives_another_rejected_change(tmp_path):
    marks = [dict(kind="output_change", channel="ao0", file_sample=pos, value=value)
             for pos, value in [(10, 1), (60, 2)]]
    row = exported(tmp_path, np.repeat([0., 2., 3.], 50), start=1000, gaps=[[1010, 10]], markers=marks)
    assert [seg["markers_agree"] for seg in row["segments"]] == [None, True, None]


def test_protocol_on_another_output_cannot_confirm_command(tmp_path):
    marks = [dict(kind="protocol_end", file_sample=50, final_value=1., run_id="other")]
    row = exported(tmp_path, np.repeat([0., 1.], 50), markers=marks,
                   protocols_json=json.dumps([dict(run_id="other", output_channel="ao1")]))
    assert row["segments"][1]["markers_agree"] is False


@pytest.mark.parametrize("gaps", [[], [[1010, 10]]])
def test_out_of_file_output_changes_do_not_disable_marker_checks(tmp_path, gaps):
    volts = np.repeat([0., 10., 20.], 50)
    offset = 10 if gaps else 0
    marks = [dict(kind="output_change", channel="ao0", file_sample=pos, value=value)
             for pos, value in [(-5, 20.), (50 + offset, 10.), (len(volts) + 50, 20.)]]
    row = exported(tmp_path, volts, start=1000, gaps=gaps, markers=marks)
    assert [seg["markers_agree"] for seg in row["segments"]] == [None, True, False]


@pytest.mark.parametrize("end", [1200, 1205])
def test_protocol_end_in_last_dropped_block_does_not_invalidate_earlier_changes(tmp_path, end):
    marks = [dict(kind="output_change", channel="ao0", value=12., sample=1100, file_sample=100),
             dict(kind="protocol_end", run_id="lost", sample=1202, file_sample=202, final_value=0.)]
    row = exported(tmp_path, np.repeat([0., 12., 5.], [100, 50, 50]), start=1000, markers=marks,
                   gaps=[[1200, 5]], end_sample=end, recording_mode="segmented")
    assert row["has_gaps"]
    assert [seg["markers_agree"] for seg in row["segments"]] == [None, True, False]
