"""Simulated DAQ stalls and independent scheduler delay reporting."""
import logging
import re
import time
from types import SimpleNamespace

import numpy as np
import pytest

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


@pytest.mark.parametrize("failure", ["none", "context", "report"])
def test_first_iteration_fault_survives_diagnostic_failure(tmp_path, monkeypatch, caplog, failure):
    class FailingRead(SimulatedDAQ):
        def read(self, timeout):
            raise RuntimeError("first read failed")

    def broken(*args):
        raise RuntimeError("diagnostic failure")

    if failure == "context":
        monkeypatch.setattr("lda.core.acquisition.timestamp", broken)
    elif failure == "report":
        monkeypatch.setattr(StallWatch, "error", broken)

    events = {}
    bus = EventBus()
    for topic in ("acquisition.fault", "acquisition.error"):
        bus.subscribe(topic, events.__setitem__)
    acq = AcquisitionEngine(bus)
    output = OutputEngine(bus)
    profile = default_profile()
    output.configure(profile)
    path = tmp_path / "hang.log"
    with HangWatchdog(path, lambda: "", timeout=60):
        acq.start(FailingRead(profile), profile, output)
        acq._thread.join(2)
    assert not acq.worker_alive and acq.error == "first read failed"
    assert events["acquisition.fault"] == {"message": acq.error, "sample": 0}
    assert events["acquisition.error"]["message"] == acq.error
    if failure == "none":
        assert "previous_ms=n/a" in path.read_text()
    else:
        assert "diagnostic failure" in caplog.text
        if failure == "context":
            assert "context unavailable" in path.read_text()


def test_probe_repeated_sessions_leave_no_threads():
    bus = EventBus()
    engine = AcquisitionEngine(bus)
    profile = default_profile()
    output = OutputEngine(bus)
    probes = []
    for _ in range(4):
        output.configure(profile)
        engine.start(SimulatedDAQ(profile), profile, output)
        probes.append(engine.jitter)
        assert engine.stop()
        engine.jitter.join(.5)
    assert len(set(probes)) == 4
    assert not any(probe.is_alive() for probe in probes)


@pytest.mark.parametrize("missing_name", [False, True])
def test_unreadable_dump_is_unknown(tmp_path, monkeypatch, caplog, missing_name):
    def unreadable(*args):
        raise OSError("read denied")

    path = tmp_path / "hang.log"
    with HangWatchdog(path, lambda: "", timeout=60):
        watch = StallWatch(.15)
        try:
            watch.arm()
            if missing_name:
                watch.file = SimpleNamespace(write=watch.file.write, tell=watch.file.tell)
            else:
                monkeypatch.setattr("lda.hang_watchdog.open", unreadable, raising=False)
            watch.error(lambda: "first read")
        finally:
            watch.close()
    assert "dump_triggered=unknown first read" in path.read_text()
    assert "Could not check the hang log" in caplog.text


def test_stall_warning_handles_broken_context(caplog):
    def broken():
        raise RuntimeError("cannot format context")

    watch = StallWatch(.15)
    assert watch.check(.2, broken)
    assert "Could not format acquisition stall context" in caplog.text
    assert "context unavailable" in caplog.text


@pytest.mark.parametrize("case", ["low1", "low2", "fail1", "fail2", "noao", "ahead", "empty", "sink", "normal"])
def test_single_loop_ao_diagnostics(case, caplog):
    p = default_profile()
    p.sample_rate, p.ao_lead_ms = 10000, 100
    if case == "noao":
        p.outputs()[0].enabled = False
    out = OutputEngine(EventBus())
    out.configure(p)
    acq = AcquisitionEngine(out.bus)
    queries, writes, blocks = [], [], []

    def backlog():
        queries.append(1)
        return 100 if case.endswith(str(len(queries))) else 1000

    def write(data):
        writes.append(data.shape[1])
        if case.startswith("fail"):
            raise RuntimeError("reject")

    def read(timeout):
        if case == "empty":
            acq._stop.set()
        return np.zeros((2, {"empty": 0, "ahead": 1001}.get(case, 100)))

    def sink(block):
        blocks.append(block)
        if case == "sink":
            acq._stop.set()

    acq.add_sink(sink)
    backend = SimpleNamespace(start=lambda data: None, read=read, write_ao=write, ao_backlog=backlog,
                              input_buffer_size=lambda: 0, input_backlog=lambda: acq._stop.set() or 0,
                              stop=lambda: None, emergency_safe=lambda raw: True)
    acq.start(backend, p, out)
    acq._thread.join(5)
    assert not acq.worker_alive
    assert len(queries) == (0 if case == "noao" else 1 if case in ("empty", "sink", "ahead", "fail1") else 2)
    low = case.startswith(("low", "fail"))
    assert writes == ([900] if low else [])
    assert acq.stats["min_ao_backlog_ms"] == (float("inf") if not out.outputs else 10 if low else 100)
    assert ("Low AO buffer margin" in caplog.text) == (case == "low1")
    assert acq.stats["ao_submitted"] == (0 if not out.outputs else 1900 if case.startswith("low") else 1000)
    if case == "ahead":
        assert "missing from sample 1000" in acq.error and np.isnan(blocks[0].ao[0, 1000])
    else:
        assert acq.error == ("reject" if case.startswith("fail") else None)
