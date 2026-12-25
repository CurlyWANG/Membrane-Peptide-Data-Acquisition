"""TDMS reading for the Data Viewer and tests.

LDA files (root property schema == "LDA-Studio/1") are read with full
knowledge of scaling and markers. Any other TDMS file (e.g. legacy LabVIEW LDA V3
files, whose internal layout has not been confirmed yet) is opened generically:
every numeric channel is listed with scale 1 and the sample rate taken from
wf_increment if present. A dedicated legacy adapter will be added once real legacy
files have been inspected.
"""
from __future__ import annotations

import json
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from nptdms import TdmsFile

from .tdms_writer import SCHEMA


@dataclass
class ChannelRef:
    group: str
    name: str
    unit: str
    scale: float
    offset: float
    length: int
    rate: float
    props: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.group}/{self.name}"


def _gap_boundaries(gaps, start: int) -> list[tuple[int, int, int]]:
    """Index each gap by session start, exclusive stop and first stored row after it."""
    # json_prop handles invalid JSON. Discard the entire table for malformed,
    # unordered or overlapping entries: a partial correction would shift later rows.
    if not isinstance(gaps, list):
        return []
    boundaries = []
    missing = 0
    previous_stop = None
    for gap in gaps:
        if not (isinstance(gap, list) and len(gap) == 2 and all(type(v) is int for v in gap)):
            return []
        first, count = gap
        if count <= 0 or (previous_stop is not None and first < previous_stop):
            return []
        stop = first + count
        previous_stop = stop
        if stop > start:
            missing += stop - max(first, start)
            boundaries.append((first, stop, stop - start - missing))
    return boundaries


def _stored_row(sample: int, start: int, boundaries: list[tuple[int, int, int]], *,
                calibration=False, exclusive_end=False) -> int | None:
    i = bisect_right(boundaries, sample, key=lambda gap: gap[0])
    if not i:
        return max(0, sample - start) if calibration else sample - start
    first, stop, row = boundaries[i - 1]
    # A switch applies to the next stored sample. A point marker cannot.
    if sample < stop and not calibration and not (exclusive_end and sample == first):
        return None
    return row + max(0, sample - stop)


class ExportCancelled(Exception):
    """The caller asked write_csv to stop; the text written so far is incomplete."""


class NotTdmsFile(ValueError):
    """The content is no TDMS data, whatever the file name says. __cause__ holds the library's own message."""


def require_tdms(stream) -> None:
    """Raise NotTdmsFile for other content. nptdms itself opens a few stray bytes as a file without channels."""
    if stream.read(4) != b"TDSm":
        stream.seek(0)
        try:
            TdmsFile.open(stream).close()
        except ValueError as exc:
            raise NotTdmsFile("Not a TDMS file") from exc
    stream.seek(0)


