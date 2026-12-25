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

import copy
import datetime as _dt
import json
import logging
import math
import queue
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from ..hardware.xe_stage import StageTrace
from ..storage.tdms_writer import TdmsSessionWriter
from .event_bus import EventBus
from .models import DataBlock

log = logging.getLogger(__name__)

NO_SAMPLES = "Acquisition stopped before the first sample was recorded."


class RecordingSeries:
    """One manual recording range partitioned into adjacent, fixed-size TDMS files."""

    def __init__(self, samples: int, count: int, first_path: Path, next_path: Callable[[], Path]):
        self.samples = samples
        self.count = count
        self.paths = [first_path]
        self._next_path = next_path
        self._lock = threading.Lock()
        self.writer_index = 0

    def index(self, offset: int) -> int:
        return min(self.count - 1, max(0, offset // self.samples))

    def path_at(self, index: int) -> Path:
        with self._lock:
            while len(self.paths) <= index:
                self.paths.append(self._next_path())
            return self.paths[index]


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
    command_missing_from: Optional[int] = None
    created: float = field(default_factory=time.time)
    calib: list = field(default_factory=list)      # [[abs_sample or None, {channel_id: [scale, offset]}], ...]
    amplifier: list = field(default_factory=list)  # [[abs_sample, amplifier settings], ...] changes after the start
    series: Optional[RecordingSeries] = None
    stage_trace: Optional[StageTrace] = None
    _buffer: list = field(default_factory=list)
    _buffered: int = 0
    _buf_start: int = 0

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
        self.stage_trace: Optional[StageTrace] = None
        self.byte_budget = byte_budget
        self.dropped_samples = 0
        self._lock = threading.RLock()
        self._active: Optional[RecordingSession] = None
        self._creating = False
        self._run_ended = False      # the acquisition run has ended: configure() clears, force_finish() sets
        self._end_reason = ""
        self._q: "queue.Queue" = queue.Queue()
        self._queued_bytes = 0
        self.flush_seconds = 0.5
        self.acquisition = None
        self.last_session: Optional[RecordingSession] = None
        self._thread = threading.Thread(target=self._writer_loop, name="TDMS writer", daemon=True)
        self._thread.start()

    def configure(self, profile, acquisition, extra_root: dict) -> None:
        # Sample indices restart at zero with every acquisition. A session left open by an ending
        # that did not call force_finish() would collect samples of the new run in the old file.
        left = self.active
        if left is not None:
            log.error("Recording %s was still open when monitoring started again; finishing it now.", left.name)
            self.force_finish("hardware error")
        with self._lock:
            self._run_ended = False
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
            if self.active or self._creating:
                raise RuntimeError("A recording is already active.")
            self._creating = True
        try:
            calib0 = [[None, {c.id: [c.scale, c.offset] for c in self.ai + self.ao}]]
            props = dict(self.extra_root)
            props.update(root_props)
            props["calibration_json"] = json.dumps(calib0)
            props.update({
                "sample_rate": self.rate, "recording_owner": owner, "recording_mode": mode,
                "metadata_json": json.dumps(metadata, ensure_ascii=False, default=str),
                "created": _dt.datetime.now().astimezone().isoformat(timespec="milliseconds"),
            })
            stage_trace = self.stage_trace
            if stage_trace:
                props["xe_stage_source"] = str(stage_trace.path)
                props["xe_stage_alignment"] = getattr(stage_trace, "alignment",
                                                      "Host wall clock relative to estimated first DAQ sample")
            # The file is created outside the lock. consume() takes the same lock for every block,
            # so a slow disk here (network share, sleeping USB drive, virus scan of the new file)
            # would otherwise hold the DAQ thread until the AO buffer runs dry.
            w = TdmsSessionWriter(path, props, self.ai, self.ao, self.rate, self.profile.store_calibrated)
            w.open()                                     # FileExistsError / OSError propagate
            s = RecordingSession(Path(path), owner, mode, w, self.rate)
            s.stage_trace = stage_trace
            s.calib = calib0
            with self._lock:
                stopped = self._run_ended
                if stopped:
                    # The run ended while the disk was busy, or before that, after the caller had
                    # checked that monitoring is on. force_finish() could not see the session yet.
                    # Close the file empty instead of publishing it.
                    s.start_sample = s.end_sample = self.acquisition.next_index if self.acquisition else 0
                    s.integrity = "incomplete"
                    s.issues.append(NO_SAMPLES)
                    s.stop_reason = self._end_reason
                    self._finish(s)
                else:
                    self._active = s
                    self.last_session = s
            if stopped:
                raise RuntimeError(f"Acquisition stopped while {s.name} was being created. "
                                   "The file contains no samples.")
        finally:
            with self._lock:
                self._creating = False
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

    def protocol_end(self, s: RecordingSession, end: int) -> None:
        """Set the end of a protocol-owned session, unless the user took it over meanwhile."""
        with self._lock:
            if s.active and s.owner == "protocol":
                s.end_sample = int(end)
        self._maybe_finish_idle(s)

    def add_calibration(self, sample: Optional[int], params: dict, amplifier: Optional[dict] = None) -> None:
        """Scale/offset change from sample index `sample` on (e.g. amplifier gain changed).

        `amplifier` is the amplifier settings from that sample on; later files of a segmented
        recording describe themselves with it.
        """
        with self._lock:
            s = self.active
            if not s:
                return
            s.calib.append([sample, {k: list(v) for k, v in params.items()}])
            if amplifier is not None:
                s.amplifier.append([sample, dict(amplifier)])
            self._q.put(("calib", s, None, None))

    def transfer_to_manual(self) -> Optional[RecordingSession]:
        with self._lock:
            s = self.active
            if s and s.owner == "protocol":
                s.owner, s.mode, s.end_sample = "manual", "continuous", None
                self.bus.publish("recording.ownership", s)
            return s

    def stop(self, reason: str = "user", *, expected: Optional[RecordingSession] = None) -> Optional[RecordingSession]:
        """End the active session at the newest acquired sample."""
        with self._lock:
            s = self.active
            if not s or (expected is not None and s is not expected):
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
            self._run_ended = True
            self._end_reason = reason
            s = self.active
            if not s:
                return
            s.stop_reason = s.stop_reason or reason
            if reason == "hardware error":
                if s.integrity == "ok":
                    s.integrity = "incomplete"
                if s.queued_samples == 0:        # writer.samples lags behind: the writer thread may be busy
                    s.issues.append(NO_SAMPLES)
            if (s.command_missing_from is None and s.next_expected is not None
                    and s.end_sample is not None and s.next_expected < s.end_sample):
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

    @contextmanager
    def attach_protocol(self, session: RecordingSession, snapshot: dict):
        """Keep the selected file open until output registration succeeds or rolls back."""
        with self._lock:
            if self.active is not session:
                raise RuntimeError("Recording ended during protocol preparation.")
            session.protocols.append(snapshot)
            try:
                yield
            except Exception:
                session.protocols[:] = [p for p in session.protocols if p["run_id"] != snapshot["run_id"]]
                raise

    # ---- data path (acquisition thread) --------------------------------------
    def consume(self, block: DataBlock) -> None:
        with self._lock:
            s = self._active
            if not s or s.status != "recording" or s.start_sample is None:
                return
            end = s.end_sample if s.end_sample is not None else math.inf
            if s.next_expected < min(block.start, end):
                self._backfill(s, int(min(block.start, end)))
                if not s.active:
                    return
            lo, hi = max(block.start, s.next_expected), min(block.end, end)
            if hi > lo:
                if block.command_missing_from is not None and block.command_missing_from < hi:
                    s.command_missing_from = max(lo, block.command_missing_from)
                    if s.integrity == "ok":
                        s.integrity = "command_missing"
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
            if s.series is not None:
                s.end_sample = start
                s.stop_reason = "writer queue full"
                self._finish(s)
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
    @property
    def writer_alive(self) -> bool:
        return self._thread.is_alive()

    @property
    def idle(self) -> bool:
        """True when every queued sample has been written and every session finalized."""
        return self._q.unfinished_tasks == 0

    def _fail(self, s: RecordingSession, exc: Exception, pending: dict) -> None:
        log.error("Recording write failed for %s: %s", s.name, exc)
        was_final = s.status == "finalizing"
        s.status = "error"
        s.integrity = "write_error"
        s.issues.append(f"Write error: {exc}")
        s.stop_reason = s.stop_reason or "write error"
        pending.pop(s.id, None)
        s._buffer.clear()
        try:
            s.writer.close()
        except Exception:
            pass
        with self._lock:
            if self._active is s:
                self._active = None
        self.bus.publish("recording.error", {"session": s, "message": f"{s.name}: {exc}"})
        if was_final:
            self.bus.publish("recording.finished", s)

    def _writer_loop(self) -> None:
        pending: dict[str, RecordingSession] = {}
        while True:                      # this thread must never die: every path is guarded
            try:
                item = self._q.get(timeout=self.flush_seconds)
            except queue.Empty:
                for s in list(pending.values()):
                    try:
                        self._flush(s)
                    except Exception as exc:
                        self._fail(s, exc, pending)
                continue
            kind, s, start, data = item
            try:
                if kind == "data":
                    with self._lock:
                        self._queued_bytes -= data.nbytes
                    if s.status == "error":
                        continue
                    if s._buffer and start != s._buf_start + s._buffered:
                        self._flush(s)
                    if not s._buffer:
                        s._buf_start = start
                    s._buffer.append(data)
                    s._buffered += data.shape[1]
                    pending[s.id] = s
                    if s._buffered >= self.rate * self.flush_seconds:
                        self._flush(s)
                elif kind == "calib":
                    if s.status != "error":
                        s.writer.update_root({"calibration_json": json.dumps(s.calib)})
                elif kind == "finalize":
                    pending.pop(s.id, None)
                    if s.status != "error":
                        self._flush(s)
                        self._finalize_file(s, s.end_sample)
                        s.status = "completed"
                    self.bus.publish("recording.finished", s)
            except Exception as exc:
                self._fail(s, exc, pending)
            finally:
                self._q.task_done()

    def _segments(self, s: RecordingSession, start: int, n: int) -> list:
        """Calibration pieces for absolute samples [start, start+n): [(column, {cid: [scale, offset]})]."""
        out = []
        for sample, params in s.calib:
            col = 0 if sample is None else sample - start
            if col <= 0:
                out = [(0, params)]
            elif col < n:
                out.append((col, params))
        return out

    def _flush(self, s: RecordingSession) -> None:
        if not s._buffer or s.status == "error":
            return
        data = np.hstack(s._buffer)
        start = s._buf_start
        s._buffer.clear()
        s._buffered = 0
        series = s.series
        if series is None:
            self._write_piece(s, start, data, s.start_sample)
            return
        col = 0
        while col < data.shape[1]:
            pos = start + col
            index = series.index(pos - s.start_sample)
            first = s.start_sample + index * series.samples
            if index != series.writer_index:
                self._finalize_file(s, s.start_sample + (series.writer_index + 1) * series.samples)
                path = series.path_at(index)
                s.writer = self._series_writer(s, path, first)
                s.writer.open()
                s.path = path
                series.writer_index = index
                self.bus.publish("recording.file_changed", path)
            n = min(data.shape[1] - col, first + series.samples - pos)
            self._write_piece(s, pos, data[:, col:col + n], first)
            col += n

    def _series_writer(self, s: RecordingSession, path: Path, first: int) -> TdmsSessionWriter:
        """Writer for the next file of a series, described by the settings in effect at its first sample.

        The file carries the whole calibration history from the moment it is created, so it converts
        correctly even if it is never finalized (crash or power loss), and its channel `scale` and
        `offset` properties are the values at its own first sample, not those of the first file.
        """
        prev = s.writer
        calib = list(s.calib)
        params = {}
        for sample, entry in calib:
            if sample is None or sample <= first:
                params = entry
        ai, ao = copy.deepcopy(prev.ai_channels), copy.deepcopy(prev.ao_channels)
        for c in ai + ao:
            if c.id in params:
                c.scale, c.offset = (float(v) for v in params[c.id])
        props = dict(prev.root_props)
        props["calibration_json"] = json.dumps(calib)
        props["created"] = _dt.datetime.now().astimezone().isoformat(timespec="milliseconds")
        amplifier = None
        for sample, entry in list(s.amplifier):
            if sample is None or sample <= first:
                amplifier = entry
        try:
            md = json.loads(props.get("metadata_json") or "{}")
            acq = md.get("acquisition")
            if isinstance(acq, dict):
                for ch in acq.get("channels", []):
                    if ch.get("id") in params:
                        ch["scale"], ch["offset"] = (float(v) for v in params[ch["id"]])
                if amplifier:
                    acq.update({k: amplifier[k] for k in ("alpha", "beta", "filter_khz", "command_mv_per_v")
                                if k in amplifier})
            if amplifier and isinstance(md.get("amplifier"), dict):
                md["amplifier"] = amplifier
            props["metadata_json"] = json.dumps(md, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            log.exception("Could not update the metadata of %s; it keeps the first file's settings", path.name)
        return TdmsSessionWriter(path, props, ai, ao, s.rate, prev.store_calibrated)

    def _write_piece(self, s, start, data, first_sample):
        start_time = None
        if s.writer.samples == 0:
            first = {"start_sample": first_sample}
            if s.first_wall is not None:
                wall = s.first_wall + (first_sample - s.start_sample) / s.rate
                start_time = np.datetime64(int(wall * 1e6), "us")
                first["start_time_estimate"] = _dt.datetime.fromtimestamp(wall).astimezone().isoformat(
                    timespec="microseconds")
            s.writer.update_root(first)
        s.writer.write(data, start_time, self._segments(s, start, data.shape[1]))

    def _finalize_file(self, s, end):
        props = self._final_props(s)
        if s.series is not None:
            series = s.series
            first = (s.start_sample or 0) + series.writer_index * series.samples
            end = first if end is None else end
            markers = []
            protocol_starts, protocol_ends = {}, {}
            for marker in list(s.markers):
                pos = marker.get("sample")
                run_id = marker.get("run_id")
                if run_id and pos is not None:
                    if marker["kind"] == "protocol_start":
                        protocol_starts[run_id] = pos
                    elif marker["kind"] in ("protocol_end", "protocol_aborted"):
                        protocol_ends[run_id] = pos
                if pos is not None and (first <= pos < end or pos == end == s.end_sample):
                    markers.append(dict(marker, file_sample=pos - first))
            wall = s.first_wall + (first - s.start_sample) / s.rate if s.first_wall is not None else None
            marked_runs = {m.get("run_id") for m in markers}
            protocols = [p for p in list(s.protocols) if p.get("run_id") in marked_runs or
                         (protocol_starts.get(p.get("run_id"), math.inf) < end
                          and protocol_ends.get(p.get("run_id"), math.inf) > first)]
            props.update(start_sample=first, end_sample=end, series_id=s.id, series_file=series.writer_index + 1,
                         protocols_json=json.dumps(protocols, ensure_ascii=False, default=str),
                         stop_reason=s.stop_reason if end == s.end_sample else "",
                         series_count=series.count, markers_json=json.dumps(markers, ensure_ascii=False),
                         start_time_estimate=_dt.datetime.fromtimestamp(wall).astimezone().isoformat(
                             timespec="microseconds") if wall is not None else "")
        if s.command_missing_from is not None and end is not None:
            first_missing = max(s.command_missing_from, props["start_sample"])
            if first_missing < end:
                if props["integrity"] == "ok":
                    props["integrity"] = "command_missing"
                detail = f"AO command missing for samples [{first_missing}, {end})."
                props.update(file_status="completed_with_issues", command_missing_start_sample=first_missing,
                             command_missing_end_sample=end, issues=(props["issues"] + " " + detail).strip())
        if s.stage_trace:
            rows = []
            error = ""
            if s.first_wall is not None and end is not None:
                start_wall = s.first_wall + (props["start_sample"] - s.start_sample) / s.rate
                end_wall = s.first_wall + (end - s.start_sample) / s.rate
                rows, error = s.stage_trace.window(start_wall, end_wall)
                if rows:
                    s.writer.write_stage(rows, start_wall)
            props["xe_stage_count"] = len(rows)
            props["xe_stage_valid_count"] = sum(row[2] == "decoded" for row in rows)
            props["xe_stage_read_error"] = error
        s.writer.finalize(props)

    def _final_props(self, s: RecordingSession) -> dict:
        # AO changes may precede begin(), and pre-record backfill can move
        # the start. Series files use their own origins in _finalize_file.
        if s.series is None and s.start_sample is not None:
            for marker in s.markers:
                if marker.get("sample") is not None:
                    marker["file_sample"] = marker["sample"] - s.start_sample
        # _finalize_file adds the missing AO interval only to files it intersects.
        integrity = "ok" if s.integrity == "command_missing" else s.integrity
        status = "completed" if integrity == "ok" else "completed_with_issues"
        return {
            "file_status": status,
            "integrity": integrity,
            "start_sample": s.start_sample if s.start_sample is not None else 0,
            "end_sample": s.end_sample if s.end_sample is not None else 0,
            "sample_count": s.writer.samples,
            "start_time_estimate": _dt.datetime.fromtimestamp(s.first_wall).astimezone().isoformat(
                timespec="microseconds") if s.first_wall else "",
            "markers_json": json.dumps(s.markers, ensure_ascii=False, default=str),
            "calibration_json": json.dumps(s.calib),
            "protocols_json": json.dumps(s.protocols, ensure_ascii=False, default=str),
            "gaps_json": json.dumps(s.gaps),
            "issues": "; ".join(s.issues),
            "stop_reason": s.stop_reason,
            "recording_owner": s.owner,
            "recording_mode": s.mode,
            "finalized": _dt.datetime.now().astimezone().isoformat(timespec="milliseconds"),
        }
