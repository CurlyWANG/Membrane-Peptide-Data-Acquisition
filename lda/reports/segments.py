"""Command-based intervals in compacted TDMS row coordinates."""
from dataclasses import dataclass
import math
import re

import numpy as np

# DAQ floating-point conversion can perturb a theoretically constant hold.
TOLERANCE_MV = 0.01
BLOCK = 1_000_000
PROTOCOL_ENDS = ("protocol_end", "protocol_aborted")


def gap_intervals(rec, gaps, n):
    """Return file-relative gaps or None if stored rows cannot be reconciled."""
    if not gaps:
        return []
    first = rec.props.get("start_sample")
    end = rec.props.get("end_sample")
    if first is None or not isinstance(gaps, list):
        return None
    intervals = []
    for gap in gaps:
        if not (isinstance(gap, list) and len(gap) == 2 and all(type(i) is int for i in gap)):
            return None
        pos, count = gap
        pos -= first
        if count <= 0 or pos < 0 or (intervals and pos < intervals[-1][1]):
            return None
        intervals.append((pos, pos + count))
    # A segmented writer stops AT the first dropped block. That final
    # gap is recorded but lies outside [start_sample, end_sample).
    if end is not None and intervals[-1][0] == end - first:
        intervals.pop()
    span = n + sum(b - a for a, b in intervals)
    if (intervals and intervals[-1][1] > span) or (end is not None and end - first != span):
        return None
    return intervals


def marker_row(mark, first, intervals):
    if intervals is None:
        return None
    pos = mark.get("file_sample")
    if first is not None and type(mark.get("sample")) is int:
        absolute_offset = mark["sample"] - first
        if pos is not None and pos != absolute_offset:
            return None
        pos = absolute_offset
    if type(pos) is not int:
        return None
    missing = 0
    for a, b in intervals:
        # An exclusive protocol end at a is still the preceding row boundary.
        if pos < a or (pos == a and mark.get("kind") in PROTOCOL_ENDS):
            break
        if pos < b:
            return None
        missing += b - a
    return pos - missing


def command_markers(rec, command, gaps, n, protocol):
    intervals = gap_intervals(rec, gaps, n)
    reliable = intervals is not None
    first = rec.props.get("start_sample") if gaps else None
    starts, bounds, changes = {}, [], {}
    channel_id = command.props.get("channel_id")
    output_by_run = {p.get("run_id"): p.get("output_channel")
                     for p in (rec.json_prop("protocols_json", []) or []) if isinstance(p, dict) and p.get("run_id")}
    for mark in rec.markers:
        kind, run_id = mark.get("kind"), mark.get("run_id")
        row = marker_row(mark, first, intervals)
        if row is None:
            if (kind in PROTOCOL_ENDS or kind == "protocol_start"
                    or (kind == "output_change" and mark.get("channel") == channel_id)):
                reliable = False
            continue
        # A valid coordinate outside this file says nothing about its holds.
        if not 0 <= row <= n:
            continue
        if protocol and run_id:
            if kind == "protocol_start":
                starts[run_id] = row
            elif kind in PROTOCOL_ENDS and starts.get(run_id, n) < row:
                bounds.append((starts.pop(run_id), row))
        if kind == "output_change" and channel_id and mark.get("channel") == channel_id:
            value = mark.get("value")
        elif kind in PROTOCOL_ENDS:
            # End markers have no channel in LDA files. Use the protocol
            # snapshot when present to exclude runs on a different output.
            output = mark.get("channel") or output_by_run.get(run_id)
            if output and output != channel_id:
                continue
            value = mark.get("final_value")
        else:
            continue
        if type(value) in (float, int):
            changes.setdefault(row, []).append(value)
    return bounds, changes, reliable and bool(channel_id)


def supports_changes(version):
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)\.(\d+))?", str(version))
    if not match:
        return False
    release = tuple(map(int, match.group(1, 2, 3)))
    if release != (4, 2, 0):
        return release > (4, 2, 0)
    return match[4] != "alpha" or int(match[5]) >= 9


@dataclass
class Run:
    start: int
    end: int
    kind: str
    low: float | None = None
    high: float | None = None

    def extend(self, other):
        self.end = other.end
        if other.low is not None:
            self.low = min(self.low, other.low)
            self.high = max(self.high, other.high)


def blocks(rec, channel, start, end):
    for pos in range(start, end, BLOCK):
        stop = min(pos + BLOCK, end)
        values = rec.read(channel, pos, stop)
        if len(values) != stop - pos:
            raise EOFError("short Command read")
        yield pos, values


def median_mv(rec, channel, run):
    if round(run.low, 3) == round(run.high, 3):
        return round(run.low, 3)
    length = run.end - run.start
    if length <= BLOCK:
        return round(float(np.median(rec.read(channel, run.start, run.end))), 3)
    # A noisy long hold may straddle rounding bins. Select both central ranks
    # by counting in bounded passes, narrowing to actual observed values.
    lo, hi = run.low, run.high
    while lo < hi:
        mid = lo / 2 + hi / 2
        if mid >= hi:
            mid = lo
        count, left, right = 0, -math.inf, math.inf
        for _, values in blocks(rec, channel, run.start, run.end):
            mask = values <= mid
            count += int(mask.sum())
            left = max(left, values.max(where=mask, initial=-math.inf))
            right = min(right, values.min(where=~mask, initial=math.inf))
        if count * 2 == length:
            return round(float(left / 2 + right / 2), 3)
        if count * 2 < length:
            lo = right
        else:
            hi = left
    return round(float(lo), 3)


