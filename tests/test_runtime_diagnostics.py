"""Collection and process diagnostics. No hardware or host settings."""
import ctypes
import gc
import re
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from lda import diagnostics
from lda.core.acquisition import AcquisitionEngine
from lda.core.event_bus import EventBus
from lda.core.output import OutputEngine
from lda.hardware.config import default_profile
from lda.hardware.simulated_daq import SimulatedDAQ
from lda.hang_watchdog import HangWatchdog


def test_deferred_gc(caplog):
    now = 0
    monitor = diagnostics.GCMonitor(clock=lambda: now)

    def collect(generation, ms):
        nonlocal now
        info = dict(generation=generation, collected=8, uncollectable=2)
        monitor.callback("start", info)
        now += ms * 1_000_000
        monitor.callback("stop", info)

    collect(0, 80)
    collect(1, 80)
    collect(2, 49)
    collect(2, 50)
    assert not monitor.pending
    collect(2, 51)
    assert len(monitor.pending) == 1 and not caplog.records
    wall, _, counts, *_ = monitor.pending[0]
    monitor.flush()
    assert not monitor.pending
    assert caplog.messages == [f"Slow GC gen2 at {diagnostics.timestamp(wall)}: 51.000 ms, counts={counts}, "
                               f"collected=8, uncollectable=2, thread={threading.current_thread().name}"]
    for i in range(65):
        collect(2, 51 + i)
    assert len(monitor.pending) == 64 and monitor.pending[0][1] == 52


def test_gc_without_thread_registry(monkeypatch):
    monitor = diagnostics.GCMonitor(clock=iter([0, 60_000_000]).__next__)
    monkeypatch.setattr(diagnostics, "threading", SimpleNamespace(get_ident=lambda: 42))
    monitor.callback("start", {"generation": 2})
    monitor.callback("stop", {"generation": 2, "collected": 0, "uncollectable": 0})
    assert monitor.pending[0][-1] == "native-42"


def test_real_collection():
    before = list(gc.callbacks)
    monitor = diagnostics.GCMonitor(threshold_ms=0)
    try:
        monitor.install()
        monitor.install()
        gc.collect(2)
        assert monitor.pending and monitor.pending[-1][1] > 0
    finally:
        monitor.uninstall()
    assert gc.callbacks == before


def test_resource_snapshot():
    memory, counts, threads = diagnostics.resource_snapshot()
    assert len(counts) == 3 and all(n >= 0 for n in counts)
    assert threads >= 1
    if sys.platform != "win32":
        assert memory["peak_rss"] > 0
    else:
        assert memory["rss"] > 0 and memory["private"] > 0


def test_windows_memory_layout():
    def read(handle, pointer, size):
        assert handle == 123
        # Two DWORDs followed by nine SIZE_T fields, independent of Python field names.
        assert size == 8 + 9 * ctypes.sizeof(ctypes.c_size_t)
        address = ctypes.cast(pointer, ctypes.c_void_p).value
        assert ctypes.c_uint32.from_address(address).value == size
        fields = (ctypes.c_size_t * 9).from_address(address + 8)
        fields[1], fields[8] = 987654, 765432
        return 1

    kernel = SimpleNamespace(GetCurrentProcess=Mock(return_value=123), K32GetProcessMemoryInfo=read)
    assert diagnostics._windows_memory(kernel) == {"rss": 987654, "private": 765432}


