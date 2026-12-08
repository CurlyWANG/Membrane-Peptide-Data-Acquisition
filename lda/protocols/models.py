"""Protocol data model.

A protocol is an ordered list of segments output on one channel, in that channel's
physical units (e.g. mV for a voltage command). Quick-control panels (I–V, Step,
Cycling, Function generator) all build ordinary Protocol objects, so every protocol
runs through the same waveform generator and output engine.

Sample conventions (rate = output/acquisition rate):
  * A segment of duration d occupies N = round(d * rate) samples.
  * Hold: N samples at `level`.
  * Ramp: N samples from `start` to `end`, both endpoints included
    (sample 0 == start, sample N-1 == end).
  * Periodic segments: sample k is evaluated at t = k / rate from the segment start;
    phase is in degrees; Amplitude is PEAK (0-to-peak). Peak-to-peak = 2 × amplitude
    for sine/square/triangle/sawtooth. Pulse goes from offset to offset + amplitude.
  * After the last protocol sample the output switches to the end value
    (end behavior) on the very next sample.
"""
from __future__ import annotations

import copy
import datetime as _dt
import math
import uuid
from dataclasses import asdict, dataclass, field

# (key, label, kind, default). kinds: value | time | freq | pct | deg | int
SEGMENT_SPECS: dict[str, list[tuple[str, str, str, float]]] = {
    "hold": [("level", "Level", "value", 0.0), ("duration", "Duration", "time", 1.0)],
    "ramp": [("start", "Start", "value", -100.0), ("end", "End", "value", 100.0),
             ("duration", "Duration", "time", 2.0)],
    "sine": [("amplitude", "Amplitude (peak)", "value", 50.0), ("offset", "Offset", "value", 0.0),
             ("frequency", "Frequency", "freq", 10.0), ("phase", "Phase", "deg", 0.0),
             ("duration", "Duration", "time", 1.0)],
    "square": [("amplitude", "Amplitude (peak)", "value", 50.0), ("offset", "Offset", "value", 0.0),
               ("frequency", "Frequency", "freq", 10.0), ("duty", "Duty cycle", "pct", 50.0),
               ("phase", "Phase", "deg", 0.0), ("duration", "Duration", "time", 1.0)],
    "triangle": [("amplitude", "Amplitude (peak)", "value", 50.0), ("offset", "Offset", "value", 0.0),
                 ("frequency", "Frequency", "freq", 10.0), ("phase", "Phase", "deg", 0.0),
                 ("duration", "Duration", "time", 1.0)],
    "sawtooth": [("amplitude", "Amplitude (peak)", "value", 50.0), ("offset", "Offset", "value", 0.0),
                 ("frequency", "Frequency", "freq", 10.0), ("phase", "Phase", "deg", 0.0),
                 ("duration", "Duration", "time", 1.0)],
    "pulse": [("amplitude", "Amplitude", "value", 50.0), ("offset", "Baseline", "value", 0.0),
              ("frequency", "Frequency", "freq", 10.0), ("duty", "Duty cycle", "pct", 20.0),
              ("phase", "Phase", "deg", 0.0), ("duration", "Duration", "time", 1.0)],
    "repeat": [("span", "Repeat last N segments", "int", 1), ("count", "Total repetitions", "int", 2)],
}
SEGMENT_LABELS = {"hold": "Hold", "ramp": "Ramp", "sine": "Sine", "square": "Square",
                  "triangle": "Triangle", "sawtooth": "Sawtooth", "pulse": "Pulse", "repeat": "Repeat"}
PERIODIC = {"sine", "square", "triangle", "sawtooth", "pulse"}
END_BEHAVIORS = {"zero": "Return to zero", "previous": "Return to previous value",
                 "defined": "Return to defined value", "hold": "Hold last value"}


@dataclass
class Segment:
    type: str
    params: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.type not in SEGMENT_SPECS:
            raise ValueError(f"Unknown segment type '{self.type}'")
        for key, _label, _kind, default in SEGMENT_SPECS[self.type]:
            self.params.setdefault(key, default)

    def p(self, key: str) -> float:
        return float(self.params[key])

    @property
    def duration(self) -> float:
        return 0.0 if self.type == "repeat" else self.p("duration")

    def value_range(self) -> tuple[float, float]:
        t = self.type
        if t == "hold":
            return self.p("level"), self.p("level")
        if t == "ramp":
            return tuple(sorted((self.p("start"), self.p("end"))))
        if t == "pulse":
            return tuple(sorted((self.p("offset"), self.p("offset") + self.p("amplitude"))))
        if t in PERIODIC:
            a = abs(self.p("amplitude"))
            return self.p("offset") - a, self.p("offset") + a
        return math.inf, -math.inf

    def describe(self, unit: str = "") -> str:
        u = f" {unit}" if unit else ""
        t = self.type
        if t == "hold":
            return f"Hold {self.p('level'):g}{u} for {self.p('duration'):g} s"
        if t == "ramp":
            return f"Ramp {self.p('start'):g} → {self.p('end'):g}{u} over {self.p('duration'):g} s"
        if t == "repeat":
            return f"Repeat last {int(self.p('span'))} segment(s), {int(self.p('count'))}× total"
        extra = f", duty {self.p('duty'):g}%" if "duty" in self.params else ""
        return (f"{SEGMENT_LABELS[t]} {self.p('amplitude'):g}{u} at {self.p('frequency'):g} Hz, "
                f"offset {self.p('offset'):g}{u}{extra}, {self.p('duration'):g} s")


