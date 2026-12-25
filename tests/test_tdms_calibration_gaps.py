"""Compare synthetic TDMS reads with a sample-by-sample session clock."""
import json

import numpy as np
from nptdms import ChannelObject, RootObject, TdmsWriter
import pytest

from lda.storage.tdms_reader import RecordingFile, SCHEMA


START = 100
END = 120


def reference(gaps, changes):
    values = []
    for sample in range(START, END):
        if any(first <= sample < first + count for first, count in gaps):
            continue
        scale, offset = 2, -3  # channel header, before the first calibration
        for at, params in changes:
            if at is None or at <= sample:
                scale, offset = params["ch"]
        volts = len(values) + 1
        values.append(volts * scale + offset)
    return np.array(values)


def check_reads(path, group, gap_json, valid_gaps, switches):
    changes = [[at, {"ch": [i + 3, 10 * i]}] for i, at in enumerate(switches)]
    expected = reference(valid_gaps, changes)
    volts = np.arange(1., len(expected) + 1)
    props = dict(schema=SCHEMA, start_sample=START, end_sample=END,
                 calibration_json=json.dumps(changes))
    if gap_json is not None:
        props["gaps_json"] = gap_json
    with TdmsWriter(path) as writer:
        writer.write_segment([RootObject(props), ChannelObject(
            group, "signal", volts, dict(channel_id="ch", scale=2., offset=-3.))])

    with RecordingFile(path) as rec:
        ref = rec.channel(f"{group}/signal")
        full = rec.read(ref, physical=True)
        np.testing.assert_array_equal(full, expected)
        np.testing.assert_array_equal(rec.read(ref, physical=False), volts)
        for start, end in [(1, 12), (4, 9), (8, 18)]:
            np.testing.assert_array_equal(rec.read(ref, start, end, physical=True), full[start:end])


@pytest.mark.parametrize("gaps,switches", [
    pytest.param([[104, 3]], [None, 109], id="after-gap-regression"),
    pytest.param([[104, 3]], [None, 102], id="before-gap"),
    pytest.param([[104, 3]], [None, 104], id="gap-start"),
    pytest.param([[104, 3]], [None, 105], id="inside-gap"),
    pytest.param([[104, 3]], [None, 107], id="gap-end"),
    pytest.param([[104, 3], [110, 2]], [None, 105, 106, 108, 114, 119, 120], id="multiple"),
    pytest.param([[90, 2], [98, 5]], [None, 99, 100, 101, 106], id="overlap-start"),
    pytest.param([[END, 5]], [None, 114, END, END + 2], id="timed-series-tail"),
    pytest.param([], [None, 99, 100, 107, 121], id="no-gaps"),
    pytest.param([[104, 3]], [109], id="header-until-first-change"),
])
def test_calibration_rows(tmp_path, gaps, switches):
    check_reads(tmp_path / "raw.tdms", "Raw", json.dumps(gaps), gaps, switches)


def test_command_calibration(tmp_path):
    gaps = [[104, 3]]
    check_reads(tmp_path / "command.tdms", "Command", json.dumps(gaps), gaps, [None, 109])


@pytest.mark.parametrize("gap_json", [
    None, "", "null", "{", "{}", "[104,3]", "[[104,3],[108]]", '[[104,"3"]]',
    "[[104,true]]", "[[104,0]]", "[[104,-1]]", "[[104,3],[106,1]]", "[[106,1],[102,1]]",
])
def test_invalid_or_missing_gaps_use_contiguous_clock(tmp_path, gap_json):
    check_reads(tmp_path / "fallback.tdms", "Raw", gap_json, [], [None, 109])


def test_csv_inverts_compaction_for_partial_chunks(tmp_path):
    from tools.dev.report_conditions import write_tdms

    path = tmp_path / "gaps.tdms"
    gaps = [[98, 4], [104, 3], [107, 1], [110, 2], [120, 5]]
    expected = [s for s in range(START, END) if not any(a <= s < a+n for a, n in gaps)]
    write_tdms(path, np.arange(len(expected)), start=START, gaps=gaps, end_sample=END)
    with RecordingFile(path) as rec:
        for first, chunk in [(0, 50), (1, 2), (3, 1), (4, 5)]:
            csv = tmp_path / "times.csv"
            rec.export_csv(csv, [rec.channels[0]], first, len(expected), chunk=chunk)
            data = np.loadtxt(csv, delimiter=",", skiprows=1)
            np.testing.assert_allclose(data[:, 0], np.array(expected[first:]) / rec.rate)
            np.testing.assert_array_equal(data[:, 1], np.arange(first, len(expected)))


