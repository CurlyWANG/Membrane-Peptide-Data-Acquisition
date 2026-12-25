"""Whole-recording overview for quick browsing: envelopes and a vertical range without step transients.

One pass over the stored samples, bounded memory, no Qt. Nothing here changes or clips the data: the
excluded samples stay in the envelope and their extremes are reported so the plot can name them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math

import numpy as np

COMMAND_JUMP_MV = 1.0       # smallest sample-to-sample command change that counts as a step
TRANSIENT_S = 0.005         # ignored by the automatic range after each step
RANGE_MARGIN = 0.05
CHUNK = 2_000_000
MAX_IV_POINTS = 2000
MAX_STEPS = 100_000         # positions kept for the I–V plot; the range always uses every step


class ReadCancelled(Exception):
    """A newer request replaced this one."""


@dataclass
class Extreme:
    value: float
    row: int


@dataclass
class Overview:
    current: tuple[np.ndarray, np.ndarray]
    command: tuple[np.ndarray, np.ndarray] | None = None
    low: float | None = None            # exact range of the samples that count; None without finite samples
    high: float | None = None
    excluded_low: Extreme | None = None  # extremes inside the ignored windows, only when beyond low/high
    excluded_high: Extreme | None = None
    steps: list[int] = field(default_factory=list)

    def view_range(self):
        """(bottom, top) with margins, or None when there is nothing finite to show."""
        if self.low is None:
            return None
        span = self.high - self.low
        margin = span * RANGE_MARGIN if span > 0 else max(abs(self.high) * RANGE_MARGIN, 1.0)
        return self.low - margin, self.high + margin

    def off_scale(self):
        """Excluded extremes that fall outside view_range()."""
        view = self.view_range()
        if view is None:
            return []
        return [e for e, beyond in ((self.excluded_high, lambda v: v > view[1]),
                                    (self.excluded_low, lambda v: v < view[0])) if e and beyond(e.value)]


class _Envelope:
    """Same bins and values as RecordingFile.envelope, fed one aligned chunk at a time."""

    def __init__(self, length, bins):
        self.raw = length <= bins * 2
        self.per = 1 if self.raw else math.ceil(length / bins)
        self.rows, self.values = [], []

    def add(self, pos, data):
        if self.raw:
            self.rows.append(np.arange(pos, pos + len(data)))
            self.values.append(data)
            return
        starts = np.arange(0, len(data), self.per)
        values = np.empty(2 * len(starts))
        values[0::2] = np.minimum.reduceat(data, starts)
        values[1::2] = np.maximum.reduceat(data, starts)
        self.rows.append(np.repeat(pos + starts, 2))
        self.values.append(values)

    def result(self):
        if not self.rows:
            return np.empty(0), np.empty(0)
        return np.concatenate(self.rows), np.concatenate(self.values)


def _read(rec, ref, start, end):
    data = rec.read(ref, start, end)
    if len(data) != end - start:
        raise EOFError(f"Unreadable channel {ref.key} at sample {start + len(data)}")
    return data


def envelope(rec, ref, start, end, bins, *, should_stop=None, progress=None, chunk=CHUNK):
    """RecordingFile.envelope with a stop check between chunks."""
    end = min(end, ref.length)
    env = _Envelope(max(0, end - start), bins)
    step = max(env.per, chunk // env.per * env.per)
    for pos in range(start, end, step):
        if should_stop and should_stop():
            raise ReadCancelled()
        stop = min(pos + step, end)
        env.add(pos, _read(rec, ref, pos, stop))
        if progress:
            progress((stop - start) / (end - start))
    return env.result()


def _finite_extremes(values, rows=None):
    """(low value, its index, high value, its index) of the finite samples, or None."""
    if not len(values):
        return None
    low, high = int(values.argmin()), int(values.argmax())
    if not (math.isfinite(values[low]) and math.isfinite(values[high])):
        keep = np.flatnonzero(np.isfinite(values))
        if not len(keep):
            return None
        low, high = keep[values[keep].argmin()], keep[values[keep].argmax()]
    return float(values[low]), int(low), float(values[high]), int(high)


class _Range:
    def __init__(self):
        self.low = self.high = None

    def add(self, values, rows):
        """rows: first row of a contiguous slice, or an array of rows."""
        found = _finite_extremes(values)
        if found is None:
            return
        row = (lambda i: int(rows[i])) if isinstance(rows, np.ndarray) else (lambda i: rows + i)
        low, a, high, b = found
        if self.low is None or low < self.low.value:
            self.low = Extreme(low, row(a))
        if self.high is None or high > self.high.value:
            self.high = Extreme(high, row(b))


def _starts_with_step(rec, first):
    """The output was switched on at the very first stored sample, so its transient is in the file."""
    return abs(first) >= COMMAND_JUMP_MV and any(
        m.get("kind") in ("protocol_start", "output_change") and rec.marker_row(m) == 0 for m in rec.markers)


def read_overview(rec, current, command, bins, *, should_stop=None, progress=None, chunk=CHUNK):
    """Read current and command (or None) once. Raises ReadCancelled when should_stop() turns true."""
    if not rec.is_lda and rec.incomplete_segment:
        rows, values = rec.legacy_stream_envelope(current, bins)    # random access fails in a truncated file
        full = _Range()
        full.add(values, rows)
        return Overview((rows, values), low=full.low and full.low.value, high=full.high and full.high.value)
    env = _Envelope(current.length, bins)
    length = min(current.length, command.length) if command else 0
    command_env = _Envelope(command.length, bins) if command else None
    # A damaged file whose lengths differ has other bins: its command envelope is read apart.
    shared = command is not None and command.length == current.length
    window = max(1, math.ceil(TRANSIENT_S * current.rate - 1e-9))
    step = max(env.per, chunk // env.per * env.per)
    kept, excluded = _Range(), _Range()
    steps, last, masked_until = [], None, 0
    for pos in range(0, current.length, step):
        if should_stop and should_stop():
            raise ReadCancelled()
        end = min(pos + step, current.length)
        amps = _read(rec, current, pos, end)
        env.add(pos, amps)
        jumps = np.empty(0, dtype=int)
        if pos < length:
            volts = _read(rec, command, pos, min(end, length))
            if shared:
                command_env.add(pos, volts)
            if last is None:
                last = 0.0 if _starts_with_step(rec, volts[0]) else volts[0]
            jumps = np.flatnonzero(np.abs(np.diff(volts, prepend=last)) >= COMMAND_JUMP_MV)
            last = volts[-1]
        if len(jumps) or masked_until > pos:
            change = np.zeros(len(amps) + 1, dtype=np.int32)
            change[0] += masked_until > pos
            change[min(max(masked_until - pos, 0), len(amps))] -= masked_until > pos
            np.add.at(change, jumps, 1)
            np.add.at(change, np.minimum(jumps + window, len(amps)), -1)
            mask = np.cumsum(change[:-1]) > 0
            inside, outside = np.flatnonzero(mask), np.flatnonzero(~mask)
            kept.add(amps[outside], pos + outside)
            excluded.add(amps[inside], pos + inside)
            if len(jumps):
                masked_until = pos + int(jumps[-1]) + window
                steps.extend((pos + jumps[:MAX_STEPS - len(steps)]).tolist())
        else:
            kept.add(amps, pos)
        if progress:
            progress(end / current.length)
    if command is None or shared:
        command_line = command_env.result() if command_env else None
    else:
        command_line = envelope(rec, command, 0, command.length, bins, should_stop=should_stop, chunk=chunk)
    if kept.low is None:                    # every finite sample is inside an ignored window
        kept, excluded = excluded, _Range()
    out = Overview(env.result(), command_line, steps=steps)
    if kept.low is not None:
        out.low, out.high = kept.low.value, kept.high.value
        if excluded.low is not None:
            out.excluded_low = excluded.low if excluded.low.value < out.low else None
            out.excluded_high = excluded.high if excluded.high.value > out.high else None
    return out


def iv_points(rec, current, command, steps, *, should_stop=None, limit=MAX_IV_POINTS, chunk=CHUNK):
    """(mV, pA) for the I–V plot: one settled mean per command plateau, evenly spaced means along a ramp.

    This only draws. Resistance values come from lda.reports.observations.iv_estimate.
    """
    length = min(current.length, command.length)
    window = max(1, math.ceil(TRANSIENT_S * current.rate - 1e-9))
    bounds = [0, *(s for s in steps if s), length]
    if not length or len(bounds) > limit:
        return np.empty(0), np.empty(0)
    volts, amps = [], []
    for start, end in zip(bounds, bounds[1:]):
        if start or start in steps:
            start += window
        if end <= start:
            continue
        per = max(1, math.ceil((end - start) / max(1, limit * (end - start) // length)))
        step = max(per, chunk // per * per)
        v, i = [], []
        for pos in range(start, end, step):
            if should_stop and should_stop():
                raise ReadCancelled()
            stop = min(pos + step, end)
            edges = np.arange(0, stop - pos, per)
            sizes = np.diff(np.append(edges, stop - pos))
            v.append(np.add.reduceat(_read(rec, command, pos, stop), edges) / sizes)
            i.append(np.add.reduceat(_read(rec, current, pos, stop), edges) / sizes)
        v, i = np.concatenate(v), np.concatenate(i)
        good = np.isfinite(v) & np.isfinite(i)
        v, i = v[good], i[good]
        if len(v) and np.ptp(v) < COMMAND_JUMP_MV:
            v, i = v.mean(keepdims=True), i.mean(keepdims=True)
        volts.append(v)
        amps.append(i)
    return (np.concatenate(volts), np.concatenate(amps)) if volts else (np.empty(0), np.empty(0))
