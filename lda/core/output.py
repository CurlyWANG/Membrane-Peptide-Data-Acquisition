"""Output Engine.

Owns every analog output. The AO stream runs continuously while monitoring and is
kept `lead` samples ahead of real time. Each sample is either the channel's hold
value (manual bias / safe value) or a sample of the active protocol program.

Because the engine decides which AO sample index each protocol sample lands on,
protocol start/end sample indices are exact by construction (relative to the AO
stream; see hardware/base.py for how that maps to AI samples).

During healthy streaming, queued samples and one frozen write introduce a delay
for a manual change, Disarm or Stop All. Stopping monitoring or
ending acquisition on error releases the tasks before a static safe write.
"""
from __future__ import annotations

import logging
import threading
from copy import copy
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Callable, Optional

import numpy as np

from .event_bus import EventBus
from .ring_buffer import RingBuffer

log = logging.getLogger(__name__)


class OutputError(RuntimeError):
    pass


class StopLevel(IntEnum):
    NONE = 0
    USER = 1
    SAFETY = 2
    ALL = 3


SAFE_PENDING = "Safe output pending. Wait for the safe block to be submitted."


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
    run_id: str = ""
    stop_level: StopLevel = StopLevel.NONE
    stop_seq: int = 0


@dataclass(frozen=True)
class _Change:
    seq: int
    channel: str
    value: float
    source: str