@dataclass
class Protocol:
    name: str = "Untitled protocol"
    kind: str = "custom"                 # custom | iv | step | cycle | function
    output_channel: str = ""             # channel id
    segments: list[Segment] = field(default_factory=list)
    record: bool = True                  # "Record with protocol"
    end_behavior: str = "zero"
    end_value: float = 0.0
    trial_type: str = "EP"
    notes: str = ""
    favorite: bool = False
    version: int = 1
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    modified: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["schema"] = "lda-protocol/1"
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Protocol":
        d = dict(d)
        d.pop("schema", None)
        segs = [Segment(s["type"], dict(s.get("params", {}))) for s in d.pop("segments", [])]
        known = {f for f in cls.__dataclass_fields__}
        p = cls(**{k: v for k, v in d.items() if k in known})
        p.segments = segs
        return p

    def copy(self) -> "Protocol":
        return copy.deepcopy(self)

    def snapshot(self) -> dict:
        d = self.to_dict()
        d["snapshot_time"] = _dt.datetime.now().astimezone().isoformat(timespec="milliseconds")
        return d

    def value_range(self) -> tuple[float, float]:
        lo, hi = math.inf, -math.inf
        for s in self.segments:
            a, b = s.value_range()
            lo, hi = min(lo, a), max(hi, b)
        return lo, hi


# ---------------------------------------------------------------------------
# Builders used by the quick-control panels
# ---------------------------------------------------------------------------
def iv_sweep(channel: str, start: float, end: float, duration: float, return_value: float,
             round_trip: bool = False, hold_at_start: float = 0.0, record: bool = True,
             trial_type: str = "IV") -> Protocol:
    segs = []
    if hold_at_start > 0:
        segs.append(Segment("hold", {"level": start, "duration": hold_at_start}))
    segs.append(Segment("ramp", {"start": start, "end": end, "duration": duration}))
    if round_trip:
        segs.append(Segment("ramp", {"start": end, "end": start, "duration": duration}))
    return Protocol(name=f"I–V {start:g} → {end:g}", kind="iv", output_channel=channel, segments=segs,
                    record=record, end_behavior="defined", end_value=return_value, trial_type=trial_type)


def step_trial(channel: str, target: float, duration: float, return_value: float, shape: str = "pulse",
               record: bool = True, trial_type: str = "EP", index: int | None = None) -> Protocol:
    if shape == "ramp":
        seg = Segment("ramp", {"start": return_value, "end": target, "duration": duration})
    else:
        seg = Segment("hold", {"level": target, "duration": duration})
    label = f"Step {target:g}" + (f" (trial {index})" if index is not None else "")
    return Protocol(name=label, kind="step", output_channel=channel, segments=[seg], record=record,
                    end_behavior="defined", end_value=return_value, trial_type=trial_type)


def cycling(channel: str, levels: list[tuple[float, float]], cycles: int, record: bool = True,
            trial_type: str = "EP", end_behavior: str = "zero", end_value: float = 0.0) -> Protocol:
    segs = [Segment("hold", {"level": v, "duration": d}) for v, d in levels]
    if cycles > 1 and segs:
        segs.append(Segment("repeat", {"span": len(levels), "count": cycles}))
    return Protocol(name=f"Cycling × {cycles}", kind="cycle", output_channel=channel, segments=segs,
                    record=record, end_behavior=end_behavior, end_value=end_value, trial_type=trial_type)


def cycle_sequence(protocol: Protocol) -> tuple[list[tuple[float, float]], int]:
    """Read a cycling table without expanding repeats or dropping Builder segments."""
    holds = protocol.segments
    count = 1
    if holds and holds[-1].type == "repeat":
        repeat = holds[-1]
        holds = holds[:-1]
        repetitions = repeat.p("count")
        if repeat.p("span") != len(holds) or not repetitions.is_integer() or repetitions < 1:
            raise ValueError("This repeat does not cover one complete cycle. Open it in Protocol Builder.")
        count = int(repetitions)
    if protocol.kind != "cycle" or not holds or any(s.type != "hold" for s in holds):
        raise ValueError("This protocol cannot be shown as a cycling table. Open it in Protocol Builder.")
    levels = [(s.p("level"), s.duration) for s in holds]
    if any(not math.isfinite(v) or not math.isfinite(d) or d < 0 for v, d in levels):
        raise ValueError("The saved levels or durations are invalid.")
    if protocol.end_behavior not in END_BEHAVIORS or not math.isfinite(protocol.end_value):
        raise ValueError("The saved end behavior or end value is invalid.")
    return levels, count


def function_wave(channel: str, shape: str, frequency: float, amplitude: float, offset: float,
                  phase: float, duty: float, duration: float, record: bool = True,
                  trial_type: str = "EP") -> Protocol:
    params = {"amplitude": amplitude, "offset": offset, "frequency": frequency, "phase": phase,
              "duration": duration}
    if shape in ("square", "pulse"):
        params["duty"] = duty
    return Protocol(name=f"{SEGMENT_LABELS[shape]} {frequency:g} Hz", kind="function",
                    output_channel=channel, segments=[Segment(shape, params)], record=record,
                    end_behavior="zero", trial_type=trial_type)


def sweep_values(start: float, end: float, increment: float, max_values: int = 10000) -> list[float]:
    """Inclusive list start..end in steps of |increment| (direction follows start→end)."""
    inc = abs(increment)
    if inc == 0:
        raise ValueError("Increment must be non-zero.")
    n = int(math.floor(abs(end - start) / inc + 1e-9)) + 1
    if n > max_values:
        raise ValueError(f"Sweep would contain {n} values (limit {max_values}).")
    sign = 1.0 if end >= start else -1.0
    return [round(start + sign * i * inc, 10) for i in range(n)]