def runs(rec, channel, start, end, forced):
    """Keep the first sample as the reference, even across block boundaries."""
    pending = anchor = None
    for pos, data in blocks(rec, channel, start, end):
        finite = np.isfinite(data)
        edges = np.flatnonzero(finite[1:] != finite[:-1]) + 1
        i = 0
        for stop in np.append(edges, len(data)):
            stop = int(stop)
            kind = ("sweep" if forced else "hold") if finite[i] else "unknown"
            while i < stop:
                if pending and (pending.kind != kind or
                                (kind == "hold" and not anchor - TOLERANCE_MV <= data[i] <= anchor + TOLERANCE_MV)):
                    yield pending
                    pending = None
                if not pending:
                    anchor = data[i]
                    # A fast ramp is a sequence of single-sample plateaus.
                    # Keep the last point for comparison with the next block.
                    if kind == "hold" and stop - i > 64 and abs(data[i+1] - anchor) > 2*TOLERANCE_MV:
                        j = i
                        while j + 1 < stop:
                            limit = min(j + 4096, stop - 1)
                            close = np.abs(np.diff(data[j:limit+1])) <= 2*TOLERANCE_MV
                            if close.any():
                                j += int(close.argmax())
                                break
                            j = limit
                        if j > i:
                            yield Run(pos+i, pos+j, "sweep", float(data[i:j].min()), float(data[i:j].max()))
                            i = j
                            continue
                j = stop
                if kind == "hold":
                    # Grow the search window geometrically to avoid rescanning
                    # the rest of the block at each short plateau.
                    j, width = i, 64
                    while j < stop:
                        limit = min(j + width, stop)
                        window = data[j:limit]
                        outside = (window < anchor - TOLERANCE_MV) | (window > anchor + TOLERANCE_MV)
                        if outside.any():
                            j += int(outside.argmax())
                            break
                        j, width = limit, width * 2
                piece = Run(pos+i, pos+j, kind)
                if kind != "unknown":
                    piece.low, piece.high = float(data[i:j].min()), float(data[i:j].max())
                if pending:
                    pending.extend(piece)
                else:
                    pending = piece
                i = j
    if pending:
        yield pending


def detect_protocol(parts):
    # Strip stable edge baselines only when a varying interior remains.
    # A lone step needs both levels to describe its voltage change.
    if not parts or any(p.kind == "unknown" for p in parts):
        return False
    if len(parts) == 1:
        # One hold may have peak-to-peak noise up to twice the tolerance.
        return parts[0].kind == "sweep" and parts[0].high - parts[0].low > TOLERANCE_MV
    left = int(parts[0].kind == "hold")
    right = len(parts) - int(parts[-1].kind == "hold")
    if right <= left or (right == left + 1 and parts[left].kind == "hold"):
        left, right = 0, len(parts)
    sweep = parts[left]
    for part in parts[left+1:right]:
        sweep.extend(part)
    sweep.kind = "sweep"
    parts[left:right] = [sweep]
    return True


def segment_command(rec, command, n, rate, gaps, protocol):
    parts, bounds = [], []
    check = command and supports_changes(rec.props.get("app_version"))
    if not command:
        if n:
            parts.append(Run(0, n, "unknown"))
    else:
        bounds, changes, reliable = command_markers(rec, command, gaps, n, protocol)
        minimum = max(2, .020 * (rate or 0))
        pos = 0
        for a, b in sorted(bounds) + [(n, n)]:
            if a < pos:  # Conflicting protocol markers must never create overlapping rows.
                continue
            for run in runs(rec, command, pos, min(a, command.length), False):
                if run.kind == "hold" and run.end - run.start < minimum:
                    run.kind = "sweep"
                if run.kind == "sweep" and parts and parts[-1].kind == "sweep" and parts[-1].start >= pos:
                    parts[-1].extend(run)
                    continue
                parts.append(run)
            if b > a:
                parts.extend(runs(rec, command, a, min(b, command.length), True))
            pos = b
        if command.length < n:
            parts.append(Run(command.length, n, "unknown"))
    source = "markers" if bounds else None
    if protocol and not bounds and detect_protocol(parts):
        source = "detected"
    # A protocol boundary or the end of a short command channel may
    # split a single missing region. Keep it as one unknown interval.
    combined = []
    for run in parts:
        if combined and run.kind == combined[-1].kind == "unknown":
            combined[-1].extend(run)
        else:
            combined.append(run)
    segments = []
    for index, run in enumerate(combined):
        mv = agree = None
        if run.kind == "hold":
            mv = median_mv(rec, command, run)
            if check and index:
                agree = any(mv - TOLERANCE_MV <= value <= mv + TOLERANCE_MV for row in range(run.start-2, run.start+3)
                            for value in changes.get(row, []))
                if not agree and not reliable:
                    agree = None
        segments.append(dict(index=index, start_sample=run.start, end_sample=run.end, kind=run.kind,
                             command_mv=mv, min_mv=run.low if run.kind == "sweep" else None,
                             max_mv=run.high if run.kind == "sweep" else None,
                             duration_s=(run.end-run.start)/rate if rate else None,
                             basis="command" if command else "none", markers_agree=agree))
    finite = [p for p in parts if p.low is not None]
    span = [min(p.low for p in finite), max(p.high for p in finite)] if finite else None
    if command and command.length > n:
        # Range describes the entire command even when Raw ended earlier.
        for _, values in blocks(rec, command, n, command.length):
            values = values[np.isfinite(values)]
            if values.size:
                lo, hi = float(values.min()), float(values.max())
                span = [min(span[0], lo), max(span[1], hi)] if span else [lo, hi]
    return dict(segments=segments, command_range_mv=span, protocol_bounds=source)