class RecordingFile:
    def __init__(self, path: Path, *, stream=None):
        self.path = Path(path)
        self._f = TdmsFile.open(stream if stream is not None else str(self.path))
        self.props = dict(self._f.properties)
        self.is_lda = self.props.get("schema") == SCHEMA
        self.rate = float(self.props.get("sample_rate", 0) or 0)
        self.channels: list[ChannelRef] = []
        for g in self._f.groups():
            if self.is_lda and g.name == "XE Stage":
                continue  # Irregular timestamps, not DAQ waveform channels.
            for ch in g.channels():
                if not np.issubdtype(getattr(ch, "dtype", np.float64) or np.float64, np.number):
                    continue
                p = dict(ch.properties)
                inc = float(p.get("wf_increment", 0) or 0)
                rate = self.rate or (1.0 / inc if inc > 0 else 1.0)
                if self.is_lda and g.name in ("Raw", "Command"):
                    unit, scale, offset = p.get("physical_unit", "V"), float(p.get("scale", 1)), float(p.get("offset", 0))
                else:
                    unit, scale, offset = p.get("unit_string", ""), 1.0, 0.0
                self.channels.append(ChannelRef(g.name, ch.name, unit, scale, offset, len(ch), rate, p))
        if not self.rate and self.channels:
            self.rate = self.channels[0].rate
        # calibration_json: [[abs_sample or None, {channel_id: [scale, offset]}], ...]
        self._boundaries = _gap_boundaries(self.json_prop("gaps_json"), self.start_sample) if self.is_lda else []
        self._calib = []
        for sample, params in self.json_prop("calibration_json", []) or []:
            fs = 0 if sample is None else _stored_row(int(sample), self.start_sample, self._boundaries, calibration=True)
            self._calib.append((fs, params))

    def close(self) -> None:
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @property
    def status(self) -> str:
        return str(self.props.get("file_status", "unknown" if self.is_lda else "external"))

    @property
    def incomplete_segment(self):
        return self._f.file_status.incomplete_final_segment

    @property
    def simulated(self) -> bool:
        return bool(self.props.get("simulated", False))

    def json_prop(self, key: str, default=None):
        try:
            return json.loads(self.props.get(key, ""))
        except Exception:
            return default

    @property
    def markers(self) -> list[dict]:
        return self.json_prop("markers_json", []) or []

    @property
    def start_sample(self) -> int:
        return int(self.props.get("start_sample", 0) or 0)

    def _marker_sample(self, marker: dict) -> int | None:
        offset = marker.get("file_sample")
        sample = marker.get("sample")
        # Legacy contiguous files can disagree by one sample. Keep their
        # file-relative position, but require consistent coordinates across gaps.
        if type(offset) is int and not self._boundaries:
            return self.start_sample + offset
        if type(sample) is int:
            if offset is not None and sample - self.start_sample != offset:
                return None
            return sample
        return self.start_sample + offset if type(offset) is int else None

    def in_tail_gap(self, marker: dict, length: int) -> bool:
        """No stored rows follow the dropped block containing this marker."""
        if not self._boundaries:
            return False
        first, stop, row = self._boundaries[-1]
        sample = self._marker_sample(marker)
        return row == length and sample is not None and first <= sample < stop

    def marker_row(self, marker: dict) -> int | None:
        """Compacted plot coordinate, or None for a missing or ambiguous position."""
        sample = self._marker_sample(marker)
        if sample is None:
            return None
        return _stored_row(sample, self.start_sample, self._boundaries,
                           exclusive_end=marker.get("kind") in ("protocol_end", "protocol_aborted"))

    def session_samples(self, start: int, end: int) -> np.ndarray:
        """Invert the same gap table for a slice of stored rows, including partial CSV chunks."""
        samples = np.arange(start, end, dtype=np.int64)
        i = bisect_right(self._boundaries, start, key=lambda gap: gap[2])
        offset = self.start_sample
        if i:
            _, stop, row = self._boundaries[i - 1]
            offset = stop - row
        cursor = start
        while i < len(self._boundaries):
            _, stop, row = self._boundaries[i]
            if row >= end:
                break
            samples[cursor-start:row-start] += offset
            cursor, offset = row, stop - row
            i += 1
        samples[cursor-start:] += offset
        return samples

    def stage_points(self, axis="Z"):
        if not self.props.get("xe_stage_count"):
            return None
        group = self._f["XE Stage"]
        if axis not in group:
            return None
        return group["Elapsed"][:], group[axis][:]

    def stage_changes(self):
        """Yield measured transitions within a continuous reader session."""
        if not self.props.get("xe_stage_count"):
            return
        group = self._f["XE Stage"]
        times = group["Unix time"][:]
        sessions = group["Reader session"][:] if "Reader session" in group else [None] * len(times)
        statuses = group["Status"][:]
        for channel, axis in (("Z", "Motor Z"), ("Piezo Z", "Piezo Z")):
            if channel not in group:
                continue
            previous = session = None
            for stamp, value, reader, status in zip(times, group[channel][:], sessions, statuses):
                if reader != session:
                    previous, session = None, reader
                if not (np.isfinite(stamp) and np.isfinite(value)) or (channel == "Z" and status != "decoded"):
                    continue
                if previous is not None and previous != value:
                    yield float(stamp), axis, previous, value
                previous = value

    def channel(self, key: str) -> ChannelRef:
        for c in self.channels:
            if c.key == key:
                return c
        raise KeyError(key)

    def read(self, ref: ChannelRef, start: int = 0, end: int | None = None, physical: bool = True) -> np.ndarray:
        end = ref.length if end is None else min(end, ref.length)
        start = max(0, start)
        if end <= start:
            return np.empty(0)
        data = np.asarray(self._f[ref.group][ref.name][start:end], dtype=np.float64)
        if not physical:
            return data
        cid = ref.props.get("channel_id")
        # calibration_json converts DAQ volts. Only Raw and Command hold DAQ volts; the optional
        # Calibrated group is already in physical units and must not be scaled again.
        scaled = self.is_lda and cid and ref.group in ("Raw", "Command")
        pieces = [(fs, p[cid]) for fs, p in self._calib if cid in p] if scaled else []
        if not pieces:
            return data * ref.scale + ref.offset
        out = np.empty_like(data)
        for k, (fs, (scale, offset)) in enumerate(pieces):
            a = max(fs, start) - start
            b = (min(pieces[k + 1][0], end) if k + 1 < len(pieces) else end) - start
            if b > a:
                out[a:b] = data[a:b] * scale + offset
        first = pieces[0][0] - start
        if first > 0:                                   # before the first entry: header scale
            out[:first] = data[:first] * ref.scale + ref.offset
        return out

    def envelope(self, ref: ChannelRef, start: int, end: int, bins: int,
                 chunk: int = 2_000_000) -> tuple[np.ndarray, np.ndarray]:
        """Min/max envelope of [start, end) read in chunks. Returns (sample_index, values)."""
        end = min(end, ref.length)
        n = end - start
        if n <= 0:
            return np.empty(0), np.empty(0)
        if n <= bins * 2:
            return np.arange(start, end), self.read(ref, start, end)
        per = int(np.ceil(n / bins))
        idx_out, val_out = [], []
        pos = start
        step = max(per, (chunk // per) * per)
        while pos < end:
            seg = self.read(ref, pos, min(pos + step, end))
            if seg.size == 0:
                raise EOFError(f"Unreadable channel {ref.key} at sample {pos}")
            m = seg.size // per
            if m:
                body = seg[:m * per].reshape(m, per)
                mn, mx = body.min(axis=1), body.max(axis=1)
                v = np.empty(m * 2)
                v[0::2], v[1::2] = mn, mx
                idx_out.append(np.repeat(pos + np.arange(m) * per, 2))
                val_out.append(v)
            if seg.size % per:
                tail = seg[m * per:]
                idx_out.append(np.array([pos + m * per] * 2))
                val_out.append(np.array([tail.min(), tail.max()]))
            pos += seg.size
        return np.concatenate(idx_out), np.concatenate(val_out)

    def legacy_stream_envelope(self, ref: ChannelRef, bins: int):
        """Read raw legacy channel chunks up to the shared endpoint of a truncated file.

        Random slices can straddle a missing final chunk in npTDMS. Its sequential
        reader yields complete chunks and the actual tail without padding.
        """
        if not ref.length:
            return np.empty(0), np.empty(0)
        per = (ref.length + bins - 1) // bins
        starts = np.arange(0, ref.length, per)
        low, high = np.full(len(starts), np.inf), np.full(len(starts), -np.inf)
        pos = 0
        for block in self._f[ref.group][ref.name].data_chunks():
            values = block[:min(len(block), ref.length - pos)]
            if not len(values):
                continue
            # Split this chunk wherever it crosses an output bin boundary.
            split = np.r_[0, np.arange(per - pos % per, len(values), per, dtype=int)]
            idx = (pos + split) // per
            low[idx] = np.minimum(low[idx], np.minimum.reduceat(values, split))
            high[idx] = np.maximum(high[idx], np.maximum.reduceat(values, split))
            pos += len(values)
            if pos == ref.length:
                break
        if pos != ref.length:
            raise EOFError(f"{ref.key}: read {pos} of {ref.length} samples")
        return np.repeat(starts, 2), np.column_stack((low, high)).ravel()

    def write_csv(self, fh, refs: list[ChannelRef], start: int, end: int, chunk=500_000,
                  should_stop=None, progress=None) -> int:
        """Write time + selected channels (physical units) to an open text file. Returns rows written.

        This is the only CSV formatter. The chunk size, a number or a function asked before each chunk,
        never changes the output bytes.
        should_stop() is asked before each chunk; progress(rows, total) is called after it.
        """
        end = min([end] + [r.length for r in refs])
        rows = 0
        # Time counts from the start of monitoring. Nine digits cannot separate two samples once a
        # session has run for hours; fifteen can, and never print a rounding tail such as 0.30000000000000004.
        formats = ["%.15g"] + ["%.9g"] * len(refs)
        fh.write("time_s," + ",".join(f"{r.name} ({r.unit})" for r in refs) + "\n")
        s = start
        while s < end:
            if should_stop and should_stop():
                raise ExportCancelled()
            e = min(end, s + (chunk() if callable(chunk) else chunk))
            cols = [self.session_samples(s, e) / self.rate] + [self.read(r, s, e) for r in refs]
            np.savetxt(fh, np.column_stack(cols), delimiter=",", fmt=formats)
            rows += e - s
            if progress:
                progress(rows, end - start)
            s = e
        return rows

    def export_csv(self, path: Path, refs: list[ChannelRef], start: int, end: int,
                   chunk: int = 500_000) -> int:
        """Write time + selected channels (physical units). Returns rows written."""
        with open(path, "w", encoding="utf-8", newline="") as fh:
            return self.write_csv(fh, refs, start, end, chunk)
