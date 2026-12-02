import numpy as np
import pytest

from lda.protocols.models import Protocol, Segment, cycling, function_wave, iv_sweep, step_trial, sweep_values
from lda.protocols.waveform_generator import WaveformStream, expand, preview, render, total_samples

RATE = 50_000


def test_two_second_hold_is_exactly_100000_samples():
    p = step_trial("ao", 100, 2.0, 0)
    y = render(p, RATE)
    assert y.size == 100_000
    assert np.all(y == 100)


def test_ramp_includes_both_endpoints():
    p = iv_sweep("ao", -100, 100, 1.0, 0)
    y = render(p, RATE)
    assert y.size == 50_000
    assert y[0] == -100 and y[-1] == pytest.approx(100)
    assert np.all(np.diff(y) > 0)


def test_step_ramp_shape_starts_at_return_value():
    p = step_trial("ao", 500, 0.1, 20, shape="ramp")
    y = render(p, RATE)
    assert y[0] == 20 and y[-1] == pytest.approx(500)
    assert p.end_behavior == "defined" and p.end_value == 20


def test_round_trip_iv_doubles_length():
    p = iv_sweep("ao", 0, 200, 0.5, 0, round_trip=True)
    y = render(p, RATE)
    assert y.size == 50_000
    assert y[24_999] == pytest.approx(200) and y[-1] == pytest.approx(0)


def test_cycling_repeat_expansion():
    p = cycling("ao", [(0, 0.01), (150, 0.02), (-150, 0.02)], cycles=3)
    segs = expand(p.segments)
    assert len(segs) == 9
    assert total_samples(p, RATE) == 3 * (500 + 1000 + 1000)


def test_repeat_span_validation():
    p = Protocol(segments=[Segment("hold"), Segment("repeat", {"span": 3, "count": 2})])
    with pytest.raises(ValueError):
        expand(p.segments)


def test_sine_amplitude_is_peak():
    p = function_wave("ao", "sine", 100, 50, 10, 0, 50, 0.1)
    y = render(p, RATE)
    assert y.max() == pytest.approx(60, abs=1e-6)
    assert y.min() == pytest.approx(-40, abs=1e-6)
    assert y[0] == pytest.approx(10)


def test_square_duty_and_pulse_baseline():
    sq = render(function_wave("ao", "square", 100, 50, 0, 0, 25, 0.01), RATE)
    assert np.mean(sq > 0) == pytest.approx(0.25, abs=0.01)
    pu = render(function_wave("ao", "pulse", 100, 80, 5, 0, 10, 0.01), RATE)
    assert set(np.unique(pu)) == {5.0, 85.0}


def test_stream_chunks_equal_full_render():
    p = cycling("ao", [(0, 0.013), (77, 0.021)], cycles=4)
    full = render(p, RATE)
    ws = WaveformStream(p, RATE)
    parts = []
    while ws.remaining:
        parts.append(ws.read(1234))
    assert np.array_equal(np.concatenate(parts), full)


def test_preview_preserves_peaks():
    p = Protocol(segments=[Segment("hold", {"level": 0, "duration": 10}),
                           Segment("hold", {"level": 900, "duration": 0.0001}),
                           Segment("hold", {"level": 0, "duration": 10})])
    t, y = preview(p, RATE, points=500)
    assert y.max() == 900
    assert y.size <= 600


def test_sweep_values_inclusive_and_descending():
    assert sweep_values(50, 1000, 50)[-1] == 1000
    assert len(sweep_values(50, 1000, 50)) == 20
    assert sweep_values(100, 0, 25) == [100, 75, 50, 25, 0]
    with pytest.raises(ValueError):
        sweep_values(0, 1, 0)


def test_protocol_json_roundtrip():
    p = cycling("ao", [(0, 1), (150, 60)], cycles=2)
    q = Protocol.from_dict(p.to_dict())
    assert q.to_dict()["segments"] == p.to_dict()["segments"]
    assert q.value_range() == (0, 150)
