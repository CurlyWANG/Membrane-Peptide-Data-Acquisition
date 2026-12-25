"""Envelopes, the automatic vertical range and I–V points of a whole recording."""
import json

import numpy as np
import pytest

from lda.storage.tdms_reader import RecordingFile
from lda.storage.trace_overview import ReadCancelled, iv_points, read_overview
from tools.dev.data_page_samples import write_recording

RATE = 10_000           # 5 ms = 50 samples


def overview(path, bins=50, **kw):
    with RecordingFile(path) as rec:
        by_role = {c.props["role"]: c for c in rec.channels}
        return read_overview(rec, by_role["Current"], by_role.get("Command"), bins, **kw)


def step_file(tmp_path, spikes=(), n=20_000, jump=10_000, **kw):
    """Quiet 0…1 pA current with one command step, plus (row, pA) spikes."""
    current = np.linspace(0, 1, n)
    for row, value in spikes:
        current[row] = value
    return write_recording(tmp_path / "a.tdms", np.where(np.arange(n) < jump, 0., 50.), current, rate=RATE, **kw)


@pytest.mark.parametrize("chunk", [700, 9_999, 2_000_000])
def test_envelope_preserves_single_sample_peak(tmp_path, chunk):
    view = overview(step_file(tmp_path, [(4321, 900.), (15_000, -800.)]), chunk=chunk)
    rows, values = view.current
    assert values.max() == pytest.approx(900) and values.min() == pytest.approx(-800)
    assert 0 <= 4321 - rows[values.argmax()] < 20_000 / 50


@pytest.mark.parametrize("bins", [7, 50, 333, 9_999, 10_000, 50_000])
@pytest.mark.parametrize("chunk", [1000, 2_000_000])
def test_envelope_matches_recordingfile_envelope(tmp_path, bins, chunk):
    path = step_file(tmp_path, [(17, 5.)], n=20_011)
    view = overview(path, bins, chunk=chunk)
    with RecordingFile(path) as rec:
        for name, got in (("Raw/Current", view.current), ("Command/Voltage Command", view.command)):
            ref = rec.channel(name)
            for a, b in zip(got, rec.envelope(ref, 0, ref.length, bins)):
                np.testing.assert_array_equal(a, b)


@pytest.mark.parametrize("chunk", [1000, 9_990, 10_000, 10_001, 2_000_000])
def test_jump_detection_across_chunk_boundary(tmp_path, chunk):
    view = overview(step_file(tmp_path, [(10_000, 700.), (10_049, -600.)]), chunk=chunk)
    assert view.steps == [10_000]
    assert (view.excluded_high.row, view.excluded_low.row) == (10_000, 10_049)
    assert view.high == pytest.approx(1)


def test_ramp_is_not_a_jump(tmp_path):
    n = 20_000
    current = np.zeros(n)
    current[7000] = 500
    view = overview(write_recording(tmp_path / "r.tdms", np.linspace(-100, 100, n), current, rate=RATE))
    assert view.steps == [] and view.high == pytest.approx(500) and view.off_scale() == []


@pytest.mark.parametrize("row", [3, 9_999, 10_050, 10_051, 19_999])
def test_spike_outside_window_is_in_range(tmp_path, row):
    view = overview(step_file(tmp_path, [(row, 432.)]), chunk=1000)
    assert view.high == pytest.approx(432)
    assert view.view_range()[1] > 432 and view.off_scale() == []


def test_transient_inside_5ms_excluded_and_reported(tmp_path):
    view = overview(step_file(tmp_path, [(10_000, -2055.), (10_010, 1980.)]))
    assert (view.low, view.high) == (0, 1)
    assert [(round(e.value), e.row) for e in view.off_scale()] == [(1980, 10_010), (-2055, 10_000)]
    assert view.current[1].min() == pytest.approx(-2055), "the data itself is not clipped"


def test_window_boundary_sample(tmp_path):
    view = overview(step_file(tmp_path, [(10_049, 100.), (10_050, 60.)]))
    assert view.high == pytest.approx(60) and view.excluded_high.row == 10_049


def test_step_at_the_first_sample_needs_a_marker(tmp_path):
    n = 5000
    current = np.zeros(n)
    current[0] = -2055
    volts = np.full(n, -100.)
    marker = dict(kind="protocol_start", run_id="r", sample=0, file_sample=0)
    plain = overview(write_recording(tmp_path / "p.tdms", volts, current, rate=RATE))
    assert plain.low == pytest.approx(-2055), "without evidence of a step nothing is ignored"
    marked = overview(write_recording(tmp_path / "m.tdms", volts, current, rate=RATE, markers=[marker]))
    assert marked.low == 0 and [(round(e.value), e.row) for e in marked.off_scale()] == [(-2055, 0)]


