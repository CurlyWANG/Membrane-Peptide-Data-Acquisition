"""Streaming TDMS writer for one recording.

Schema "LDA-Studio/1" (see docs/DATA_FORMAT.md):

  root properties   file_status ("incomplete" until finalized), sample_rate,
                    start_sample, sample_count, metadata_json, protocols_json,
                    markers_json, hardware_json, sync_method, sync_status, simulated, ...
  group "Raw"       one channel per recorded input, raw DAQ volts (float64).
                    Properties: channel_id, physical_channel, role, unit (V),
                    physical_unit, scale, offset, hw_range, wf_increment, wf_start_offset
  group "Command"   one channel per analog output: the DAQ volts actually written for
                    the same sample indices, with the scaling to physical units.
  group "Calibrated" optional, physical units (scale * raw + offset).

The file is created with exclusive mode ("xb") so an existing file is never
overwritten. Every flushed segment is complete on disk, so data written before a
crash stays readable; file_status stays "incomplete" in that case.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path

import numpy as np
from nptdms import ChannelObject, GroupObject, RootObject, TdmsWriter

SCHEMA = "LDA-Studio/1"


def _clean(props: dict) -> dict:
    out = {}
    for k, v in props.items():
        if v is None:
            continue
        if isinstance(v, (bool, np.bool_)):
            out[k] = bool(v)
        elif isinstance(v, (int, np.integer)):
            out[k] = int(v)
        elif isinstance(v, (float, np.floating)):
            out[k] = float(v)
        elif isinstance(v, np.datetime64):
            out[k] = v
        else:
            out[k] = str(v)
    return out


class TdmsSessionWriter:
    def __init__(self, path: Path, root_props: dict, ai_channels: list, ao_channels: list,
                 rate: float, store_calibrated: bool = False):
        self.path = Path(path)
        self.root_props = dict(root_props)
        # Frozen copies: later edits to the live channel objects (e.g. a gain change before the
        # first flush) must not change how already-acquired samples are described.
        self.ai_channels = copy.deepcopy(ai_channels)
        self.ao_channels = copy.deepcopy(ao_channels)
        self.rate = rate
        self.store_calibrated = store_calibrated
        self._fh = None
        self._writer = None
        self._first_data = True
        self.samples = 0
        self.segments = 0

    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "xb")          # never overwrite
        self._writer = TdmsWriter(self._fh)
        props = dict(self.root_props)
        props.update(schema=SCHEMA, file_status="incomplete")
        self._writer.write_segment([RootObject(_clean(props))])
        self._sync()

    def _channel_props(self, c, group: str, start_time) -> dict:
        p = {
            "channel_id": c.id, "physical_channel": c.physical, "role": c.role,
            "physical_unit": c.unit, "scale": c.scale, "offset": c.offset, "hw_range": c.hw_range,
            "wf_increment": 1.0 / self.rate, "wf_start_offset": 0.0, "wf_samples": 1,
            "NI_ChannelName": c.name,
        }
        if group == "Calibrated":
            p["unit_string"] = c.unit
        else:
            p["unit_string"] = "V"
        if start_time is not None:
            p["wf_start_time"] = start_time
        return _clean(p)

    def write(self, data: np.ndarray, start_time=None, segments=None) -> None:
        """data rows: recorded inputs (raw V) followed by outputs (raw V)."""
        n_ai = len(self.ai_channels)
        objs = []
        first = self._first_data
        if first:
            objs.append(GroupObject("Raw", {"description": "Raw DAQ voltage, unscaled"}))
            if self.ao_channels:
                objs.append(GroupObject("Command", {"description": "Analog output as written, DAQ volts"}))
            if self.store_calibrated:
                objs.append(GroupObject("Calibrated", {"description": "scale * raw + offset"}))
        for i, c in enumerate(self.ai_channels):
            props = self._channel_props(c, "Raw", start_time) if first else {}
            objs.append(ChannelObject("Raw", c.name, np.ascontiguousarray(data[i]), props))
        for j, c in enumerate(self.ao_channels):
            props = self._channel_props(c, "Command", start_time) if first else {}
            objs.append(ChannelObject("Command", c.name, np.ascontiguousarray(data[n_ai + j]), props))
        if self.store_calibrated:
            n = data.shape[1]
            segments = segments or [(0, {})]
            for i, c in enumerate(self.ai_channels):
                props = self._channel_props(c, "Calibrated", start_time) if first else {}
                phys = np.empty(n)
                for k, (col, params) in enumerate(segments):
                    stop = segments[k + 1][0] if k + 1 < len(segments) else n
                    scale, offset = params.get(c.id, (c.scale, c.offset))
                    phys[col:stop] = data[i, col:stop] * scale + offset
                objs.append(ChannelObject("Calibrated", c.name, phys, props))
        self._writer.write_segment(objs)
        self._sync()
        self._first_data = False
        self.samples += data.shape[1]
        self.segments += 1

    def write_stage(self, rows, start_wall):
        stamps, positions, statuses, images = zip(*(row[:4] for row in rows))
        channels = [
            GroupObject("XE Stage", {"source": "Motors LCD OCR"}),
            ChannelObject("XE Stage", "Elapsed", np.asarray(stamps) - start_wall, {"unit_string": "s"}),
            ChannelObject("XE Stage", "Unix time", np.asarray(stamps), {"unit_string": "s"}),
            ChannelObject("XE Stage", "Z", np.asarray(positions), {"unit_string": "µm"}),
            ChannelObject("XE Stage", "Status", list(statuses)),
            ChannelObject("XE Stage", "Image", list(images)),
        ]
        if len(rows[0]) >= 7 or any(len(row) > 4 and "Piezo Z" in row[4] for row in rows):
            piezo = [row[4].get("Piezo Z", np.nan) for row in rows]
            channels.append(ChannelObject("XE Stage", "Piezo Z", np.asarray(piezo),
                                          {"unit_string": "µm", "source": "XE Z Scanner UI Automation"}))
        if len(rows[0]) >= 7:
            channels.append(ChannelObject("XE Stage", "Reader session", [r[5] for r in rows]))
            channels.append(ChannelObject("XE Stage", "Sequence", np.asarray([r[6] for r in rows])))
        if len(rows[0]) == 8:
            for name, field, unit in (("SICM Unix time", "source_time", "s"),
                                      ("SICM minus DAQ clock", "offset", "s"),
                                      ("Clock half delay", "half_delay", "s"),
                                      ("Target capture period", "period_ms", "ms")):
                data = np.array([getattr(r[7], field) for r in rows])
                channels.append(ChannelObject("XE Stage", name, data, {"unit_string": unit}))
        self._writer.write_segment(channels)

    def update_root(self, props: dict) -> None:
        self._writer.write_segment([RootObject(_clean(props))])
        self._sync()

    def finalize(self, props: dict) -> None:
        if self._writer is None:
            return
        try:
            self.update_root(props)
        finally:
            self.close()

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.flush()
                os.fsync(self._fh.fileno())
            except OSError:
                pass
            self._fh.close()
        self._fh = None
        self._writer = None

    def _sync(self) -> None:
        self._fh.flush()