@pytest.mark.parametrize("outputs", [True, False])
def test_refill_timing(outputs, tmp_path, caplog, ui_sim_clock):
    profile = default_profile()
    if not outputs:
        for channel in profile.outputs():
            channel.enabled = False
    bus = EventBus()
    acq = AcquisitionEngine(bus)
    output = OutputEngine(bus)
    output.configure(profile)
    calls = 0
    service = output.service

    def delayed(*args):
        nonlocal calls
        calls += 1
        if calls == 2:
            time.sleep(.2)
        service(*args)

    output.service = delayed
    if not outputs:
        acq.add_sink(lambda block: time.sleep(.2))
    path = tmp_path / "hang.log"
    with HangWatchdog(path, lambda: "", timeout=60):
        acq.start(SimulatedDAQ(profile), profile, output)
        deadline = time.monotonic() + 4
        while not acq.stats["blocks"] and acq.worker_alive and time.monotonic() < deadline:
            time.sleep(.005)
        assert acq.stop()
    assert not acq.error
    line = next(m for m in caplog.messages if "Acquisition loop delayed" in m)
    read, refill = re.search(r"read_ms=([\d.]+) sinks_ms=\S+ refill_ms=(\S+)", line).groups()
    assert f"refill_ms={refill}" in path.read_text()
    assert float(read) < 150
    if outputs:
        assert 190 <= float(refill) < 400
    else:
        assert refill == "n/a" and calls == 0


@pytest.mark.parametrize("failed_call", [1, 2])
def test_failed_service_timing(failed_call, tmp_path, ui_sim_clock):
    profile = default_profile()
    bus = EventBus()
    acq = AcquisitionEngine(bus)
    output = OutputEngine(bus)
    output.configure(profile)
    service = output.service
    calls = 0

    def fail(*args):
        nonlocal calls
        calls += 1
        if calls == failed_call:
            time.sleep(.06)
            raise RuntimeError("simulated service failure")
        service(*args)

    output.service = fail
    path = tmp_path / "hang.log"
    with HangWatchdog(path, lambda: "", timeout=60):
        acq.start(SimulatedDAQ(profile), profile, output)
        acq._thread.join(5)
        assert not acq.worker_alive
    assert acq.error == "simulated service failure"
    line = next(row for row in path.read_text().splitlines() if "Acquisition loop error" in row)
    refill = re.search(r"refill_ms=(\S+)", line).group(1)
    if failed_call == 1:
        assert refill == "n/a"
    else:
        assert float(refill) >= 55
        assert float(re.search(r"read_ms=(\S+)", line).group(1)) < float(refill)


@pytest.mark.parametrize("stop", ["manual", "fault", "restart", "release_error"])
def test_object_census_only_after_daq_cleanup(tmp_path, caplog, monkeypatch, stop):
    from lda.core.workstation import Workstation

    ws = Workstation(default_profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    caplog.set_level("INFO", logger="lda.diagnostics")
    scans = []

    def get_objects():
        scans.append((ws.monitoring, ws.acquisition.worker_alive, ws.backend._running))
        return [[], [], {}]

    monkeypatch.setattr(gc, "get_objects", get_objects)
    try:
        ws.start_monitoring()
        ws.poll()
        diagnostics.resource_snapshot()
        assert not scans
        if stop == "manual":
            ws.stop_monitoring()
        elif stop == "release_error":
            with monkeypatch.context() as patch:
                patch.setattr(ws.backend, "stop", Mock(side_effect=RuntimeError("still running")))
                ws.stop_monitoring()
                ws.poll()
                assert ws.acquisition.release_error and not scans
            ws.start_monitoring()  # Release retry must succeed before scanning.
        else:
            ws.backend.inject_error()
            deadline = time.monotonic() + 3
            while ws.acquisition.worker_alive and time.monotonic() < deadline:
                time.sleep(.01)
            assert not ws.acquisition.worker_alive and not ws.monitoring
            if stop == "restart":
                ws.start_monitoring()  # An immediate restart can precede the next UI poll.
        ws.poll()
        ws.poll()
        assert scans == [(False, False, False)]
        census = [line for line in caplog.messages if line.startswith("Object census:")]
        assert len(census) == 1
        assert re.fullmatch(r"Object census: tracked=3, top=\[list:2, dict:1\], took=[\d.]+ ms", census[0])
    finally:
        ws.shutdown()