def test_all_masked_falls_back_to_full_range(tmp_path):
    n = 2000
    volts = np.where(np.arange(n) // 20 % 2, 50., 0.)
    current = np.arange(n, dtype=float)
    view = overview(write_recording(tmp_path / "s2.tdms", volts[20:], current[20:], rate=RATE,
                                    markers=[dict(kind="output_change", file_sample=0, sample=0)]))
    assert (view.low, view.high) == (pytest.approx(20), pytest.approx(1999)) and view.off_scale() == []


def test_no_command_uses_full_range(tmp_path):
    current = np.zeros(3000)
    current[5] = 77
    view = overview(write_recording(tmp_path / "n.tdms", None, current, rate=RATE, voltage=False))
    assert view.command is None and view.high == pytest.approx(77) and view.off_scale() == []


def test_nonfinite_and_flat_currents(tmp_path):
    n = 3000
    view = overview(write_recording(tmp_path / "x.tdms", np.zeros(n), np.full(n, np.nan), rate=RATE))
    assert view.view_range() is None
    view = overview(write_recording(tmp_path / "y.tdms", np.zeros(n), np.full(n, 5.), rate=RATE))
    low, high = view.view_range()
    assert low < 5 < high
    current = np.ones(n)
    current[10], current[20] = np.nan, 9
    view = overview(write_recording(tmp_path / "z.tdms", np.zeros(n), current, rate=RATE))
    assert (view.low, view.high) == (1, 9)


def test_cancel_between_chunks(tmp_path):
    path, seen = step_file(tmp_path), []
    with pytest.raises(ReadCancelled):
        overview(path, chunk=4000, should_stop=lambda: len(seen) == 2, progress=seen.append)
    assert seen == [.2, .4]


def test_iv_points_step_and_ramp(tmp_path):
    levels = np.array([-40., -20, 0, 20, 40])
    volts = np.repeat(levels, 1000)
    current = volts / 2
    current[np.arange(0, 5000, 1000)] = 9999        # transients must not reach the means
    path = write_recording(tmp_path / "iv.tdms", volts, current, rate=RATE,
                           markers=[dict(kind="protocol_start", file_sample=0, sample=0)])
    with RecordingFile(path) as rec:
        i, v = rec.channel("Raw/Current"), rec.channel("Command/Voltage Command")
        x, y = iv_points(rec, i, v, read_overview(rec, i, v, 50).steps, chunk=300)
    np.testing.assert_allclose(x, levels, atol=1e-9)
    np.testing.assert_allclose(y, levels / 2, atol=1e-9)
    ramp = np.linspace(-50, 50, 40_000)
    with RecordingFile(write_recording(tmp_path / "ramp.tdms", ramp, ramp / 4, rate=RATE)) as rec:
        i, v = rec.channel("Raw/Current"), rec.channel("Command/Voltage Command")
        x, y = iv_points(rec, i, v, [], limit=100, chunk=1700)
    assert 90 <= len(x) <= 100
    np.testing.assert_allclose(y, x / 4, atol=1e-9)


def test_gapped_file_uses_stored_rows(tmp_path):
    """Rows are stored rows, as in RecordingFile.envelope; a lost block does not shift them."""
    path = step_file(tmp_path, [(10_010, 300.)], start_sample=500, end_sample=500 + 20_400,
                     gaps_json=json.dumps([[4500, 400]]))
    view = overview(path, 50_000)
    assert view.steps == [10_000] and view.excluded_high.row == 10_010
    assert len(view.current[0]) == 20_000 and view.current[0][-1] == 19_999


def test_truncated_external_file_is_drawn_over_its_full_range(tmp_path):
    from nptdms import ChannelObject, TdmsWriter
    path = tmp_path / "old.tdms"
    with TdmsWriter(path) as writer:
        for _ in range(3):
            writer.write_segment([ChannelObject("Data", "I", np.arange(4000.), dict(wf_increment=.001))])
    path.write_bytes(path.read_bytes()[:-9000])
    with RecordingFile(path) as rec:
        assert rec.incomplete_segment
        view = read_overview(rec, rec.channels[0], None, 100)
    assert (view.low, view.high) == (0, 3999)
