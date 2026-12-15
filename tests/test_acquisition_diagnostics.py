"""Simulated DAQ stalls and independent scheduler delay reporting."""
import logging
import re
import time
from types import SimpleNamespace

import numpy as np

from lda import diagnostics
from lda.core.acquisition import AcquisitionEngine
from lda.core.event_bus import EventBus
from lda.core.output import OutputEngine
from lda.hang_watchdog import HangWatchdog, StallWatch
from lda.hardware.config import default_profile
from lda.hardware.simulated_daq import SimulatedDAQ


def start_engine(backend):
    bus = EventBus()
    output = OutputEngine(bus)
    output.configure(backend.profile)
    acq = AcquisitionEngine(bus)
    acq.start(backend, backend.profile, output)
    return acq


def test_slow_read_missing_command_keeps_error_and_logs_phases(tmp_path, caplog):
    class SlowRead(SimulatedDAQ):
        def read(self, timeout):
            if not self._delivered:
                return super().read(timeout)
            # The normal simulator raises underflow first. Emulate a driver
            # returning one AI sample beyond the submitted AO range instead.
            time.sleep(.20)
            return np.zeros((len(self.inputs), self._ao_written - self._delivered + 1))

    path = tmp_path / "hang.log"
    with HangWatchdog(path, lambda: "", timeout=60):
        acq = start_engine(SlowRead(default_profile()))
        acq._thread.join(5)
        assert not acq.worker_alive
    acq.jitter.join(1)
    assert not acq.jitter.is_alive()
    submitted = acq.stats["ao_submitted"]
    assert acq.error == (f"AO command missing from sample {submitted}: AI reached {submitted+1}, "
                         f"AO submitted {submitted}, last observed generated {acq.stats['ao_generated']}.")
    line = next(r.getMessage() for r in caplog.records if "AO command missing loop timing:" in r.getMessage())
    timing = line.split("timing: ")[1]
    assert re.search(r"start=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}[+-]", timing)
    fields = dict(pair.split("=") for pair in timing.split())
    assert float(fields["read_ms"]) >= 190
    assert float(fields["previous_ms"]) > 0
    assert float(fields["total_ms"]) >= float(fields["read_ms"])
    assert float(fields["service_ms"]) >= 0 and float(fields["sinks_ms"]) >= 0
    hang = path.read_text()
    assert any("Acquisition loop error" in row and timing in row and "dump_triggered=" in row
               for row in hang.splitlines())


def test_watch_arm_is_silent_and_elapsed_time_does_not_prove_dump(tmp_path, monkeypatch):
    path = tmp_path / "hang.log"
    with HangWatchdog(path, lambda: "", timeout=60):
        watch = StallWatch(.15)
        monkeypatch.setattr("faulthandler.dump_traceback_later", lambda *args, **kwargs: None)
        try:
            before = path.read_bytes()
            for _ in range(3):
                watch.arm()
            assert path.read_bytes() == before
            watch.check(.35, lambda: "slow")
            watch.arm()
            watch.error(lambda: "fault")
        finally:
            watch.close()
    text = path.read_text()
    assert "dump_triggered=no slow" in text
    assert "dump_triggered=suppressed fault" in text


def test_probe_exits_on_normal_stop():
    acq = start_engine(SimulatedDAQ(default_profile()))
    probe = acq.jitter
    assert probe.daemon and probe.is_alive()
    assert acq.stop()
    probe.join(1)
    assert not probe.is_alive()


def run_probe(monkeypatch, delays):
    probe = diagnostics.SchedulerJitterProbe()
    now = 0.0
    delays = iter(delays)

    def sleep(seconds):
        nonlocal now
        assert seconds == .01
        delay = next(delays, None)
        if delay is None:
            probe.stop()
            delay = 0
        now += seconds + delay

    monkeypatch.setattr(diagnostics, "time", SimpleNamespace(
        sleep=sleep, perf_counter=lambda: now, time=lambda: 1700000000 + now))
    probe.run()


def test_scheduler_jitter_quiet_minute(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="lda.diagnostics")
    run_probe(monkeypatch, [.001] * 6000)
    assert not caplog.records


def test_scheduler_jitter_rate_limit_and_summary(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="lda.diagnostics")
    run_probe(monkeypatch, [.150, .130] + [.005] * 700 + [.120] + [.005] * 3400)
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 2 and "150.000 ms" in warnings[0] and "120.000 ms" in warnings[1]
    assert re.search(r"\d\d:\d\d:\d\d\.\d{3}", warnings[0])
    summaries = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert summaries == ["Scheduler jitter last minute: max=150.000 ms p99=5.000 ms"]
