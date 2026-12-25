"""What the Data page viewer reads from a recording. Runs on the viewer's worker thread, never on the GUI thread."""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from ...reports.observations import command_channel
from ...storage.tdms_reader import ChannelRef, RecordingFile, require_tdms
from ...storage.trace_overview import Overview, envelope, iv_points, read_overview
from ..panels.recording_files import FileSummary, summarize

STAGE_AXES = (("Z", "Motor Z"), ("Piezo Z", "Piezo Z"))


@dataclass
class RecordingView:
    """One opened recording. `file` is closed again: only its header, channel list and markers may be used."""
    file: RecordingFile
    summary: FileSummary
    signature: tuple                            # (modified, size) at the time of reading
    current: ChannelRef | None = None           # recognised in LDA files only
    command: ChannelRef | None = None
    measured: ChannelRef | None = None
    main: ChannelRef | None = None              # drawn in the main plot; `current` when there is one
    overview: Overview | None = None            # of main
    whole: dict = field(default_factory=dict)   # channel key -> (seconds, values) over the full length
    whole_only: bool = False                    # a truncated legacy file cannot be read at random positions
    stages: dict = field(default_factory=dict)  # "Motor Z" -> (seconds, µm)
    iv: tuple | None = None                     # (mV, pA), IV recordings only

    @property
    def has_strip(self):
        """Whether the command is drawn below the current; the measured voltage is drawn with it."""
        return self.command is not None and self.main is self.current

    @property
    def seconds(self):
        """Length of the current trace; of the longest channel in a file without a known current."""
        refs = [self.current] if self.current else self.file.channels
        return max((ref.length / ref.rate for ref in refs), default=0.0)


def pick_channels(rec):
    """(current, command, measured voltage) of an LDA file, by role as in the report; None where unknown."""
    if not rec.is_lda:
        return None, None, None
    raw = {str(c.props.get("role") or c.name).lower(): c for c in rec.channels if c.group == "Raw" and c.length}
    command = command_channel(rec)
    current = raw.get("current") or next((c for c in raw.values() if c.unit == "pA"), None)
    return current, command if command and command.length else None, raw.get("voltage")


def _whole(rec, ref, bins, stop, whole_only):
    if whole_only:
        rows, values = rec.legacy_stream_envelope(ref, bins)
    else:
        rows, values = envelope(rec, ref, 0, ref.length, bins, should_stop=stop)
    return rows / ref.rate, values


def load_recording(path, bins, main_key, names, measured, *, should_stop, progress) -> RecordingView:
    """Open path and read everything the first drawing needs.

    names: extra channels ticked for display. measured: also read the measured voltage. main_key: the main channel of a file without a known current.
    """
    stat = path.stat()
    with path.open("rb") as stream:
        require_tdms(stream)
    with RecordingFile(path) as rec:
        summary = summarize(path, stat.st_size, stat.st_mtime, rec)
        view = RecordingView(rec, summary, (stat.st_mtime, stat.st_size))
        if view.seconds and not rec.is_lda:
            view.summary = replace(summary, duration=view.seconds)
        view.whole_only = not rec.is_lda and bool(rec.incomplete_segment)
        view.current, view.command, view.measured = pick_channels(rec)
        filled = [c for c in rec.channels if c.length]
        view.main = view.current or next((c for c in filled if c.key == main_key), None) \
            or next((c for c in filled if c.name in names), None) or next(iter(filled), None)
        for axis, name in STAGE_AXES:
            points = rec.stage_points(axis)
            if points is not None:
                view.stages[name] = points
        if view.main is None:
            return view
        command = view.command if view.main is view.current else None
        view.overview = found = read_overview(rec, view.main, command, bins, should_stop=should_stop, progress=progress)
        view.whole[view.main.key] = found.current[0] / view.main.rate, found.current[1]
        if command is not None:
            view.whole[command.key] = found.command[0] / command.rate, found.command[1]
        for ref in filled:
            ticked = measured if ref is view.measured else ref.name in names
            if ticked and ref.key not in view.whole:
                view.whole[ref.key] = _whole(rec, ref, bins, should_stop, view.whole_only)
        if command is not None and summary.trial == "IV" and not summary.short \
                and "incomplete" not in (summary.status, summary.integrity):
            points = iv_points(rec, view.main, command, found.steps, should_stop=should_stop)
            view.iv = points if len(points[0]) else None
    return view


def read_range(path, refs, x0, x1, bins, *, should_stop, progress=None):
    """{channel key: (seconds, values)} for the visible seconds."""
    curves = {}
    with RecordingFile(path) as rec:
        for ref in refs:
            start, end = max(0, int(x0 * ref.rate)), min(ref.length, int(x1 * ref.rate) + 2)
            rows, values = envelope(rec, ref, start, end, bins, should_stop=should_stop)
            curves[ref.key] = rows / ref.rate, values
    return curves


def read_whole(path, refs, bins, whole_only, *, should_stop, progress=None):
    with RecordingFile(path) as rec:
        return {ref.key: _whole(rec, ref, bins, should_stop, whole_only) for ref in refs}


def value_at(curve, seconds, step):
    """(low, high) drawn at a time, or None. Equal when the curve holds single samples there."""
    x, y = curve
    if not len(x) or not x[0] - step / 2 <= seconds:
        return None
    if len(x) > 1 and x[0] == x[1]:                 # min/max pairs, one per bin
        bin_width = x[2] - x[0] if len(x) > 2 else step
        i = (int(np.searchsorted(x, seconds, "right")) - 1) // 2 * 2
        if i < 0 or seconds > x[i] + bin_width:
            return None
        low, high = y[i], y[i + 1]
    else:
        i = int(np.searchsorted(x, seconds))
        if i == len(x) or i and seconds - x[i - 1] <= x[i] - seconds:
            i -= 1
        if abs(x[i] - seconds) > step:
            return None
        low = high = y[i]
    return (float(low), float(high)) if np.isfinite(low) and np.isfinite(high) else None
