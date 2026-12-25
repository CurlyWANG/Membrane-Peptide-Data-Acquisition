"""The time column of an exported CSV must stay usable late in a long monitoring session."""
import json

import numpy as np
from nptdms import ChannelObject, RootObject, TdmsWriter

from lda.storage.tdms_reader import RecordingFile, SCHEMA


def exported(tmp_path, rate, start, count, gaps=()):
    """Export a synthetic recording that began `start` samples into monitoring."""
    path = tmp_path / "recording.tdms"
    lost = sum(n for _, n in gaps)
    props = dict(schema=SCHEMA, sample_rate=float(rate), start_sample=start,
                 end_sample=start + count + lost, gaps_json=json.dumps([list(g) for g in gaps]))
    values = np.sin(np.arange(count) / 7) * 123.456789012
    with TdmsWriter(path) as writer:
        writer.write_segment([RootObject(props), ChannelObject(
            "Raw", "signal", values, dict(channel_id="ch", scale=1., offset=0., physical_unit="pA"))])
    csv = tmp_path / "out.csv"
    with RecordingFile(path) as rec:
        assert rec.rate == rate
        assert rec.export_csv(csv, [rec.channels[0]], 0, count, chunk=700) == count
        times = rec.session_samples(0, count) / rec.rate
    return csv, times, values


def test_time_still_advances_evenly_after_72_hours(tmp_path):
    rate = 30_000
    csv, _, values = exported(tmp_path, rate, 72 * 3600 * rate, 3000)
    time, data = np.loadtxt(csv, delimiter=",", skiprows=1).T
    steps = np.diff(time)
    assert (steps > 0).all()
    assert np.abs(steps * rate - 1).max() < 1e-4
    np.testing.assert_allclose(data, values, rtol=1e-8)


def test_time_jumps_by_the_lost_samples_after_72_hours(tmp_path):
    rate = 30_000
    start = 72 * 3600 * rate
    csv, _, _ = exported(tmp_path, rate, start, 2000, gaps=[(start + 1000, 600)])
    steps = np.diff(np.loadtxt(csv, delimiter=",", skiprows=1)[:, 0]) * rate
    assert abs(steps[999] - 601) < 1e-3
    assert np.abs(np.delete(steps, 999) - 1).max() < 1e-4


def test_short_recording_from_zero_is_byte_identical_to_the_old_format(tmp_path):
    csv, times, values = exported(tmp_path, 50_000, 0, 3000)
    old = tmp_path / "old.csv"
    with open(old, "w", encoding="utf-8", newline="") as fh:
        fh.write("time_s,signal (pA)\n")
        np.savetxt(fh, np.column_stack([times, values]), delimiter=",", fmt="%.9g")
    assert csv.read_bytes() == old.read_bytes()
