"""Output Engine.

Owns every analog output. The AO stream runs continuously while monitoring and is
kept `lead` samples ahead of real time. Each sample is either the channel's hold
value (manual bias / safe value) or a sample of the active protocol program.

Because the engine decides which AO sample index each protocol sample lands on,
protocol start/end sample indices are exact by construction (relative to the AO
stream; see hardware/base.py for how that maps to AI samples).

Consequences of the lead time (default 250 ms, configurable):
  * a manual bias change or a Stop takes effect up to `lead` later;
  * samples already handed to the device always play out.
Stop All / hardware errors additionally abort the device tasks and attempt a
static write of safe values (see Workstation.stop_all).
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

from .event_bus import EventBus
from .ring_buffer import RingBuffer

log = logging.getLogger(__name__)


class OutputError(RuntimeError):
    pass


@dataclass
class OutputProgram:
    channel_id: str
    stream: object                       # WaveformStream
    end_behavior: str = "zero"
    end_value: float = 0.0
    on_start: Optional[Callable] = None  # (program) -> None, called in the acquisition thread
    on_end: Optional[Callable] = None
    start_sample: Optional[int] = None
    end_sample: Optional[int] = None
    prev_value: float = 0.0
    final_value: float = 0.0
    abort_reason: Optional[str] = None
    finished: bool = False
    aborted: bool = False
    meta: dict = field(default_factory=dict)


class OutputEngine:
    def __init__(self, bus: EventBus):
        self.bus = bus
        self._lock = threading.RLock()
        self.outputs = []
        self.armed = False
        self.program: Optional[OutputProgram] = None
        self.write_index = 0
        self.hold: dict[str, float] = {}
        self.history: Optional[RingBuffer] = None
        self._pending: list[tuple[str, float, str]] = []

    # ------------------------------------------------------------------
    def configure(self, profile) -> None:
        with self._lock:
            self.profile = profile
            self.outputs = profile.outputs()
            self.index = {c.id: i for i, c in enumerate(self.outputs)}
            self.rate = float(profile.sample_rate)
            self.lead = max(int(self.rate * profile.ao_lead_ms / 1000.0), int(self.rate * 0.02))
            self.min_chunk = max(1, int(self.rate * 0.005))
            self.hold = {c.id: c.safe_value for c in self.outputs}
            cap = int(self.rate * profile.ring_seconds) + 4 * self.lead
            self.history = RingBuffer(len(self.outputs), cap) if self.outputs else None
            self.write_index = 0
            self.armed = False
            self.program = None
            self._pending.clear()

    def channel(self, cid: str):
        for c in self.outputs:
            if c.id == cid:
                return c
        return None

    # ---- arming & manual values ------------------------------------------
    def arm(self) -> None:
        with self._lock:
            if not self.outputs:
                raise OutputError("No analog output channel is configured.")
            self.armed = True
        self.bus.publish("output.armed", True)

    def disarm(self, reason: str = "user") -> None:
        with self._lock:
            self.armed = False
            if self.program and not self.program.finished:
                self.program.abort_reason = reason
            for c in self.outputs:
                if self.hold.get(c.id) != c.safe_value:
                    self.hold[c.id] = c.safe_value
                    self._pending.append((c.id, c.safe_value, f"disarm ({reason})"))
        self.bus.publish("output.armed", False)

    def check_value(self, cid: str, value: float) -> None:
        c = self.channel(cid)
        if c is None:
            raise OutputError("Unknown output channel.")
        if not np.isfinite(value):
            raise OutputError("Output value must be a finite number.")
        if not (c.out_min <= value <= c.out_max):
            raise OutputError(f"{value:g} {c.unit} is outside the limits of {c.name} "
                              f"({c.out_min:g} … {c.out_max:g} {c.unit}).")

    def set_hold(self, cid: str, value: float, source: str = "manual") -> None:
        with self._lock:
            if not self.armed:
                raise OutputError("Output is not armed.")
            if self.program and not self.program.finished and self.program.channel_id == cid:
                raise OutputError("A protocol is driving this channel. Stop it first.")
            self.check_value(cid, value)
            self.hold[cid] = float(value)
            self._pending.append((cid, float(value), source))

    def hold_value(self, cid: str) -> float:
        return self.hold.get(cid, 0.0)

    # ---- programs ----------------------------------------------------------
    def start_program(self, program: OutputProgram) -> None:
        with self._lock:
            if not self.armed:
                raise OutputError("Output is not armed.")
            if self.program and not self.program.finished:
                raise OutputError("Another protocol is already running.")
            if program.channel_id not in self.index:
                raise OutputError("The protocol's output channel is not configured.")
            self.program = program

    def abort_program(self, reason: str = "user") -> None:
        with self._lock:
            if self.program and not self.program.finished:
                self.program.abort_reason = reason

    @property
    def busy(self) -> bool:
        p = self.program
        return bool(p and not p.finished)

    # ---- stream generation (acquisition thread) ---------------------------
    def initial_block(self) -> np.ndarray:
        return self._generate(self.lead)

    def service(self, backend) -> None:
        if not self.outputs:
            return
        need = self.lead - backend.ao_backlog()
        if need >= self.min_chunk:
            backend.write_ao(self._generate(need))

    def _end_value(self, prog: OutputProgram, last: float) -> float:
        c = self.outputs[self.index[prog.channel_id]]
        if not self.armed or (prog.abort_reason and prog.abort_reason != "user"):
            return c.safe_value               # disarm, Stop All, errors: never the protocol's end value
        b = prog.end_behavior
        if b == "previous":
            v = prog.prev_value
        elif b == "defined":
            v = prog.end_value
        elif b == "hold":
            v = last if not prog.abort_reason else c.safe_value
        else:
            v = 0.0
        return v if c.out_min <= v <= c.out_max else c.safe_value

    def _generate(self, n: int) -> np.ndarray:
        callbacks = []
        with self._lock:
            phys = np.empty((len(self.outputs), n))
            for c in self.outputs:
                phys[self.index[c.id], :] = self.hold[c.id]
            for cid, value, source in self._pending:
                c = self.channel(cid)
                self.bus.publish("output.changed", {"channel": cid, "name": c.name if c else cid, "value": value,
                                                    "unit": c.unit if c else "", "sample": self.write_index,
                                                    "source": source})
            self._pending.clear()

            prog = self.program
            if prog is not None and not prog.finished and not self.armed and not prog.abort_reason:
                prog.abort_reason = "disarm"
            if prog is not None and not prog.finished:
                i = self.index[prog.channel_id]
                if prog.start_sample is None:
                    prog.start_sample = self.write_index
                    prog.end_sample = prog.start_sample + prog.stream.total
                    prog.prev_value = self.hold[prog.channel_id]
                    callbacks.append(prog.on_start)
                if prog.abort_reason:
                    prog.end_sample = self.write_index
                    last = self.hold[prog.channel_id]
                    m = 0
                    prog.aborted = True
                else:
                    m = min(n, prog.stream.remaining)
                    if m:
                        phys[i, :m] = prog.stream.read(m)
                    last = phys[i, m - 1] if m else self.hold[prog.channel_id]
                if prog.aborted or prog.stream.remaining == 0:
                    v = self._end_value(prog, last)
                    self.hold[prog.channel_id] = v
                    phys[i, m:] = v
                    prog.final_value = v
                    prog.finished = True
                    callbacks.append(prog.on_end)

            if not self.armed:
                # Safety invariant: while disarmed every output generates its safe value, whatever a
                # protocol, its end behaviour or a pending manual change asked for.
                for c in self.outputs:
                    self.hold[c.id] = c.safe_value
                    phys[self.index[c.id], :] = c.safe_value
            raw = np.empty_like(phys)
            for c in self.outputs:
                i = self.index[c.id]
                row = phys[i]
                if row.size and (row.min() < c.out_min - 1e-9 or row.max() > c.out_max + 1e-9):
                    np.clip(row, c.out_min, c.out_max, out=row)
                    log.error("Output limit guard clipped %s", c.name)
                    self.bus.publish("output.limit_guard", c.name)
                raw[i] = np.clip(c.to_raw(row), -c.hw_range, c.hw_range)
            self.history.append(self.write_index, raw)
            self.write_index += n
        for cb in callbacks:
            if cb is not None:
                try:
                    cb(prog)
                except Exception:
                    log.exception("Output program callback failed")
        return raw

    # ---- readback ----------------------------------------------------------
    def written(self, start: int, n: int) -> np.ndarray:
        """Raw AO actually written for sample indices [start, start+n). NaN if unavailable."""
        if not self.outputs:
            return np.empty((0, n))
        s, data = self.history.get(start, start + n)
        if s == start and data.shape[1] == n:
            return data
        out = np.full((len(self.outputs), n), np.nan)
        if data.shape[1]:
            out[:, s - start:s - start + data.shape[1]] = data
        return out

    def value_at(self, cid: str, sample: int) -> Optional[float]:
        if cid not in self.index or self.history is None:
            return None
        s, d = self.history.get(sample, sample + 1)
        if d.shape[1] == 0:
            return None
        c = self.outputs[self.index[cid]]
        return float(c.to_physical(d[self.index[cid], 0]))

    def safe_raw(self) -> dict[str, float]:
        return {c.id: float(c.to_raw(c.safe_value)) for c in self.outputs}
