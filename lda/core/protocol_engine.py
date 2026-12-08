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
import uuid
from dataclasses import dataclass, field
from typing import Optional

from ..protocols.models import PERIODIC, Protocol
from ..protocols.waveform_generator import WaveformStream, expand
from .event_bus import EventBus
from .models import ProtocolState
from .output import OutputEngine, OutputProgram

log = logging.getLogger(__name__)
MAX_PROTOCOL_SECONDS = 24 * 3600


class ProtocolError(RuntimeError):
    pass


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
        try:
            segs = expand(protocol.segments)
        except ValueError as exc:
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
        total = sum(int(round(s.duration * rate)) for s in segs)
        if total <= 0:
            errs.append("The protocol is shorter than one sample.")
        if total / rate > MAX_PROTOCOL_SECONDS:
            errs.append("Protocols longer than 24 h are not supported.")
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
            self.recording.attach_protocol(snap)
        elif protocol.record:
            run.session = create_session(protocol, snap)      # raises -> nothing is output
            self.recording.attach_protocol(snap)

        run.program = OutputProgram(protocol.output_channel, stream, protocol.end_behavior, protocol.end_value,
                                    on_start=lambda p, r=run: self._on_start(r, p),
                                    on_end=lambda p, r=run: self._on_end(r, p))
        try:
            self.output.start_program(run.program)
        except Exception as exc:
            if run.session is not None:
                self.recording.stop("protocol could not start")
            raise ProtocolError(str(exc)) from exc
        self.run = run
        self.bus.publish("protocol.state", run)
        return run

    def stop(self, reason: str = "user") -> None:
        run = self.run
        if run and run.state.active:
            run.state = ProtocolState.STOPPING
            self.output.abort_program(reason)
            self.bus.publish("protocol.state", run)

    def fail(self, message: str, sample: int) -> None:
        run = self.run
        if run and run.state.active:
            self.output.abort_program("error")
            if run.start_sample is None or sample < run.start_sample:
                run.start_sample = run.end_sample = None
            else:
                run.end_sample = min(sample, run.end_sample) if run.end_sample is not None else sample
                self.recording.add_marker(run.end_sample, "protocol_aborted", run.protocol.name,
                                          {"run_id": run.run_id, "reason": message})
            run.state = ProtocolState.ERROR
            run.message = message
            self.finished_runs.append(run)
            self.bus.publish("protocol.state", run)

    # ---- callbacks from the output engine (acquisition thread) ------------
    def _on_start(self, run: ProtocolRun, prog: OutputProgram) -> None:
        run.start_sample, run.end_sample = prog.start_sample, prog.end_sample
        if run.session is not None:
            pre, post = int(self.pre_record_s * self.rate), int(self.post_record_s * self.rate)
            self.recording.begin(run.session, max(0, prog.start_sample - pre), prog.end_sample + post)
        self.recording.add_marker(prog.start_sample, "protocol_start", run.protocol.name, {"run_id": run.run_id})

    def _on_end(self, run: ProtocolRun, prog: OutputProgram) -> None:
        run.end_sample = prog.end_sample
        s = run.session
        if s is not None:
            # applies only while the session is still protocol-owned (checked under the recorder's lock)
            self.recording.protocol_end(s, prog.end_sample + int(self.post_record_s * self.rate))
        kind = "protocol_aborted" if prog.aborted else "protocol_end"
        self.recording.add_marker(prog.end_sample, kind, run.protocol.name,
                                  {"run_id": run.run_id, "final_value": prog.final_value})

    def on_block(self, block) -> None:
        run = self.run
        if not run or not run.state.active or run.start_sample is None:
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
