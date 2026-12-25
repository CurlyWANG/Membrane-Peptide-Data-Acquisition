"""A protocol with unusable numbers is refused at Run, before anything reaches the output."""
import json
import logging
import math
import time

import pytest

from lda.core.workstation import Workstation, WorkstationError
from lda.hardware.config import default_profile
from lda.protocols.models import Protocol, Segment

NAN, INF = float("nan"), float("inf")


def until(cond, ws, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ws.poll()
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met in time")


def from_file(*segments, **fields):
    """As read back from a protocol file; JSON accepts NaN and Infinity."""
    p = Protocol(name="Damaged", output_channel="ao_cmd", record=False, segments=list(segments), **fields)
    return Protocol.from_dict(json.loads(json.dumps(p.to_dict())))


@pytest.fixture
def ws(tmp_path):
    profile = default_profile()
    profile.sample_rate, profile.ao_lead_ms = 20_000, 100
    w = Workstation(profile, data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    w.start_monitoring()
    w.arm_output(True)
    until(lambda: not w.output.safety_pending, w)
    yield w
    w.shutdown()


GOOD = Segment("hold", {"level": 0, "duration": .1})
CASES = [
    ([Segment("hold", {"level": NAN, "duration": .1})], {}, "Segment 1: Level must be a finite number."),
    ([GOOD, Segment("ramp", {"start": 0, "end": NAN, "duration": .1})], {}, "Segment 2: End must be a finite number."),
    ([Segment("sine", {"phase": INF, "duration": .1})], {}, "Segment 1: Phase must be a finite number."),
    ([Segment("hold", {"duration": NAN})], {}, "Segment 1: Duration must be a finite number."),
    ([Segment("hold", {"level": "abc"})], {}, "Segment 1: Level must be a number."),
    ([Segment("hold", {"level": None})], {}, "Segment 1: Level must be a number."),
    ([GOOD], {"end_behavior": "defined", "end_value": NAN}, "End value must be a finite number."),
    ([GOOD], {"end_behavior": "defined", "end_value": INF}, "End value must be a finite number."),
    ([GOOD, Segment("repeat", {"count": NAN})], {}, "Segment 2: Total repetitions must be a finite number."),
    ([GOOD, Segment("repeat", {"count": INF})], {}, "Segment 2: Total repetitions must be a finite number."),
    ([GOOD, Segment("repeat", {"count": -INF})], {}, "Segment 2: Total repetitions must be a finite number."),
    ([GOOD, Segment("repeat", {"span": NAN})], {}, "Segment 2: Repeat last N segments must be a finite number."),
]


@pytest.mark.parametrize("segments, fields, message", CASES, ids=[c[2][:-1] + f" #{i}" for i, c in enumerate(CASES)])
def test_unusable_number_is_refused_before_the_output(ws, caplog, segments, fields, message):
    ws.set_output("ao_cmd", 40.0)
    until(lambda: ws.output_value("ao_cmd") == 40.0, ws)
    with caplog.at_level(logging.WARNING), pytest.raises(WorkstationError) as refused:
        ws.run_protocol(from_file(*segments, **fields))
    assert str(refused.value) == message
    at = ws.sample_index
    until(lambda: ws.sample_index > at + 10_000, ws)          # longer than the output lead time
    assert ws.monitoring and not ws.last_error and not ws.output.busy
    assert ws.recording.active is None and ws.output_value("ao_cmd") == 40.0
    assert "Output stream failed" not in caplog.text


def test_all_problems_are_reported_together(ws):
    ws.arm_output(False)
    until(lambda: not ws.output.safety_pending, ws)
    with pytest.raises(WorkstationError) as refused:
        ws.run_protocol(from_file(Segment("hold", {"level": NAN}), Segment("repeat", {"count": NAN})))
    assert str(refused.value).splitlines() == [
        "Output is not armed.", "Segment 1: Level must be a finite number.",
        "Segment 2: Total repetitions must be a finite number."]


def test_ordinary_repeat_errors_keep_their_wording(ws):
    with pytest.raises(WorkstationError, match="Repeat needs N ≥ 1 segments and ≥ 1 repetitions."):
        ws.run_protocol(from_file(GOOD, Segment("repeat", {"count": 0})))


def test_damaged_protocol_still_loads_from_the_library(ws):
    ws.library.save(from_file(Segment("hold", {"level": NAN})))
    assert math.isnan(ws.library.load("Damaged").segments[0].params["level"])
