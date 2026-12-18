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

from ..diagnostics import SchedulerJitterProbe, timestamp
from ..hang_watchdog import StallWatch
from .event_bus import EventBus
from .models import DataBlock
from .ring_buffer import RingBuffer

log = logging.getLogger(__name__)


class AcquisitionEngine:
    def __init__(self, bus: EventBus):
        self.bus = bus
        self.settings_monitor = None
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
        self.release_error = ""
        self.cleanup_warning = ""

    def add_sink(self, fn: Callable[[DataBlock], None]) -> None:
        self.sinks.append(fn)

    def start(self, backend, profile, output, *, on_ready=None) -> None:
        if self.worker_alive:
            raise RuntimeError("Acquisition is already running.")
        self.backend, self.profile, self.output = backend, profile, output
        self.inputs = profile.inputs()
        self.rate = float(profile.sample_rate)
        rows = len(self.inputs) + len(profile.outputs())
        self.ring = RingBuffer(rows, int(self.rate * profile.ring_seconds))
        self.next_index = 0
        self.error = None
        self.cleanup_warning = ""
        self.stats.update(blocks=0, max_block=0, input_fill=0.0, input_backlog=0, ao_submitted=0,
                          ao_generated=None, saturated=set(), loop_ms=0.0, max_gap_ms=0.0,
                          min_ao_backlog_ms=float("inf"))
        self._sat_limits = np.array([c.hw_range * 0.999 for c in self.inputs])[:, None]
        self._last_sat_report = 0.0
        self._last_margin_report = 0.0
        try:
            if profile.outputs():
                output.initial_block(backend)
            else:
                backend.start(np.empty((0, 0)))
            if on_ready is not None:
                on_ready()
        except Exception:
            # Preload acceptance does not imply the sample clock started.
            self.stats["ao_submitted"] = output.write_index
            # The driver's release can also fail during a partial start.
            try:
                backend.stop()
            except Exception as exc:
                self.release_error = str(exc)
                log.exception("DAQ tasks could not be released after startup failure")
            raise
        self.stats["ao_submitted"] = output.write_index
        self.start_wall = time.time()
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._loop, name="Acquisition", daemon=True)
        self.jitter = SchedulerJitterProbe()
        self._thread.start()
        try:
            self.jitter.start()
        except RuntimeError:
            log.warning("Scheduler jitter probe unavailable", exc_info=True)
        self.bus.publish("acquisition.started", None)

    @property
    def worker_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout: float = 3.0) -> bool:
        self._stop.set()
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout)
        return not self.worker_alive

    def _loop(self) -> None:
        b = self.backend
        monitor = self.settings_monitor
        last_data = time.perf_counter()
        stall_limit = max(5.0, 3.0 / self.rate)
        fault_sample = None
        # Record what every thread was doing when an iteration runs well into the AO lead time.
        watch = StallWatch(min(0.15, 0.6 * self.profile.ao_lead_ms / 1000))
        st = self.stats
        t0 = None
        wall = serviced = returned = delivered = refilled = end = None
        refill_started = False
        previous_ms = None

        def timing(end):
            if t0 is None:
                return "loop not started"
            # A failed phase includes time through the exception. Later phases
            # have not run. Only format strings on a stall or error.
            service = serviced if serviced is not None else end
            read = returned if returned is not None else end
            sinks = delivered if delivered is not None else end
            refill_end = refilled if refilled is not None else end
            refill = f"{(refill_end-sinks)*1000:.3f}" if refill_started else "n/a"
            previous = "n/a" if previous_ms is None else f"{previous_ms:.3f}"
            return (f"start={timestamp(wall)} service_ms={(service-t0)*1000:.3f} "
                    f"read_ms={(read-service)*1000:.3f} sinks_ms={(sinks-read)*1000:.3f} "
                    f"refill_ms={refill} total_ms={(end-t0)*1000:.3f} previous_ms={previous}")

        def context():
            return (f"AI={self.next_index} AO_submitted={st.get('ao_submitted')} "
                    f"AO_generated={st.get('ao_generated')} lead={self.profile.ao_lead_ms:g} ms "
                    f"{timing(end)}")

        try:
            while not self._stop.is_set():
                end = time.perf_counter()
                wall_start = time.time()
                if t0 is not None:
                    gap = end - t0
                    st["max_gap_ms"] = max(st["max_gap_ms"], gap * 1000)
                    watch.check(gap, context)
                    previous_ms = gap * 1000
                t0, wall = end, wall_start
                serviced = returned = delivered = refilled = None
                refill_started = False
                watch.arm()
                if self.output.outputs:
                    backlog = b.ao_backlog()
                    st["ao_generated"] = st["ao_submitted"] - backlog
                    margin = backlog / self.rate * 1000
                    st["min_ao_backlog_ms"] = min(st["min_ao_backlog_ms"], margin)
                    self.output.service(b, backlog)
                    st["ao_submitted"] = self.output.write_index
                    if margin < 0.3 * self.profile.ao_lead_ms and time.time() - self._last_margin_report > 10:
                        self._last_margin_report = time.time()
                        log.warning("Low AO buffer margin %.1f ms before refill at AI %d (now submitted %d, last generated %d)",
                                    margin, self.next_index, st["ao_submitted"], st["ao_generated"])
                        self.bus.publish("acquisition.ao_margin_low", margin)
                serviced = time.perf_counter()
                ai = b.read(timeout=0.2)
                returned = time.perf_counter()
                n = ai.shape[1]
                if n == 0:
                    delivered = returned
                    elapsed = time.perf_counter() - last_data
                    if not self._stop.is_set() and elapsed >= stall_limit:
                        raise RuntimeError(f"No input samples for {elapsed:.1f} s at sample {self.next_index}. "
                                           "Check the DAQ and its sample clock.")
                    continue
                last_data = time.perf_counter()
                start = self.next_index
                if monitor is not None:
                    ai = monitor.split(ai)
                ao = self.output.written(start, n)
                if self.output.outputs and start + n > st["ao_submitted"]:
                    fault_sample = st["ao_submitted"]
                block = DataBlock(start, ai, ao, self.rate, time.time(), fault_sample)
                self.next_index = start + n
                self.ring.append(start, np.vstack((ai, ao)) if ao.shape[0] else ai)
                self._check_saturation(ai)
                for sink in self.sinks:
                    sink(block)
                delivered = time.perf_counter()
                if fault_sample is not None:
                    raise RuntimeError(f"AO command missing from sample {fault_sample}: AI reached {block.end}, "
                                       f"AO submitted {st['ao_submitted']}, last observed generated {st['ao_generated']}.")
                if self._stop.is_set():
                    break
                if self.output.outputs:
                    refill_started = True
                    backlog = b.ao_backlog()
                    st["min_ao_backlog_ms"] = min(st["min_ao_backlog_ms"], backlog / self.rate * 1000)
                    self.output.service(b, backlog)
                    st["ao_submitted"] = self.output.write_index
                    refilled = time.perf_counter()
                st["blocks"] += 1
                st["max_block"] = max(st["max_block"], n)
                size = b.input_buffer_size()
                st["input_backlog"] = b.input_backlog()
                st["input_fill"] = st["input_backlog"] / size if size else 0.0
                st["loop_ms"] = (time.perf_counter() - t0) * 1000
            if t0 is not None:
                end = time.perf_counter()
                watch.check(end - t0, context)
        except Exception as exc:  # HardwareError or anything unexpected
            end = time.perf_counter()
            self.error = str(exc)
            self.output.freeze()
            st["ao_submitted"] = self.output.write_index
            try:
                watch.error(context)
            except Exception:
                log.exception("Could not report acquisition failure to the hang log")
            watch.close()
            log.exception("Acquisition stopped by error")
            if fault_sample is not None:
                try:
                    log.error("AO command missing loop timing: %s", timing(end))
                except Exception:
                    log.exception("Could not format AO command missing loop timing")
            self.bus.publish("acquisition.fault", {"message": self.error,
                                                   "sample": self.next_index if fault_sample is None else fault_sample})
        finally:
            self.jitter.stop()
            watch.close()
            safe_ok = False
            try:
                b.stop()
            except Exception as exc:
                self.release_error = str(exc)
                log.exception("Backend stop failed")
            if self.output.outputs and not self.release_error:
                try:
                    safe_ok = b.emergency_safe(self.output.safe_raw())
                except Exception:
                    log.exception("Emergency safe output failed")
                log.info("Static safe output write accepted=%s after stopping at AI %d", safe_ok, self.next_index)
            if self.release_error:
                self.cleanup_warning = f"DAQ task release failed: {self.release_error}. Check the hardware."
            elif self.output.outputs and not safe_ok:
                self.cleanup_warning = "Could not confirm the static safe output write. Check the output independently."
            if self.error:
                self.bus.publish("acquisition.error", {"message": self.error, "safe_output": safe_ok,
                                                       "sample": self.next_index})
            self.bus.publish("acquisition.stopped", {"error": self.error, "safe_output": safe_ok})
            self.running = False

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
