import numpy as np
import pytest

from lda.core.event_bus import EventBus
from lda.core.output import OutputEngine, OutputProgram
from lda.hardware.base import HardwareError
from lda.hardware.config import default_profile
from lda.hardware.simulated_daq import SimulatedDAQ
from lda.protocols.models import step_trial
from lda.protocols.waveform_generator import WaveformStream


def test_simulated_clock_edges(monkeypatch):
    p = default_profile()
    p.sample_rate = 10000
    device = SimulatedDAQ(p)
    now = [0.]
    monkeypatch.setattr("lda.hardware.simulated_daq.time", type("Clock", (), {"perf_counter": lambda: now[0]}))
    write = device.write_ao
    data = np.zeros((1, 1000))
    def slow_preload(raw):
        now[0] = .3
        write(raw)

    device.write_ao = slow_preload
    device.start(data)
    assert device.ao_backlog() == 1000
    device._elapsed_samples = lambda: 1000
    assert device.read(0).shape[1] == 1000
    write(data)
    device._elapsed_samples = lambda: 2001
    with pytest.raises(HardwareError, match="underflow"):
        write(data)
    with pytest.raises(HardwareError, match="underflow"):
        device.read(0)


def test_simulated_clock_edges_short_stall():
    p = default_profile()
    p.sample_rate, p.ao_lead_ms = 50000, 250
    device = SimulatedDAQ(p)
    clock = 0
    device._elapsed_samples = lambda: clock
    out = OutputEngine(EventBus())
    out.configure(p)
    out.initial_block(device)
    out.arm()
    program = OutputProgram("ao_cmd", WaveformStream(step_trial("ao_cmd", 100, 7, 0), out.rate))
    out.start_program(program)
    while clock < 350000 + out.lead:
        clock += 9500 if clock == 10000 else 1000
        device.read(0)
        out.service(device)
    assert program.finished and program.stream.position == 350000
    np.testing.assert_allclose(out.written(out.lead, 350000), 1)
