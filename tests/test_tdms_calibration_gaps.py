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