@dataclass(frozen=True)
class _Block:
    epoch: int
    start: int
    raw: np.ndarray
    current: Optional[OutputProgram]
    prepared: Optional[OutputProgram]
    changes: tuple[_Change, ...]
    safety: int
    clipped: tuple[str, ...]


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
        self._pending: dict[str, _Change] = {}
        self._seq = self._epoch = self._safety = 0
        self._faulted = self._writing = False

    # ------------------------------------------------------------------
    def configure(self, profile) -> None:
        with self._lock:
            if self._writing:
                raise OutputError("AO write still in progress.")
            self._epoch += 1
            self._safety = 0
            self._faulted = False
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
    @property
    def epoch(self) -> int:
        with self._lock:
            return self._epoch

    @property
    def safety_pending(self) -> bool:
        with self._lock:
            return bool(self._safety)

    def _request(self) -> int:
        if self._faulted:
            raise OutputError("Output stream failed. Restart monitoring.")
        self._seq += 1
        return self._seq

    def _check_ready(self):
        if self._safety:
            raise OutputError(SAFE_PENDING)
        if not self.armed:
            raise OutputError("Output is not armed.")

    def arm(self) -> None:
        with self._lock:
            if not self.outputs:
                raise OutputError("No analog output channel is configured.")
            self._request()
            self.armed = True
        self.bus.publish("output.armed", True)

    def _upgrade(self, level: StopLevel, reason: str, seq: int, run_id=None) -> bool:
        p = self.program
        if not p or p.finished or (run_id is not None and p.run_id != run_id):
            return False
        if level > p.stop_level:
            p.stop_level, p.abort_reason, p.stop_seq = level, reason, seq
        return True

    def disarm(self, reason: str = "user") -> Optional[str]:
        with self._lock:
            if self._faulted:
                return
            seq = self._request()
            self.armed = False
            level = StopLevel.ALL if reason == "stop all" else StopLevel.SAFETY
            stopped = self._upgrade(level, reason, seq)
            run_id = self.program.run_id if stopped else None
            if self.outputs and not self._safety:
                self._safety = seq
                for c in self.outputs:
                    self.hold[c.id] = c.safe_value
                    self._pending[c.id] = _Change(seq, c.id, c.safe_value, f"disarm ({reason})")
        self.bus.publish("output.armed", False)
        return run_id

    def freeze(self) -> None:
        """Reject requests immediately, before publishing the acquisition fault."""
        with self._lock:
            self._faulted = True

    def fault(self) -> None:
        with self._lock:
            self._faulted = True
            self.armed = False
            self._safety = 0
            self._pending.clear()
            self.hold = {c.id: c.safe_value for c in self.outputs}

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
            seq = self._request()
            self._check_ready()
            if self.program and not self.program.finished and self.program.channel_id == cid:
                raise OutputError("A protocol is driving this channel. Stop it first.")
            self.check_value(cid, value)
            self.hold[cid] = float(value)
            self._pending[cid] = _Change(seq, cid, float(value), source)

    def hold_value(self, cid: str) -> float:
        with self._lock:
            return self.hold.get(cid, 0.0)

    # ---- programs ----------------------------------------------------------
    def start_program(self, program: OutputProgram, *, epoch=None) -> None:
        with self._lock:
            if epoch is not None and epoch != self._epoch:
                raise OutputError("Monitoring changed during protocol preparation.")
            self._request()
            self._check_ready()
            if self.program and not self.program.finished:
                raise OutputError("Another protocol is already running.")
            if program.channel_id not in self.index:
                raise OutputError("The protocol's output channel is not configured.")
            program.prev_value = self.hold[program.channel_id]
            # A manual target superseded before freezing never reaches AO.
            self._pending.pop(program.channel_id, None)
            self.program = program

    def abort_program(self, reason: str = "user", run_id=None) -> bool:
        with self._lock:
            if self._faulted:
                return False
            level = StopLevel.USER if reason == "user" else StopLevel.SAFETY
            return self._upgrade(level, reason, self._request(), run_id)

    @property
    def busy(self) -> bool:
        with self._lock:
            return bool(self.program and not self.program.finished)

    # ---- stream generation (acquisition thread) ---------------------------
    def initial_block(self, backend=None) -> np.ndarray:
        if backend is None:
            return self._generate(self.lead).raw
        return self._submit(backend, initial=True)

    def service(self, backend, backlog: int | None = None) -> None:
        if self.outputs:
            self._submit(backend, backlog)

    def _submit(self, backend, backlog=None, *, initial=False):
        with self._lock:
            if self._writing or self._faulted:
                raise OutputError("AO stream busy or failed.")
            self._writing = True
        try:
            if initial:
                n = self.lead
            else:
                if backlog is None:
                    backlog = backend.ao_backlog()
                if backlog < 0 and hasattr(backend, "check_ao_backlog"):
                    backend.check_ao_backlog(backlog)
                n = self.lead - backlog
                if n < self.min_chunk:
                    return
            block = self._generate(n)
            try:
                if initial:
                    backend.start(block.raw)
                else:
                    backend.write_ao(block.raw)
            except Exception:
                with self._lock:
                    self._faulted = True
                    confirmed = getattr(backend, "ao_samples_written", None)
                    if (block.epoch == self._epoch and block.start == self.write_index
                            and isinstance(confirmed, (int, np.integer))
                            and block.start < confirmed <= block.start + n):
                        self.history.append(block.start, block.raw[:, :confirmed-block.start])
                        self.write_index = int(confirmed)
                raise
            callbacks = self._commit(block)
            self._notify(block, callbacks)
            return block.raw
        except Exception:
            self.freeze()
            raise
        finally:
            with self._lock:
                self._writing = False

    def _end_value(self, prog: OutputProgram, last: float) -> float:
        c = self.outputs[self.index[prog.channel_id]]
        if prog.stop_level >= StopLevel.SAFETY:
            return c.safe_value               # disarm, Stop All, errors: never the protocol's end value
        b = prog.end_behavior
        if b == "previous":
            v = prog.prev_value
        elif b == "defined":
            v = prog.end_value
        elif b == "hold":
            v = last if not prog.aborted else c.safe_value
        else:
            v = 0.0
        return v if c.out_min <= v <= c.out_max else c.safe_value

    def _generate(self, n: int) -> _Block:
        clipped = []
        with self._lock:
            phys = np.empty((len(self.outputs), n))
            for c in self.outputs:
                phys[self.index[c.id], :] = self.hold[c.id]
            current = self.program if self.busy else None
            prog = None
            if current is not None:
                # WaveformStream shares immutable segment definitions but has scalar cursors.
                prog = copy(current)
                prog.stream = copy(current.stream)
                i = self.index[prog.channel_id]
                if prog.start_sample is None:
                    prog.start_sample = self.write_index
                    prog.end_sample = prog.start_sample + prog.stream.total
                if prog.stop_level != StopLevel.NONE:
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
                    phys[i, m:] = v
                    prog.final_value = v
                    prog.finished = True

            if not self.armed:
                # Safety invariant: while disarmed every output generates its safe value, whatever a
                # protocol, its end behaviour or a pending manual change asked for.
                for c in self.outputs:
                    phys[self.index[c.id], :] = c.safe_value
            raw = np.empty_like(phys)
            for c in self.outputs:
                i = self.index[c.id]
                row = phys[i]
                if row.size and (row.min() < c.out_min - 1e-9 or row.max() > c.out_max + 1e-9):
                    np.clip(row, c.out_min, c.out_max, out=row)
                    clipped.append(c.name)
                raw[i] = np.clip(c.to_raw(row), -c.hw_range, c.hw_range)
            return _Block(self._epoch, self.write_index, raw, current, prog,
                          tuple(self._pending.values()), self._safety, tuple(clipped))

    def _commit(self, block: _Block) -> tuple:
        with self._lock:
            p, prepared = block.current, block.prepared
            if (self._epoch != block.epoch or block.start != self.write_index
                    or (p is not None and p is not self.program)):
                raise OutputError("Stale AO block.")
            self.history.append(block.start, block.raw)
            self.write_index += block.raw.shape[1]
            for change in block.changes:
                pending = self._pending.get(change.channel)
                if pending and pending.seq == change.seq:
                    del self._pending[change.channel]
            if self._safety == block.safety:
                self._safety = 0
            if p is None:
                return ()

            first = p.start_sample is None
            p.start_sample, p.end_sample = prepared.start_sample, prepared.end_sample
            p.stream = prepared.stream
            p.finished = prepared.finished
            if p.finished:
                # A late user stop cannot shorten accepted samples. A safety
                # stop changes the terminal target, never the frozen tail.
                if p.stop_level >= StopLevel.SAFETY:
                    p.aborted = True
                    p.final_value = self.channel(p.channel_id).safe_value
                else:
                    p.aborted, p.final_value = prepared.aborted, prepared.final_value
                    p.abort_reason = prepared.abort_reason
                self.hold[p.channel_id] = p.final_value
            callbacks = (p.on_start if first else None, p.on_end if p.finished else None)
            # Later requests can mutate the live stop latch before notification.
            return tuple((cb, copy(p)) for cb in callbacks if cb is not None)

    def _notify(self, block: _Block, callbacks: tuple) -> None:
        for change in block.changes:
            c = self.channel(change.channel)
            self.bus.publish("output.changed", {"channel": c.id, "name": c.name, "value": change.value,
                                                "unit": c.unit, "sample": block.start, "source": change.source})
        for name in block.clipped:
            log.error("Output limit guard clipped %s", name)
            self.bus.publish("output.limit_guard", name)
        for cb, snapshot in callbacks:
            try:
                cb(snapshot)
            except Exception:
                log.exception("Output program callback failed")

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