def until_read(viewer):
    """The viewer reads files on its worker thread."""
    from PySide6.QtTest import QTest
    for _ in range(500):
        if not viewer.busy:
            return
        QTest.qWait(10)
    raise AssertionError("the viewer is still reading")


def test_viewer_marker_jump_and_protocol_lines(tmp_path):
    import pyqtgraph as pg
    from PySide6.QtWidgets import QApplication
    from lda.ui.dialogs.data_viewer import DataViewer
    from lda.ui.theme import Theme
    from tools.dev.report_conditions import write_tdms

    app = QApplication.instance() or QApplication([])
    viewer = DataViewer(Theme("light"))
    path = tmp_path / "viewer.tdms"
    marks = [dict(kind="protocol_start", file_sample=i) for i in (2, 6, 9)]
    write_tdms(path, np.arange(20), start=START, gaps=[[104, 3]], markers=marks)
    try:
        viewer.open(path)
        until_read(viewer)
        assert [viewer.markers.item(i).data(256) for i in range(3)] == [2, None, 6]
        assert "gap" in viewer.markers.item(1).text()
        assert "0.0060 s" in viewer.markers.item(2).text()
        plot = viewer.plots[0][0]
        assert [item.value() for item in plot.items if isinstance(item, pg.InfiniteLine)] == [.002, .006]
        plot.setXRange(.001, .003, padding=0)
        viewer._goto_marker(viewer.markers.item(1))
        assert np.mean(plot.viewRange()[0]) == pytest.approx(.002)
        viewer._goto_marker(viewer.markers.item(2))
        assert np.mean(plot.viewRange()[0]) == pytest.approx(.006)
    finally:
        viewer.close()


def test_report_protocol_voltage_and_wall_time(tmp_path, caplog):
    from lda.reports.observations import collect_recording, iv_estimate
    from tools.dev.report_conditions import protocol, write_tdms

    path = tmp_path / "observations.tdms"
    marks = protocol(START, 40, 104)
    marks += [dict(kind="event", sample=s, label="Membrane breakdown") for s in (115, 209)]
    write_tdms(path, np.arange(100), trial="IV", start=START, gaps=[[110, 20]], markers=marks,
               integrity="ok", file_status="completed")
    with RecordingFile(path) as rec:
        item = dict(trial="IV", stamp=rec.props["start_time_estimate"], duration=.1)
        command, current = rec.channels
        collect_recording(rec, item, {"current": current, "voltage": command})
        fit = item["iv_fit"]()
        assert (fit["v_min_mv"], fit["v_max_mv"]) == (21., 82.)
        assert item["observations"]["marked_bv"] == "89 mV"
        assert [e["stamp"] for e in item["telemetry"]] == ["2026-12-10T12:00:00.109000+00:00"]
        assert "Skipping marker at sample 115" in caplog.text
        rec.props["markers_json"] = json.dumps(protocol(START, 15, 104))
        assert iv_estimate(rec, command, current)[1]()["reason"] == "unmapped protocol boundary"


def test_legacy_contiguous_marker_prefers_file_sample_in_viewer_and_iv(tmp_path):
    from PySide6.QtWidgets import QApplication
    from lda.reports.observations import iv_estimate
    from lda.ui.dialogs.data_viewer import DataViewer
    from lda.ui.theme import Theme
    from tools.dev.report_conditions import protocol, write_tdms

    path = tmp_path / "legacy.tdms"
    marks = protocol(START, 20, 84)
    marks[0]["sample"] += 1
    del marks[1]["file_sample"]
    write_tdms(path, np.arange(100), trial="IV", start=START, markers=marks, version="4.2.0-alpha.8")
    app = QApplication.instance() or QApplication([])
    viewer = DataViewer(Theme("light"))
    try:
        viewer.open(path)
        until_read(viewer)
        assert [viewer.markers.item(i).data(256) for i in range(2)] == [20, 84]
        plot = viewer.plots[0][0]
        plot.setXRange(.001, .003, padding=0)
        viewer._goto_marker(viewer.markers.item(0))
        assert np.mean(plot.viewRange()[0]) == pytest.approx(.020)
        with RecordingFile(path) as rec:
            fit = iv_estimate(rec, *rec.channels)[1]()
        assert (fit["v_min_mv"], fit["v_max_mv"]) == (21., 82.)
    finally:
        viewer.close()
