"""Measurements and timestamped evidence from calibrated LDA recordings."""
from datetime import datetime, timedelta
import math
import logging

import numpy as np

from ..analysis.resistance import step_resistance
from .language import Phrase


log = logging.getLogger(__name__)


def clock(value):
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value).astimezone()
        return datetime.fromisoformat(str(value))
    except (ValueError, OverflowError, OSError):
        return None


def ohms(gohm):
    return f"{gohm * 1000:.3g} MΩ" if abs(gohm) < 1 else f"{gohm:.3g} GΩ"


def iv_result(reason=None, **values):
    result = dict(status="failed" if reason else "ok", reason=reason, method=None,
                  resistance_ohm=None, r2=None, points=None, v_min_mv=None, v_max_mv=None,
                  delta_v_mv=None, delta_i_pa=None)
    result.update(values)
    return result


def iv_estimate(rec, command, current):
    """Return the display estimate and defer JSON construction to the guarded snapshot."""
    if not command or not command.length:
        return None, lambda: iv_result("missing command")
    if not current:
        return None, lambda: iv_result("missing current")
    if not math.isfinite(current.rate):
        return None, lambda: iv_result("unknown sample rate")
    if current.unit != "pA" or current.rate != command.rate:
        return None, lambda: iv_result("incompatible channels")
    length = min(current.length, command.length)
    begin = 0
    starts = [m for m in rec.markers if m.get("kind") == "protocol_start"]
    if len(starts) == 1:
        mark = starts[0]
        begin = rec.marker_row(mark)
        ends = [rec.marker_row(m) for m in rec.markers if m.get("kind") in ("protocol_end", "protocol_aborted")
                and m.get("run_id") == mark.get("run_id")]
        if begin is None or None in ends:
            log.warning("Skipping IV estimate for %s: protocol boundary in gap or invalid", rec.path)
            return None, lambda: iv_result("unmapped protocol boundary")
        begin = max(0, begin)
        if ends:
            length = min(length, min(ends))
    span = length - begin
    limit = float(current.props.get("hw_range", 0) or 0)
    if span < 8 or limit <= 0:
        return None, lambda: iv_result("too few samples" if span < 8 else "missing hardware range")
    # Sample short windows across the trace, bounding memory even for long manual IVs.
    width = min(256, max(1, span // 64))
    starts = np.linspace(begin, length-width, min(64, span//width), dtype=int)
    volts, amps = [], []
    for start in starts:
        end = int(start) + width
        v = rec.read(command, int(start), end)
        raw = rec.read(current, int(start), end, physical=False)
        if not (np.isfinite(v).all() and np.isfinite(raw).all()) or np.any(abs(raw) >= .999*limit):
            continue
        volts.append(float(np.median(v)))
        amps.append(float(np.median(rec.read(current, int(start), end))))
    if len(volts) >= 10:
        # Exclude endpoint switching transients. Require a monotonic, linear IV response.
        v, i = np.asarray(volts[1:-1]), np.asarray(amps[1:-1])
        dv = np.diff(v)
        if (np.isfinite(i).all() and np.ptp(v) >= 1 and len(np.unique(v)) >= 8
                and (np.all(dv >= 0) or np.all(dv <= 0)) and np.ptp(i) > 0):
            slope = np.polyfit(v, i, 1)[0]
            r2 = np.corrcoef(v, i)[0, 1] ** 2
            if slope > 0 and r2 >= .98:
                display = ohms(1 / slope), Phrase("I–V 线性拟合", "Linear I–V fit")
                return display, lambda: iv_result(
                    method="linear", resistance_ohm=float(1e9 / slope), r2=float(r2), points=len(v),
                    v_min_mv=float(v.min()), v_max_mv=float(v.max()))
    start = max(begin, length-int(1.5*current.rate))
    v = rec.read(command, start, length)
    raw = rec.read(current, start, length, physical=False)
    if np.isfinite(v).all() and np.isfinite(raw).all():
        step = step_resistance(v, rec.read(current, start, length), current.rate,
                               saturated=bool(np.any(abs(raw) >= .999*limit)))
        if step.valid and math.isfinite(step.resistance_gohm) and step.resistance_gohm > 0:
            display = ohms(step.resistance_gohm), Phrase("末阶跃估计", "Final step estimate")
            return display, lambda: iv_result(
                method="final_step", resistance_ohm=step.resistance_gohm * 1e9,
                delta_v_mv=step.delta_v, delta_i_pa=step.delta_i,
                v_min_mv=float(v.min()), v_max_mv=float(v.max()))
        return None, lambda: iv_result(step.reason or "invalid resistance")
    return None, lambda: iv_result("nonfinite samples")


def ep_threshold(rec, command, current):
    """Summarize a unipolar recorded staircase using the reference report's 1 nA criterion."""
    if current.unit != "pA" or current.rate != command.rate or not math.isfinite(current.rate) or current.rate <= 0:
        return None
    limit = float(current.props.get("hw_range", 0) or 0)
    length = min(command.length, current.length)
    if limit <= 0 or length < 3:
        return None
    levels = []
    for start in range(0, length, 250_000):
        volts = rec.read(command, start, min(length, start+250_000))
        if not len(volts) or not np.isfinite(volts).all():
            return None
        boundaries = np.flatnonzero(np.diff(volts)) + 1
        if len(levels) + len(boundaries) > 256:  # A continuous ramp is outside this criterion.
            return None
        if not levels or levels[-1][1] != volts[0]:
            levels.append((start, volts[0]))
        levels.extend((start+int(i), volts[i]) for i in boundaries)
    if len(levels) < 3 or abs(levels[0][1]) > 1:
        return None
    ends = [index for index, _ in levels[1:]] + [length]
    if abs(levels[-1][1]) <= 1:
        levels.pop()
        ends.pop()
    steps = np.diff([v for _, v in levels])
    if len(steps) < 2 or not (np.all(steps > 0) or np.all(steps < 0)):
        return None
    for (start, level), end in zip(levels, ends):
        # Measure the settled tail, bounded to 20 ms per plateau.
        size = min((end-start)//2, max(1, round(.020*current.rate)))
        if size < max(3, round(.002*current.rate)):
            return None
        raw = rec.read(current, end-size, end, physical=False)
        tail = rec.read(current, end-size, end)
        if not np.isfinite(tail).all() or not np.isfinite(raw).all() or np.any(abs(raw) >= .999*limit):
            return None
        if abs(np.median(tail)) > 1000:
            return None if start == 0 else f"{level:.3g} mV"
    return "below"


def command_channel(rec):
    return next((c for c in rec.channels if c.group == "Command" and c.unit == "mV"
                 and c.props.get("role", "Command").lower() == "command"), None)


def collect_recording(rec, item, by_role):
    facts = item.setdefault("observations", {})
    command = command_channel(rec)
    if command and command.length and item["trial"] in ("IV", "EP"):
        _, values = rec.envelope(command, 0, command.length, 64, chunk=250_000)
        finite = values[np.isfinite(values)]
        if finite.size:
            low, high = finite.min(), finite.max()
            facts["command_range"] = f"{low:.3g}…{high:.3g} mV" if low != high else f"{low:.3g} mV"
    if item["trial"] == "IV":
        result, item["iv_fit"] = iv_estimate(rec, command, by_role.get("current"))
        if result:
            facts["resistance"], method = result
            facts["method"] = method
            item["estimate"] = Phrase(f"{method.zh} · {result[0]}", f"{method.en} · {result[0]}")
    if command and item["trial"] == "EP" and by_role.get("current"):
        threshold = ep_threshold(rec, command, by_role["current"])
        if threshold:
            facts["ep_threshold"] = threshold
            if threshold != "below":
                item["estimate"] = Phrase("稳态电流越过 1 nA · "+threshold, "Steady current crossed 1 nA · "+threshold)
    if rec.props.get("protocol_name"):
        facts["protocol"] = str(rec.props["protocol_name"])
    start = clock(item["stamp"])
    telemetry = item.setdefault("telemetry", [])
    voltage = by_role.get("voltage")
    for mark in rec.markers:
        sample = mark.get("sample")
        if not isinstance(sample, int) or not math.isfinite(rec.rate) or rec.rate <= 0:
            continue
        idx = rec.marker_row(mark)
        if idx is None:
            log.warning("Skipping marker at sample %s in %s: gap or invalid position", sample, rec.path)
            continue
        if not 0 <= idx < round(item["duration"] * rec.rate):
            continue
        kind, label = mark.get("kind"), str(mark.get("label", ""))
        if kind == "event" and label == "Membrane breakdown" and voltage and voltage.unit == "mV" and idx < voltage.length:
            value = rec.read(voltage, idx, idx+1)[0]
            if np.isfinite(value):
                measured = f"{value:.3g} mV"
                facts["marked_bv"] = measured
                item["estimate"] = Phrase("标记击穿 · "+measured, "Marked breakdown · "+measured)
        types = {"cell": "Cell changed", "output_change": "Output changed", "event": label}
        mark_time = start+timedelta(seconds=(sample - rec.start_sample)/rec.rate) if start else clock(mark.get("wall_time"))
        if mark_time and kind in types and label:
            detail = mark.get("description", "") if kind == "event" else label
            telemetry.append(dict(stamp=mark_time.isoformat(), kind=types[kind],
                                  text=detail, sample=sample, event_id=mark.get("event_id")))
    for stamp, axis, old, new in rec.stage_changes():
        when = datetime.fromtimestamp(stamp, start.tzinfo) if start else datetime.fromtimestamp(stamp).astimezone()
        telemetry.append(dict(stamp=when.isoformat(), kind=axis+" changed", text=f"{old:g} → {new:g} µm"))


def link_formation_markers(pips, events):
    """Associate IVs with a preceding observed formation in the same cell and pipette."""
    changes = {"Membrane formed", "Membrane breakdown", "New pipette", "Cell changed"}
    history = []
    def add(when, pip, kind, cell="", file=None):
        when = clock(when)
        if when:
            history.append((when.timestamp(), pip, kind, cell, file))
    for e in events:
        if e["kind"] in changes or (e["kind"] == "Metadata changed" and "pipette.number" in (e["text"] or "")):
            add(e["stamp"], e["pip"], e["kind"], e.get("cell") or "")
    for p in pips:
        for f in p["files"]:
            for mark in f.get("telemetry", []):
                if mark["kind"] in changes:
                    add(mark["stamp"], p["label"], mark["kind"], mark["text"] if mark["kind"] == "Cell changed" else "")
            add(f["stamp"], p["label"], "file", f.get("initial_cell", ""), f)
    # Compare event and recording starts, then qualify a result only if the complete
    # IV interval ended before another formation, rupture or context change.
    active_pip = active_cell = ""
    formed = False
    pending = []
    for ts, pip, kind, cell, file in sorted(history, key=lambda row: (row[0], row[2] == "file")):
        reset = pip != active_pip or bool(cell and active_cell and cell != active_cell)
        if reset or kind != "file":
            for end, iv in pending:
                if end <= ts:
                    iv["observations"]["after_formation"] = True
            pending.clear()
            formed = kind == "Membrane formed"
        if pip != active_pip:
            active_cell = ""
        active_pip, active_cell = pip, cell or active_cell
        if formed and file and file["trial"] == "IV" and file.get("observations", {}).get("resistance"):
            pending.append((ts+file.get("duration", 0), file))
    for _, iv in pending:
        iv["observations"]["after_formation"] = True
