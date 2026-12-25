"""Protocol Engine.

Runs one protocol at a time through the Output Engine and links it to recording:

    manual recording | record with protocol | behaviour
    -----------------+----------------------+-------------------------------------------
    off              | off                  | output only
    off              | on                   | new protocol-owned file, exact sample range
    on               | off                  | manual file continues, start/end markers
    on               | on                   | manual file continues, start/end markers

"Record with protocol" never changes the output waveform or its timing.
Waveforms are hardware-timed: samples are streamed into the AO buffer, never
produced with sleep()/timers.
"""
from __future__ import annotations

import collections
import logging
import math
import threading
import uuid
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Optional

from ..protocols.models import PERIODIC, SEGMENT_SPECS, Protocol
from ..protocols.waveform_generator import WaveformStream, expand
from .event_bus import EventBus
from .models import ProtocolState
from .output import SAFE_PENDING, OutputEngine, OutputProgram

log = logging.getLogger(__name__)
MAX_PROTOCOL_SECONDS = 24 * 3600


class ProtocolError(RuntimeError):
    pass


def _numeric_errors(protocol: Protocol) -> list[str]:
    """Name every value that is not a finite int or float.

    JSON accepts NaN and Infinity, so a damaged or hand-edited protocol file can contain them.
    NaN passes every range comparison and would only fail in the output stream, which ends monitoring.
    Text and true/false are refused even where float() would convert them, such as "10".
    """
    values = [(f"Segment {i}: {label}", segment.params.get(key))
              for i, segment in enumerate(protocol.segments, 1)
              for key, label, _kind, _default in SEGMENT_SPECS[segment.type]]
    errs = []
    for name, value in [*values, ("End value", protocol.end_value)]:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errs.append(f"{name} must be a number.")
            continue
        try:
            finite = math.isfinite(value)
        except OverflowError:                 # an integer beyond the range of float
            finite = False
        if not finite:
            errs.append(f"{name} must be a finite number.")
    return errs


@dataclass
class ProtocolRun:
    protocol: Protocol
    snapshot: dict
    rate: float
    total: int
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    state: ProtocolState = ProtocolState.PREPARING
    start_sample: Optional[int] = None
    end_sample: Optional[int] = None
    session: object = None               # protocol-owned RecordingSession
    marked_session: object = None        # manual session that receives markers
    program: Optional[OutputProgram] = None
    message: str = ""

    @property
    def duration(self) -> float:
        return self.total / self.rate

    def elapsed(self, current_sample: int) -> float:
        if self.start_sample is None:
            return 0.0
        end = self.end_sample if self.end_sample is not None else self.start_sample + self.total
        return max(0.0, min(current_sample, end) - self.start_sample) / self.rate

    @property
    def recording_name(self) -> str:
        s = self.session or self.marked_session
        return s.name if s else ""


