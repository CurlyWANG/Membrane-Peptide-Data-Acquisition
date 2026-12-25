"""A protocol with unusable numbers is refused at Run, before anything reaches the output."""
import json
import logging
import math
import time
from pathlib import Path

import pytest

from lda.core.workstation import Workstation, WorkstationError
from lda.hardware.config import default_profile
from lda.protocols.models import SEGMENT_SPECS, Protocol, Segment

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
def idle_ws(tmp_path):
    profile = default_profile()
    profile.sample_rate, profile.ao_lead_ms = 20_000, 500       # long enough for a busy computer to keep up
    w = Workstation(profile, data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    yield w
    w.shutdown()


def arm(w):
    w.start_monitoring()
    w.arm_output(True)
    until(lambda: not w.output.safety_pending, w)


@pytest.fixture
def ws(idle_ws):
    arm(idle_ws)
    return idle_ws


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
    # Text and true/false are not numbers, even where Python could convert them.
    ([GOOD], {"end_behavior": "defined", "end_value": "10"}, "End value must be a number."),
    ([GOOD], {"end_behavior": "defined", "end_value": True}, "End value must be a number."),
    ([Segment("hold", {"level": "10", "duration": .1})], {}, "Segment 1: Level must be a number."),
    ([Segment("hold", {"level": True, "duration": .1})], {}, "Segment 1: Level must be a number."),
    ([GOOD, Segment("repeat", {"count": "2"})], {}, "Segment 2: Total repetitions must be a number."),
    ([GOOD, Segment("repeat", {"span": False})], {}, "Segment 2: Repeat last N segments must be a number."),
    # Finite, but too large to turn into a sample count or a float.
    ([Segment("hold", {"level": 0, "duration": 1e308})], {}, "Protocols longer than 24 h are not supported."),
    ([Segment("hold", {"level": 0, "duration": 1e308})] * 2, {}, "Protocols longer than 24 h are not supported."),
    ([Segment("hold", {"level": 0, "duration": -1e308})], {}, "Segment 1: duration must be ≥ 0.\nThe protocol is shorter than one sample."),
    ([Segment("hold", {"level": 0, "duration": 10 ** 400})], {}, "Segment 1: Duration must be a finite number."),
]


@pytest.mark.parametrize("segments, fields, message", CASES, ids=[c[2][:-1] + f" #{i}" for i, c in enumerate(CASES)])
def test_unusable_number_is_refused_before_the_output(ws, caplog, segments, fields, message):
    ws.set_output("ao_cmd", 40.0)
    until(lambda: ws.output_value("ao_cmd") == 40.0, ws)
    with caplog.at_level(logging.WARNING), pytest.raises(WorkstationError) as refused:
        ws.run_protocol(from_file(*segments, **fields))
    assert str(refused.value) == message
    at = ws.sample_index
    until(lambda: ws.sample_index > at + 20_000, ws)          # 1 s, longer than the output lead time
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


def test_24_hour_limit_is_unchanged(ws):
    def errors(*seconds):
        return ws.protocols.validate(from_file(*(Segment("hold", {"level": 0, "duration": d}) for d in seconds)), True)
    assert errors(86400) == errors(43200, 43200) == errors(*[8640.0] * 10) == []
    too_long = ["Protocols longer than 24 h are not supported."]
    assert errors(86401) == errors(43200, 43201) == too_long


def test_protocol_edited_and_saved_in_the_builder_is_accepted(idle_ws):
    from PySide6.QtWidgets import QAbstractSpinBox, QApplication

    from lda.ui.panels.tabs import BuilderTab
    from lda.ui.theme import Theme
    app = QApplication.instance() or QApplication([])
    tab = BuilderTab(idle_ws, Theme())
    tab.configure(idle_ws.profile)
    tab.load(Protocol(name="Every segment", output_channel="ao_cmd", record=False, end_behavior="defined",
                      segments=[Segment(kind) for kind in SEGMENT_SPECS]))
    for row in range(len(SEGMENT_SPECS)):
        tab.list.setCurrentRow(row)
        for box in tab.editor.findChildren(QAbstractSpinBox):
            box.stepBy(1)
    tab.end_value.setValue(12.5)
    tab.save()
    app.processEvents()
    saved = idle_ws.library.load("Every segment")
    values = [v for s in saved.segments for v in s.params.values()] + [saved.end_value]
    assert {type(v) for v in values} == {int, float} and saved.end_value == 12.5
    tab.deleteLater()
    arm(idle_ws)            # only now: building widgets can hold up the simulated output
    assert idle_ws.protocols.validate(saved, True) == []


def test_bundled_protocols_have_usable_numbers(ws):
    files = sorted((Path(__file__).parents[1] / "examples" / "protocols").rglob("*.json"))
    assert files
    for path in files:
        errors = ws.protocols.validate(Protocol.from_dict(json.loads(path.read_text(encoding="utf-8"))), True)
        assert not [e for e in errors if "number" in e], path.name
