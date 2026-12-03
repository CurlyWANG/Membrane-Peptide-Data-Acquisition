"""TDMS reading for the Data Viewer and tests.

LDA Studio files (root property schema == "LDA-Studio/1") are read with full
knowledge of scaling and markers. Any other TDMS file (e.g. legacy LabVIEW LDA V3
files, whose internal layout has not been confirmed yet) is opened generically:
every numeric channel is listed with scale 1 and the sample rate taken from
wf_increment if present. A dedicated legacy adapter will be added once real legacy
files have been inspected.
"""
from __future__ import annotations

import json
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


class RecordingFile:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._f = TdmsFile.open(str(self.path))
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
        self._calib = []
        for sample, params in self.json_prop("calibration_json", []) or []:
            fs = 0 if sample is None else max(0, int(sample) - self.start_sample)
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

    def stage_points(self, axis="Z"):
        if not self.props.get("xe_stage_count"):
            return None
        group = self._f["XE Stage"]
        if axis not in group:
            return None
        return group["Elapsed"][:], group[axis][:]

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
        pieces = [(fs, p[cid]) for fs, p in self._calib if cid in p] if (self.is_lda and cid) else []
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

    def export_csv(self, path: Path, refs: list[ChannelRef], start: int, end: int,
                   chunk: int = 500_000) -> int:
        """Write time + selected channels (physical units). Returns rows written."""
        end = min([end] + [r.length for r in refs])
        rows = 0
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write("time_s," + ",".join(f"{r.name} ({r.unit})" for r in refs) + "\n")
            for s in range(start, end, chunk):
                e = min(end, s + chunk)
                cols = [(np.arange(s, e) + self.start_sample) / self.rate] + [self.read(r, s, e) for r in refs]
                np.savetxt(fh, np.column_stack(cols), delimiter=",", fmt="%.9g")
                rows += e - s
        return rows
