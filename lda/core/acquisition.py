"""Acquisition Engine.

One worker thread owns the hardware session. Each loop iteration:
    1. tops up the AO stream (OutputEngine.service)
    2. reads every newly acquired AI sample (hardware-timed)
    3. tags the block with its absolute start sample index and the AO samples
       written for the same indices
    4. appends to the ring buffer (display / pre-record) and hands the block to
       sinks (recording, protocol engine). Sinks must never block.

The UI never calls the hardware. Monitoring keeps running regardless of Recording
or Protocol state.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import numpy as np

from .event_bus import EventBus
from .models import DataBlock
from .ring_buffer import RingBuffer

log = logging.getLogger(__name__)


class AcquisitionEngine:
    def __init__(self, bus: EventBus):
        self.bus = bus
        self.backend = None
        self.output = None
        self.ring: RingBuffer | None = None
        self.sinks: list[Callable[[DataBlock], None]] = []
        self.next_index = 0
        self.running = False
        self.error: str | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.stats = {"blocks": 0, "max_block": 0, "input_fill": 0.0, "saturated": set(), "loop_ms": 0.0}
        self.start_wall = 0.0

    def add_sink(self, fn: Callable[[DataBlock], None]) -> None:
        self.sinks.append(fn)

    def start(self, backend, profile, output) -> None:
        if self.running:
            raise RuntimeError("Acquisition is already running.")
        self.backend, self.profile, self.output = backend, profile, output
        self.inputs = profile.inputs()
        self.rate = float(profile.sample_rate)
        rows = len(self.inputs) + len(profile.outputs())
        self.ring = RingBuffer(rows, int(self.rate * profile.ring_seconds))
        self.next_index = 0
        self.error = None
        self.stats.update(blocks=0, max_block=0, input_fill=0.0, saturated=set(), loop_ms=0.0, max_gap_ms=0.0,
                          min_ao_backlog_ms=float("inf"))
        self._sat_limits = np.array([c.hw_range * 0.999 for c in self.inputs])[:, None]
        self._last_sat_report = 0.0
        self._last_margin_report = 0.0
        initial = output.initial_block() if profile.outputs() else np.empty((0, 0))
        backend.start(initial)          # raises HardwareError on failure (nothing is running then)
        self.start_wall = time.time()
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._loop, name="Acquisition", daemon=True)
        self._thread.start()
        self.bus.publish("acquisition.started", None)

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout)
        self._thread = None

    def _loop(self) -> None:
        b = self.backend
        last = last_data = time.perf_counter()
        stall_limit = max(5.0, 3.0 / self.rate)
        try:
            while not self._stop.is_set():
                t0 = time.perf_counter()
                st = self.stats
                st["max_gap_ms"] = max(st["max_gap_ms"], (t0 - last) * 1000)
                last = t0
                if self.output.outputs:
                    margin = b.ao_backlog() / self.rate * 1000
                    st["min_ao_backlog_ms"] = min(st["min_ao_backlog_ms"], margin)
                    if margin < 0.3 * self.profile.ao_lead_ms and time.time() - self._last_margin_report > 10:
                        self._last_margin_report = time.time()
                        self.bus.publish("acquisition.ao_margin_low", margin)
                self.output.service(b)
                ai = b.read(timeout=0.2)
                n = ai.shape[1]
                if n == 0:
                    elapsed = time.perf_counter() - last_data
                    if not self._stop.is_set() and elapsed >= stall_limit:
                        raise RuntimeError(f"No input samples for {elapsed:.1f} s at sample {self.next_index}. "
                                           "Check the DAQ and its sample clock.")
                    continue
                last_data = time.perf_counter()
                start = self.next_index
                ao = self.output.written(start, n)
                block = DataBlock(start, ai, ao, self.rate, time.time())
                self.next_index = start + n
                self.ring.append(start, np.vstack((ai, ao)) if ao.shape[0] else ai)
                self._check_saturation(ai)
                for sink in self.sinks:
                    sink(block)
                self.output.service(b)
                st["blocks"] += 1
                st["max_block"] = max(st["max_block"], n)
                size = b.input_buffer_size()
                st["input_fill"] = (b.input_backlog() / size) if size else 0.0
                st["loop_ms"] = (time.perf_counter() - t0) * 1000
        except Exception as exc:  # HardwareError or anything unexpected
            self.error = str(exc)
            log.exception("Acquisition stopped by error")
        finally:
            self.running = False
            try:
                b.stop()
            except Exception:
                log.exception("Backend stop failed")
            if self.error:
                safe_ok = False
                try:
                    safe_ok = b.emergency_safe(self.output.safe_raw())
                except Exception:
                    log.exception("Emergency safe output failed")
                self.bus.publish("acquisition.error", {"message": self.error, "safe_output": safe_ok,
                                                       "sample": self.next_index})
            self.bus.publish("acquisition.stopped", {"error": self.error})

    def _check_saturation(self, ai: np.ndarray) -> None:
        if ai.shape[0] == 0:
            return
        sat = np.any(np.abs(ai) >= self._sat_limits, axis=1)
        names = {self.inputs[i].name for i in np.flatnonzero(sat)}
        self.stats["saturated"] = names
        now = time.time()
        if names and now - self._last_sat_report > 2.0:
            self._last_sat_report = now
            self.bus.publish("acquisition.saturation", sorted(names))
