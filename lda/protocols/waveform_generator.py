"""Sample-exact waveform generation, streamed in chunks.

Long protocols are never rendered in full: WaveformStream produces any requested
number of samples on demand, computing each value analytically from its sample
index, so a one-hour protocol costs no more memory than a one-second one.
"""
from __future__ import annotations

import math

import numpy as np

from .models import Protocol, Segment

MAX_EXPANDED_SEGMENTS = 200_000


def expand(segments: list[Segment]) -> list[Segment]:
    """Resolve Repeat segments into a flat list (repeats are references, not copies)."""
    out: list[Segment] = []
    for s in segments:
        if s.type != "repeat":
            out.append(s)
            continue
        span, count = int(s.p("span")), int(s.p("count"))
        if span < 1 or count < 1:
            raise ValueError("Repeat needs N ≥ 1 segments and ≥ 1 repetitions.")
        if span > len(out):
            raise ValueError(f"Repeat refers to {span} segments but only {len(out)} precede it.")
        block = out[-span:]
        for _ in range(count - 1):
            out.extend(block)
            if len(out) > MAX_EXPANDED_SEGMENTS:
                raise ValueError("Protocol expands to too many segments.")
    return out


def segment_samples(seg: Segment, rate: float) -> int:
    return int(round(seg.duration * rate))


def render_segment(seg: Segment, k: np.ndarray, n_total: int, rate: float) -> np.ndarray:
    """Values for sample indices `k` (0-based within the segment)."""
    t = seg.type
    if t == "hold":
        return np.full(k.shape, seg.p("level"))
    if t == "ramp":
        a, b = seg.p("start"), seg.p("end")
        if n_total <= 1:
            return np.full(k.shape, a)
        return a + (b - a) * (k / (n_total - 1))
    amp, off, f = seg.p("amplitude"), seg.p("offset"), seg.p("frequency")
    cyc = f * (k / rate) + seg.p("phase") / 360.0          # cycles since segment start
    frac = cyc - np.floor(cyc)
    if t == "sine":
        return off + amp * np.sin(2 * np.pi * cyc)
    if t == "square":
        duty = seg.p("duty") / 100.0
        return np.where(frac < duty, off + amp, off - amp)
    if t == "pulse":
        duty = seg.p("duty") / 100.0
        return np.where(frac < duty, off + amp, off)
    if t == "triangle":
        return off + amp * (2 / np.pi) * np.arcsin(np.sin(2 * np.pi * cyc))
    if t == "sawtooth":
        return off + amp * (2 * frac - 1)
    raise ValueError(f"Cannot render segment type '{t}'")


class WaveformStream:
    """Sequential reader over a protocol's samples."""

    def __init__(self, protocol: Protocol, rate: float):
        self.rate = float(rate)
        self.items = [(s, segment_samples(s, rate)) for s in expand(protocol.segments)]
        self.items = [(s, n) for s, n in self.items if n > 0]
        self.total = int(sum(n for _, n in self.items))
        self.position = 0
        self._seg = 0
        self._k = 0

    @property
    def remaining(self) -> int:
        return self.total - self.position

    def read(self, n: int) -> np.ndarray:
        n = min(n, self.remaining)
        out = np.empty(n)
        filled = 0
        while filled < n:
            seg, seg_n = self.items[self._seg]
            take = min(seg_n - self._k, n - filled)
            k = np.arange(self._k, self._k + take, dtype=np.float64)
            out[filled:filled + take] = render_segment(seg, k, seg_n, self.rate)
            filled += take
            self._k += take
            if self._k >= seg_n:
                self._seg += 1
                self._k = 0
        self.position += n
        return out


def total_samples(protocol: Protocol, rate: float) -> int:
    return sum(segment_samples(s, rate) for s in expand(protocol.segments))


def render(protocol: Protocol, rate: float, max_samples: int = 50_000_000) -> np.ndarray:
    """Full waveform (for tests and short protocols)."""
    ws = WaveformStream(protocol, rate)
    if ws.total > max_samples:
        raise ValueError(f"Protocol has {ws.total:,} samples; use WaveformStream for long protocols.")
    return ws.read(ws.total)


def preview(protocol: Protocol, rate: float, points: int = 2000, start_value: float | None = None,
            end_value: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Min/max envelope for display. Returns (t_seconds, values). Peaks are preserved."""
    ws = WaveformStream(protocol, rate)
    n = ws.total
    if n == 0:
        return np.array([]), np.array([])
    bins = max(1, points // 2)
    if n <= points:
        y = ws.read(n)
        t = np.arange(n) / rate
    else:
        per = math.ceil(n / bins)
        mins, maxs, ts = [], [], []
        pos = 0
        while ws.remaining > 0:
            chunk = ws.read(min(per * 256, ws.remaining))
            m = chunk.size // per
            if m:
                body = chunk[:m * per].reshape(m, per)
                mins.append(body.min(axis=1))
                maxs.append(body.max(axis=1))
                ts.append((pos + np.arange(m) * per) / rate)
            if chunk.size % per:
                tail = chunk[m * per:]
                mins.append(np.array([tail.min()]))
                maxs.append(np.array([tail.max()]))
                ts.append(np.array([(pos + m * per) / rate]))
            pos += chunk.size
        mn, mx, tt = np.concatenate(mins), np.concatenate(maxs), np.concatenate(ts)
        y = np.empty(mn.size * 2)
        y[0::2], y[1::2] = mn, mx
        t = np.repeat(tt, 2)
    if start_value is not None:
        t = np.concatenate(([-0.05 * n / rate, 0.0], t))
        y = np.concatenate(([start_value, start_value], y))
    if end_value is not None:
        tend = n / rate
        t = np.concatenate((t, [tend, tend * 1.05]))
        y = np.concatenate((y, [end_value, end_value]))
    return t, y
