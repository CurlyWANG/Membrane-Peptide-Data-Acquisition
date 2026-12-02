"""Recording Engine.

Recording is independent of acquisition: a session is a sample-index range
[start_sample, end_sample) of the continuous acquisition stream written to one TDMS
file. Starting or stopping a recording never restarts acquisition or changes output.

Ownership:
  * "manual"   — started by the user, ends only when the user (or a timed/repeated
                 recording rule) stops it. Protocols add start/end markers to it.
  * "protocol" — created by a protocol with "Record with protocol" on; its range is
                 set from the protocol's exact sample boundaries (+ pre/post record)
                 and it finishes by itself.

Only one session is active at a time, so the same samples are never saved twice.

Data path: acquisition thread -> consume() (non-blocking, slices by sample index)
-> unbounded queue with a byte budget -> writer thread -> TDMS. If the budget is
exceeded the session is flagged "data_lost" with the exact gap, and an alarm is
raised; data is never dropped silently.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import math
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np

from ..storage.tdms_writer import TdmsSessionWriter
from .event_bus import EventBus
from .models import DataBlock

log = logging.getLogger(__name__)


@dataclass
class RecordingSession:
    path: Path
    owner: str                               # manual | protocol
    mode: str                                # continuous | timed | repeated | protocol
    writer: TdmsSessionWriter
    rate: float
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    start_sample: Optional[int] = None
    end_sample: Optional[int] = None
    next_expected: Optional[int] = None
    status: str = "armed"                   # armed | recording | finalizing | completed | error
    integrity: str = "ok"
    issues: list = field(default_factory=list)
    gaps: list = field(default_factory=list)
    markers: list = field(default_factory=list)
    protocols: list = field(default_factory=list)
    queued_samples: int = 0
    first_wall: Optional[float] = None
    stop_reason: str = ""
    created: float = field(default_factory=time.time)
    _buffer: list = field(default_factory=list)
    _buffered: int = 0

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def active(self) -> bool:
        return self.status in ("armed", "recording")

    def duration(self) -> float:
        return self.queued_samples / self.rate


class RecordingEngine:
    def __init__(self, bus: EventBus, byte_budget: int = 512 * 1024 * 1024):
        self.bus = bus
        self.byte_budget = byte_budget
        self.dropped_samples = 0
        self._lock = threading.RLock()
        self._active: Optional[RecordingSession] = None
        self._q: "queue.Queue" = queue.Queue()
        self._queued_bytes = 0
        self.flush_seconds = 0.5
        self.acquisition = None
        self.last_session: Optional[RecordingSession] = None
        self._thread = threading.Thread(target=self._writer_loop, name="TDMS writer", daemon=True)
        self._thread.start()

    def configure(self, profile, acquisition, extra_root: dict) -> None:
        self.profile = profile
        self.acquisition = acquisition
        self.rate = float(profile.sample_rate)
        self.ai = [c for c in profile.inputs() if c.record]
        self.ai_rows = [i for i, c in enumerate(profile.inputs()) if c.record]
        self.ao = profile.outputs()
        self.n_in = len(profile.inputs())
        self.extra_root = dict(extra_root)

    # ---- session lifecycle (UI / workstation thread) -----------------------
    @property
    def active(self) -> Optional[RecordingSession]:
        s = self._active
        return s if s and s.active else None

    def create(self, path: Path, owner: str, mode: str, metadata: dict, root_props: dict) -> RecordingSession:
        """Create and open the file now (so failures surface before any output starts)."""
        with self._lock:
            if self.active:
                raise RuntimeError("A recording is already active.")
            props = dict(self.extra_root)
            props.update(root_props)
            props.update({
                "sample_rate": self.rate, "recording_owner": owner, "recording_mode": mode,
                "metadata_json": json.dumps(metadata, ensure_ascii=False, default=str),
                "created": _dt.datetime.now().astimezone().isoformat(timespec="milliseconds"),
            })
            w = TdmsSessionWriter(path, props, self.ai, self.ao, self.rate, self.profile.store_calibrated)
            w.open()                                     # FileExistsError / OSError propagate
            s = RecordingSession(Path(path), owner, mode, w, self.rate)
            self._active = s
            self.last_session = s
        self.bus.publish("recording.created", s)
        return s

    def begin(self, s: RecordingSession, start: int, end: Optional[int] = None) -> bool:
        with self._lock:
            if s.status != "armed":
                return False          # stopped by the user before the range was known
            s.start_sample = int(start)
            s.end_sample = None if end is None else int(end)
            s.next_expected = s.start_sample
            s.status = "recording"
        self.bus.publish("recording.started", s)
        return True

    def set_end(self, s: RecordingSession, end: int) -> None:
        with self._lock:
            if s.active:
                s.end_sample = int(end)
        self._maybe_finish_idle(s)

    def transfer_to_manual(self) -> Optional[RecordingSession]:
        with self._lock:
            s = self.active
            if s and s.owner == "protocol":
                s.owner, s.mode, s.end_sample = "manual", "continuous", None
                self.bus.publish("recording.ownership", s)
            return s

    def stop(self, reason: str = "user") -> Optional[RecordingSession]:
        """End the active session at the newest acquired sample."""
        with self._lock:
            s = self.active
            if not s:
                return None
            s.stop_reason = reason
            now = self.acquisition.next_index if self.acquisition else 0
            if s.status == "armed" or s.start_sample is None:
                s.start_sample = s.start_sample if s.start_sample is not None else now
                s.end_sample = s.start_sample
                s.next_expected = s.start_sample
                s.status = "recording"
            else:
                s.end_sample = max(s.start_sample, min(s.end_sample if s.end_sample is not None else now, now))
        self._maybe_finish_idle(s)
        return s

    def force_finish(self, reason: str) -> None:
        """Finish immediately with whatever has been queued (acquisition has stopped)."""
        with self._lock:
            s = self.active
            if not s:
                return
            s.stop_reason = s.stop_reason or reason
            if s.next_expected is not None and s.end_sample is not None and s.next_expected < s.end_sample:
                s.issues.append(f"Ended early at sample {s.next_expected} ({reason}).")
                if reason != "user":
                    s.integrity = "incomplete"
            s.end_sample = s.next_expected if s.next_expected is not None else s.start_sample
            self._finish(s)

    def _maybe_finish_idle(self, s: RecordingSession) -> None:
        with self._lock:
            if s.active and s.end_sample is not None and s.next_expected is not None \
                    and s.next_expected >= s.end_sample:
                self._finish(s)

    def add_marker(self, sample: Optional[int], kind: str, label: str, extra: Optional[dict] = None) -> None:
        with self._lock:
            s = self.active
            if not s:
                return
            m = {"sample": sample, "kind": kind, "label": label,
                 "wall_time": _dt.datetime.now().astimezone().isoformat(timespec="milliseconds")}
            if sample is not None and s.start_sample is not None:
                m["file_sample"] = sample - s.start_sample
            if extra:
                m.update(extra)
            s.markers.append(m)

    def attach_protocol(self, snapshot: dict) -> None:
        with self._lock:
            s = self.active
            if s:
                s.protocols.append(snapshot)

    # ---- data path (acquisition thread) --------------------------------------
    def consume(self, block: DataBlock) -> None:
        with self._lock:
            s = self._active
            if not s or s.status != "recording" or s.start_sample is None:
                return
            if s.next_expected < block.start:
                self._backfill(s, block.start)
            end = s.end_sample if s.end_sample is not None else math.inf
            lo, hi = max(block.start, s.next_expected), min(block.end, end)
            if hi > lo:
                a, b = lo - block.start, hi - block.start
                rows = [block.ai[i, a:b] for i in self.ai_rows] + [block.ao[j, a:b] for j in range(block.ao.shape[0])]
                if s.first_wall is None:
                    s.first_wall = block.wall_time - (block.end - lo) / block.rate
                self._enqueue(s, lo, np.vstack(rows) if rows else np.empty((0, b - a)))
                s.next_expected = hi
            if s.end_sample is not None and s.next_expected >= s.end_sample:
                self._finish(s)

    def _backfill(self, s: RecordingSession, upto: int) -> None:
        """Pre-record / late range: take samples from the ring buffer."""
        ring = self.acquisition.ring
        got_start, data = ring.get(s.next_expected, upto)
        if got_start > s.next_expected:
            missing = got_start - s.next_expected
            s.issues.append(f"Pre-record shortened by {missing} samples (older data no longer in memory).")
            s.start_sample = got_start
            s.next_expected = got_start
        if data.shape[1]:
            rows = [data[i] for i in self.ai_rows] + [data[self.n_in + j] for j in range(len(self.ao))]
            if s.first_wall is None:
                s.first_wall = time.time() - (self.acquisition.next_index - got_start) / self.rate
            self._enqueue(s, got_start, np.vstack(rows))
            s.next_expected = got_start + data.shape[1]

    def _enqueue(self, s: RecordingSession, start: int, data: np.ndarray) -> None:
        nbytes = data.nbytes
        if self._queued_bytes + nbytes > self.byte_budget:
            s.integrity = "data_lost"
            s.gaps.append([int(start), int(data.shape[1])])
            self.dropped_samples += int(data.shape[1])
            msg = f"Disk writer is too slow: {data.shape[1]} samples at index {start} could not be saved."
            s.issues.append(msg)
            self.bus.publish("recording.data_lost", {"session": s, "message": msg})
            return
        self._queued_bytes += nbytes
        s.queued_samples += data.shape[1]
        self._q.put(("data", s, start, data))

    def _finish(self, s: RecordingSession) -> None:
        if s.status in ("finalizing", "completed", "error"):
            return
        s.status = "finalizing"
        if self._active is s:
            self._active = None
        self._q.put(("finalize", s, None, None))
        self.bus.publish("recording.stopping", s)

    # ---- writer thread --------------------------------------------------------
    def _writer_loop(self) -> None:
        pending: dict[str, RecordingSession] = {}
        while True:
            try:
                item = self._q.get(timeout=self.flush_seconds)
            except queue.Empty:
                for s in list(pending.values()):
                    self._flush(s)
                continue
            kind, s, start, data = item
            try:
                if kind == "data":
                    with self._lock:
                        self._queued_bytes -= data.nbytes
                    if s.status == "error":
                        continue
                    s._buffer.append(data)
                    s._buffered += data.shape[1]
                    pending[s.id] = s
                    if s._buffered >= self.rate * self.flush_seconds:
                        self._flush(s)
                elif kind == "finalize":
                    pending.pop(s.id, None)
                    if s.status != "error":
                        self._flush(s)
                        s.writer.finalize(self._final_props(s))
                        s.status = "completed"
                    self.bus.publish("recording.finished", s)
            except Exception as exc:
                log.exception("Recording write failed")
                s.status = "error"
                s.integrity = "write_error"
                s.issues.append(f"Write error: {exc}")
                pending.pop(s.id, None)
                try:
                    s.writer.close()
                except Exception:
                    pass
                with self._lock:
                    if self._active is s:
                        self._active = None
                self.bus.publish("recording.error", {"session": s, "message": str(exc)})

    def _flush(self, s: RecordingSession) -> None:
        if not s._buffer or s.status == "error":
            return
        data = np.hstack(s._buffer)
        s._buffer.clear()
        s._buffered = 0
        start_time = None
        if s.writer.samples == 0 and s.first_wall is not None:
            start_time = np.datetime64(int(s.first_wall * 1e6), "us")
        s.writer.write(data, start_time)

    def _final_props(self, s: RecordingSession) -> dict:
        status = "completed" if s.integrity == "ok" else f"completed_with_issues"
        return {
            "file_status": status,
            "integrity": s.integrity,
            "start_sample": s.start_sample if s.start_sample is not None else 0,
            "end_sample": s.end_sample if s.end_sample is not None else 0,
            "sample_count": s.writer.samples,
            "start_time_estimate": _dt.datetime.fromtimestamp(s.first_wall).astimezone().isoformat(
                timespec="microseconds") if s.first_wall else "",
            "markers_json": json.dumps(s.markers, ensure_ascii=False, default=str),
            "protocols_json": json.dumps(s.protocols, ensure_ascii=False, default=str),
            "gaps_json": json.dumps(s.gaps),
            "issues": "; ".join(s.issues),
            "stop_reason": s.stop_reason,
            "recording_owner": s.owner,
            "recording_mode": s.mode,
            "finalized": _dt.datetime.now().astimezone().isoformat(timespec="milliseconds"),
        }