class ProtocolEngine:
    def __init__(self, bus: EventBus, output: OutputEngine, recording):
        self._lock = threading.RLock()
        self._starting = threading.Lock()
        self.bus = bus
        self.output = output
        self.recording = recording
        self.run: Optional[ProtocolRun] = None
        self.pre_record_s = 0.0
        self.post_record_s = 0.0
        self.finished_runs: collections.deque = collections.deque()

    def configure(self, profile) -> None:
        self.profile = profile
        self.rate = float(profile.sample_rate)

    @property
    def active(self) -> bool:
        return bool(self.run and self.run.state.active)

    # ------------------------------------------------------------------
    def validate(self, protocol: Protocol, monitoring: bool, disk_free: Optional[int] = None) -> list[str]:
        errs = []
        if not monitoring:
            errs.append("Start monitoring first; protocols run on the live hardware stream.")
        if self.output.safety_pending:
            errs.append(SAFE_PENDING)
        if not self.output.armed:
            errs.append("Output is not armed.")
        if self.active:
            errs.append("Another protocol is running.")
        ch = self.output.channel(protocol.output_channel)
        if ch is None:
            errs.append("Choose a configured output channel.")
        if not protocol.segments:
            errs.append("The protocol has no segments.")
            return errs
        number_errs = _numeric_errors(protocol)
        if number_errs:
            return errs + number_errs     # expand() and the checks below need finite numbers
        try:
            segs = expand(protocol.segments)
        except (ValueError, OverflowError) as exc:
            errs.append(str(exc))
            return errs
        rate = getattr(self, "rate", 0) or 1.0
        for i, s in enumerate(protocol.segments, 1):
            if s.type == "repeat":
                continue
            if not (s.duration >= 0 and math.isfinite(s.duration)):
                errs.append(f"Segment {i}: duration must be ≥ 0.")
            if s.type in PERIODIC:
                f = s.p("frequency")
                if not (0 < f < rate / 2):
                    errs.append(f"Segment {i}: frequency must be between 0 and {rate / 2:g} Hz (Nyquist).")
                if "duty" in s.params and not (0 <= s.p("duty") <= 100):
                    errs.append(f"Segment {i}: duty cycle must be 0–100 %.")
        # Checked per segment first: a huge duration times the rate overflows.
        too_long = any(s.duration > MAX_PROTOCOL_SECONDS for s in segs)
        total = 0 if too_long else sum(int(round(max(0.0, s.duration) * rate)) for s in segs)
        if too_long or total / rate > MAX_PROTOCOL_SECONDS:
            errs.append("Protocols longer than 24 h are not supported.")
        elif total <= 0:
            errs.append("The protocol is shorter than one sample.")
        if ch is not None:
            lo, hi = protocol.value_range()
            if lo < ch.out_min or hi > ch.out_max:
                errs.append(f"Waveform spans {lo:g} … {hi:g} {ch.unit}, outside the limits of {ch.name} "
                            f"({ch.out_min:g} … {ch.out_max:g} {ch.unit}).")
            if protocol.end_behavior == "defined" and not (ch.out_min <= protocol.end_value <= ch.out_max):
                errs.append(f"End value {protocol.end_value:g} {ch.unit} is outside the output limits.")
        if protocol.record and disk_free is not None and total > 0:
            n_rows = len([c for c in self.profile.inputs() if c.record]) + len(self.profile.outputs())
            need = int(n_rows * 8 * (total + (self.pre_record_s + self.post_record_s) * rate) * 1.1) + 200_000_000
            if disk_free < need:
                errs.append(f"Not enough disk space to record this protocol (needs about {need / 1e9:.1f} GB).")
        return errs

    # ------------------------------------------------------------------
    def start(self, protocol: Protocol, monitoring: bool, disk_free: Optional[int], create_session) -> ProtocolRun:
        """create_session(protocol, snapshot) -> RecordingSession; must raise on failure."""
        # File creation may block. Serialize starts without blocking safety requests.
        with self._starting:
            return self._start(protocol, monitoring, disk_free, create_session)

    def _start(self, protocol, monitoring, disk_free, create_session):
        epoch = self.output.epoch
        errs = self.validate(protocol, monitoring, disk_free)
        if errs:
            raise ProtocolError("\n".join(errs))
        stream = WaveformStream(protocol, self.rate)
        snap = protocol.snapshot()
        run = ProtocolRun(protocol=protocol.copy(), snapshot=snap, rate=self.rate, total=stream.total)
        snap.update(run_id=run.run_id, sample_rate=self.rate, total_samples=stream.total)

        manual = self.recording.active
        if manual is not None:
            run.marked_session = manual
        elif protocol.record:
            run.session = create_session(protocol, snap)      # raises -> nothing is output

        run.program = OutputProgram(protocol.output_channel, stream, protocol.end_behavior, protocol.end_value,
                                    run_id=run.run_id,
                                    on_start=lambda p, r=run: self._on_start(r, p),
                                    on_end=lambda p, r=run: self._on_end(r, p))
        session = run.session or run.marked_session
        try:
            # Match recording.data_lost: recorder -> protocol -> output.
            # Only registration runs here, never file creation or driver I/O.
            binding = self.recording.attach_protocol(session, snap) if session is not None else nullcontext()
            with binding, self._lock:
                if self.active:
                    raise ProtocolError("Another protocol is running.")
                self.output.start_program(run.program, epoch=epoch)
                self.run = run
        except Exception as exc:
            if run.session is not None:
                self.recording.stop("protocol could not start", expected=run.session)
            raise ProtocolError(str(exc)) from exc
        self.bus.publish("protocol.state", run)
        return run

    def stop(self, reason: str = "user", *, run_id=None) -> None:
        with self._lock:
            run = self.run
            if not run or not run.state.active or (run_id is not None and run.run_id != run_id):
                return
            if not self.output.abort_program(reason, run.run_id):
                return
            run.state = ProtocolState.STOPPING
        self.bus.publish("protocol.state", run)

    def safety_stop(self, reason: str) -> None:
        # Latch stop and revoke permission together, before touching the recorder.
        run_id = self.output.disarm(reason)
        with self._lock:
            run = self.run
            if not run or run.run_id != run_id or not run.state.active:
                return
            run.state = ProtocolState.STOPPING
        self.bus.publish("protocol.state", run)

    def fail(self, message: str, sample: int) -> None:
        with self._lock:
            run = self.run
            if not run or not run.state.active:
                return
            self.output.abort_program("error", run.run_id)
            if run.start_sample is None or sample < run.start_sample:
                run.start_sample = run.end_sample = None
            else:
                run.end_sample = min(sample, run.end_sample) if run.end_sample is not None else sample
            run.state = ProtocolState.ERROR
            run.message = message
            self.finished_runs.append(run)
        if run.end_sample is not None:
            self.recording.add_marker(run.end_sample, "protocol_aborted", run.protocol.name,
                                      {"run_id": run.run_id, "reason": message})
        self.bus.publish("protocol.state", run)

    def monitoring_stopped(self, reason):
        with self._lock:
            run = self.run
            if not run or not run.state.active:
                return
            run.state = ProtocolState.ABORTED
            run.message = reason
        self.bus.publish("protocol.state", run)

    # ---- callbacks from the output engine (acquisition thread) ------------
    def _on_start(self, run: ProtocolRun, prog: OutputProgram) -> None:
        with self._lock:
            if self.run is not run or prog.run_id != run.run_id or not run.state.active:
                return
            run.start_sample, run.end_sample = prog.start_sample, prog.end_sample
        if run.session is not None:
            pre, post = int(self.pre_record_s * self.rate), int(self.post_record_s * self.rate)
            # False means the recorder already closed this session (stop or fault); nothing to begin.
            self.recording.begin(run.session, max(0, prog.start_sample - pre), prog.end_sample + post)
        self.recording.add_marker(prog.start_sample, "protocol_start", run.protocol.name, {"run_id": run.run_id})

    def _on_end(self, run: ProtocolRun, prog: OutputProgram) -> None:
        with self._lock:
            if self.run is not run or prog.run_id != run.run_id or not run.state.active:
                return
            run.end_sample = prog.end_sample
        # protocol_end may finalize a zero-length owned file immediately.
        kind = "protocol_aborted" if prog.aborted else "protocol_end"
        self.recording.add_marker(prog.end_sample, kind, run.protocol.name,
                                  {"run_id": run.run_id, "final_value": prog.final_value})
        s = run.session
        if s is not None:
            # applies only while the session is still protocol-owned (checked under the recorder's lock)
            self.recording.protocol_end(s, prog.end_sample + int(self.post_record_s * self.rate))

    def on_block(self, block) -> None:
        with self._lock:
            run = self.run
            if not run or not run.state.active or run.start_sample is None or run.program.run_id != run.run_id:
                return
            if run.state == ProtocolState.PREPARING and block.end > run.start_sample:
                run.state = ProtocolState.RUNNING
                self.bus.publish("protocol.state", run)
            prog = run.program
            if prog.finished and block.end >= run.end_sample:
                run.state = ProtocolState.ABORTED if prog.aborted else ProtocolState.COMPLETED
                if prog.aborted:
                    run.message = f"Stopped ({prog.abort_reason})"
                self.finished_runs.append(run)
                self.bus.publish("protocol.state", run)
