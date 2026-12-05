"""Generate a standalone HTML overview from the files already saved by LDA."""
from __future__ import annotations

import json
import math
import os
import sqlite3
import struct
import tempfile
from base64 import b64encode
from hashlib import sha256
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import numpy as np

from ..analysis.resistance import step_resistance
from ..storage.tdms_reader import RecordingFile
from ..storage.file_notes import apply_file_note
from ..storage.report_files import REPORTS, archive_legacy, journal_dir, journal_paths
from .language import Phrase, h, ui
from .layout import render_page


def link(path, output, label=None):
    path = Path(path)
    label = h(path.name if label is None else label)
    if not path.is_file():
        return f'<span class="missing">{label}{ui("（文件缺失）", " (missing file)")}</span>'
    try:
        rel = Path(os.path.relpath(path, output.parent)).as_posix()
        url = quote(rel, safe="/")
    except ValueError:  # Windows paths on different drives
        url = path.resolve().as_uri()
    return f'<a href="{h(url)}">{label}</a>'


def read_object(path, issues):
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(obj, dict):
            return obj
        raise ValueError("expected a JSON object")
    except (OSError, ValueError) as exc:
        issues.append(f"{path.parent.name}/{path.name} · {exc}")
        return {}


def log_entries(path, issues):
    if not path.exists():
        return
    try:
        with path.open("rb") as stream:
            for number, line in enumerate(stream, 1):
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError()
                    yield row
                except (ValueError, UnicodeError):
                    issues.append(Phrase(f"{path.parent.name}/{path.name} 第 {number} 行无法读取",
                                         f"{path.parent.name}/{path.name} · Could not read line {number}"))
    except (OSError, UnicodeError) as exc:
        issues.append(f"{path.name} · {exc}")


def stable_id(key):
    return sha256(key.encode("utf-8")).hexdigest()[:18]


def waveform(rec, channels):
    """Stack voltage and current envelopes with the fixed 1.0 colors."""
    paths, descriptions = [], []
    for lane, ch in enumerate(channels):
        x, y = rec.envelope(ch, 0, ch.length, 160, chunk=250_000)
        if not len(y) or not np.isfinite(y).any():
            continue
        if len(x) > 1 and x[0] == x[1]:
            x, low, high = x[::2], y[::2], y[1::2]
        else:
            low = high = y
        valid = np.isfinite(low) & np.isfinite(high)
        if not valid.any():
            continue
        lo, hi = float(low[valid].min()), float(high[valid].max())
        color = "#1F5FC8" if str(ch.props.get("role") or ch.name).lower() == "voltage" else "#8E35CF"
        band = 48 / len(channels)
        def point(i, value):
            level = (value-lo)/(hi-lo) if hi > lo else 0.5
            return f"{1+198*x[i]/max(1,x[-1]):.1f},{(lane+1)*band-3-(band-6)*level:.1f}"
        for first, end in np.flatnonzero(np.diff(np.r_[False, valid, False])).reshape(-1, 2):
            upper = [point(i, high[i]) for i in range(first, end)]
            lower = [point(i, low[i]) for i in reversed(range(first, end))]
            if len(upper) == 1 and upper == lower:
                px, py = upper[0].split(",")
                paths.append(f'<circle cx="{px}" cy="{py}" r="0.8" fill="{color}"/>')
            else:
                pts = " ".join(upper + lower)
                paths.append(f'<polygon points="{pts}" stroke="{color}" fill="{color}" fill-opacity=".28" stroke-width=".8" stroke-linejoin="round"/>')
        descriptions.append(f"{ch.name} {lo:.3g} – {hi:.3g} {ch.unit}")
    if not paths:
        return "", []
    label = h(" · ".join(descriptions))
    return (f'<svg class="spark" viewBox="0 0 200 48" preserveAspectRatio="none" role="img" aria-label="{label}">'
            f'<title>{label}</title>{"".join(paths)}</svg>'), descriptions


def measured_result(rec, trial, by_role):
    if trial == "EP":
        voltage = by_role.get("voltage")
        if voltage and voltage.unit == "mV":
            for mark in rec.markers:
                if mark.get("kind") != "event" or mark.get("label") != "Membrane breakdown":
                    continue
                sample = mark.get("sample")
                if isinstance(sample, int) and 0 <= sample - rec.start_sample < voltage.length:
                    idx = sample - rec.start_sample
                    value = rec.read(voltage, idx, idx+1)[0]
                    if np.isfinite(value):
                        return Phrase(f"现场标记击穿 · {value:.3g} mV", f"Marked breakdown · {value:.3g} mV")
    if trial == "IV":
        current = by_role.get("current")
        command = next((c for c in rec.channels if c.group == "Command" and c.unit == "mV"), None)
        if current and current.unit == "pA" and command and current.rate == command.rate:
            end = min(current.length, command.length)
            start = max(0, end-int(1.5*current.rate))
            v = rec.read(command, start, end)
            raw = rec.read(current, start, end, physical=False)
            limit = float(current.props.get("hw_range", 0) or 0)
            if limit and len(v) and np.isfinite(v).all() and np.isfinite(raw).all():
                result = step_resistance(v, rec.read(current, start, end), current.rate,
                                         saturated=bool(np.any(np.abs(raw) >= 0.999*limit)))
                if result.valid and np.isfinite(result.resistance_gohm):
                    return Phrase(f"末阶跃电阻估计 · {result.resistance_gohm:.3g} GΩ",
                                  f"Final step resistance estimate · {result.resistance_gohm:.3g} GΩ")
    return ""


def recording(path, output, root, indices, issues, note):
    origin = Path(os.path.relpath(path, root)).as_posix()
    item = dict(id="f-"+stable_id(origin), origin=origin, filename=path.name, link=link(path, output),
                note=note, trial="", stamp="", meta=[], spark="", cells=set(), lipid="", sim=None, metrics=[], estimate="")
    try:
        with RecordingFile(path) as rec:
            if not rec.channels and not rec.is_lda:
                raise ValueError("No readable numeric TDMS channels")
            md = rec.json_prop("metadata_json", {}) or {}
            media = md.get("media") or {}
            if media.get("index"):
                indices.add((path.parent / media["index"]).resolve())
            if media.get("cell"):
                item["cells"].add(str(media["cell"]))
            item["cells"].update(str(m["label"]) for m in rec.markers if m.get("kind")=="cell" and m.get("label"))
            item.update(lipid=(md.get("lipid") or {}).get("type", ""), sim=rec.simulated if rec.is_lda else None,
                        trial=str(rec.props.get("trial_type") or ""), stamp=str(rec.props.get("start_time_estimate") or ""))
            channels = [c for c in rec.channels if c.group=="Raw" and c.length and c.rate>0]
            if not rec.is_lda:
                channels = [c for c in rec.channels if c.length and c.rate>0]
            duration = max((c.length/c.rate for c in channels), default=0)
            item["duration"] = duration
            item["meta"] = [f"{duration:.3g} s", f"{path.stat().st_size/1e6:.3g} MB"]
            if rec.rate:
                item["meta"].append(f"{rec.rate/1000:g} kHz")
            if rec.props.get("trial_label"):
                item["meta"].append(str(rec.props["trial_label"]))
            integrity = str(rec.props.get("integrity", ""))
            if rec.status in ("completed", "external") and integrity in ("ok", ""):
                by_role = {str(c.props.get("role") or c.name).lower(): c for c in channels}
                selected = [by_role[k] for k in ("voltage", "current") if k in by_role] or channels[:2]
                item["spark"], item["metrics"] = waveform(rec, selected)
                item["estimate"] = measured_result(rec, item["trial"], by_role)
            else:
                issues.append(f"{path.name} · {rec.status} {integrity} {rec.props.get('issues', '')}".strip())
                item["meta"].append(rec.status)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, IndexError, EOFError, struct.error) as exc:
        issues.append(Phrase(f"{path.name} · 无法读取录制 · {exc}",
                             f"{path.name} · Could not read recording · {exc}"))
        item["meta"].append(Phrase("无法读取录制", "Could not read recording"))
    return item


def table(heads, rows):
    if not rows:
        return ""
    return ('<div class="scroll"><table><thead><tr>' + ''.join(f"<th>{h(v)}</th>" for v in heads)
            + "</tr></thead><tbody>" + ''.join("<tr>" + ''.join(f"<td>{v}</td>" for v in row) + "</tr>"
                                               for row in rows) + "</tbody></table></div>")


def psd_rows(folder, output, issues):
    rows = []
    for path in sorted(folder.glob("PSD/*/groups.json")):
        manifest = read_object(path, issues)
        source = str(manifest.get("source") or "")
        for group in manifest.get("groups") or []:
            if not isinstance(group, dict) or not group.get("file"):
                issues.append(Phrase(f"{path.parent.name}/groups.json · 无效的 PSD 分组",
                                     f"{path.parent.name}/groups.json · Invalid PSD group"))
                continue
            csv = path.parent / group["file"]
            if not csv.is_file():
                issues.append(Phrase(f"{path.parent.name}/{csv.name} · 缺少 PSD 文件",
                                     f"{path.parent.name}/{csv.name} · Missing PSD file"))
            rows.append((link(folder / source, output) if source else ui("未记录", "Not recorded"), h(manifest.get("channel")),
                         h(group.get("voltage_mV")), h(group.get("duration_s")), link(csv, output),
                         link(path, output)))
    return rows


def photo_preview(path):
    """Embed a small preview so the report remains viewable with the media drive offline."""
    from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QSize, Qt
    from PySide6.QtGui import QImageReader

    reader = QImageReader(str(path))
    size = reader.size()
    if not size.isValid():
        return ""
    reader.setAutoTransform(True)
    if size.width() > 220 or size.height() > 140:
        reader.setScaledSize(size.scaled(QSize(220, 140), Qt.KeepAspectRatio))
    image = reader.read()
    data = QByteArray()
    buffer = QBuffer(data)
    if image.isNull() or not buffer.open(QIODevice.WriteOnly) or not image.save(buffer, "JPEG", 75):
        return ""
    url = b64encode(bytes(data)).decode("ascii")
    return f'<img class="photo" loading="lazy" alt="{h(path.name)}" src="data:image/jpeg;base64,{url}">'


def media_rows(indices, experiment, output, issues):
    rows = []
    seen = set()
    for index in sorted(indices):
        if not index.is_file():
            issues.append(Phrase(f"媒体索引不可用 · {index}",
                                 f"Media index unavailable · {index}"))
            continue
        try:
            with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True)) as db:
                result = db.execute("SELECT kind, path, pipette, cell, start_time FROM files WHERE experiment=? "
                                    "AND kind IN ('photo','video') ORDER BY start_time, path", (experiment,))
                for kind, stored, pipette, cell, when in result:
                    path = (index.parent / stored).resolve()
                    key = path, pipette, cell, kind
                    if key in seen:
                        continue
                    seen.add(key)
                    preview = ""
                    if not path.is_file():
                        issues.append(Phrase(f"{path.name} · 媒体文件缺失",
                                             f"{path.name} · Missing media file"))
                    elif kind == "photo":
                        preview = photo_preview(path)
                    rows.append(dict(pipette=pipette, cell=str(cell or ""), kind=kind, name=path.name,
                                     link=link(path, output), preview=preview, time=when))
        except (sqlite3.Error, OSError) as exc:
            issues.append(f"{index} · {exc}")
    return rows


def experiment_folders(root, md, name):
    folders = {p for p in root.iterdir() if p.is_dir() and p.name.casefold() != REPORTS.casefold()}
    logs = root / REPORTS / "Logs"
    if md.get("pipette_layout") == "siblings":
        folders.clear()
        for manifest in root.parent.glob("*/pipette.json"):
            if read_object(manifest, []).get("experiment_id") == name:
                folders.add(manifest.parent)
        data_root = root.parent
    else:
        data_root = root
    if logs.is_dir():
        folders.update(data_root / f.name for f in logs.iterdir() if f.is_dir())
    return sorted(folders)


def generate_report(root, *, media_index=None, output=None, experiment_name=None):
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError(f"找不到实验目录 · {root}")
    output = Path(output).resolve() if output else root / REPORTS / "experiment.html"
    if output.suffix.lower() != ".html":
        raise ValueError("报告输出需要 .html 扩展名")
    issues = []
    md = read_object(root / "experiment.json", issues) if (root / "experiment.json").exists() else {}
    name = str(experiment_name or md.get("experiment", {}).get("id") or root.name)
    indices = {Path(media_index).resolve()} if media_index and Path(media_index).is_file() else set()
    seen_events, seen_runs = set(), set()
    pips, events, processing, protocols, spectra, logs = [], [], [], [], [], []
    for folder in experiment_folders(root, md, name):
        paths = sorted(folder.glob("*.tdms"))
        manifest = folder / "pipette.json"
        if not (paths or manifest.is_file() or journal_dir(folder, root).is_dir() or
                any((folder / f).is_file() for f in ("events.jsonl", "protocol_runs.jsonl")) or (folder / "PSD").is_dir()):
            continue
        pipette_md = read_object(manifest, issues) if manifest.is_file() else {}
        if pipette_md.get("experiment_id") not in (None, "", name):
            continue
        archive_legacy(folder, root)
        info = pipette_md.get("pipette", {})
        notes, p_events = {}, []
        for journal in journal_paths(folder, "events.jsonl", root):
            logs.append(link(journal, output, f"{folder.name} / {journal.relative_to(journal_dir(folder, root)).as_posix()}"))
            for event in log_entries(journal, issues):
                if event.get("experiment") not in (None, "", name):
                    continue
                uid = event.get("id")
                if uid and uid in seen_events:
                    continue
                if uid:
                    seen_events.add(uid)
                if event.get("media_index"):
                    indices.add((folder / event["media_index"]).resolve())
                apply_file_note(notes, event)
                p_events.append(event)
        number = info.get("number") or next((e["pipette"] for e in p_events if e.get("pipette")), None)
        label = f"P{int(number):02d}" if str(number).isdigit() else folder.name
        pip_id = "pip-"+stable_id(folder.name)
        for event in p_events:
            raw = Path(os.path.relpath(folder / event["recording"], root)).as_posix() if event.get("recording") else ""
            if event.get("note_kind") == "analysis":
                processing.append(dict(id=str(event.get("id") or stable_id(str(event))), time=event.get("wall_time"),
                                       kind="process", action=event.get("type"), note=event.get("description"),
                                       source=raw, origin=raw, outputs=[]))
                continue
            events.append(dict(pip=label, stamp=event.get("wall_time"), kind=event.get("type"),
                               text=event.get("description"), target="f-"+stable_id(raw) if raw else pip_id,
                               file=event.get("recording")))
        files = [recording(path, output, root, indices, issues, notes.get(path.name, "")) for path in paths]
        files.sort(key=lambda f: (timestamp(f["stamp"]), f["filename"]))
        pips.append(dict(id=pip_id, label=label, number=number, info=info, files=files, folder=folder.name))
        for journal in journal_paths(folder, "protocol_runs.jsonl", root):
            logs.append(link(journal, output, f"{folder.name} / {journal.relative_to(journal_dir(folder, root)).as_posix()}"))
            for run in log_entries(journal, issues):
                uid = run.get("run_id")
                if uid and uid in seen_runs:
                    continue
                if uid:
                    seen_runs.add(uid)
                source = run.get("recording")
                protocols.append((h(label), h(run.get("name")), h(run.get("state")),
                                  link(folder / source, output) if source else ui("未关联录制", "No linked recording"), h(run.get("message"))))
        spectra.extend(psd_rows(folder, output, issues))
    if not pips and not (root / "experiment.json").is_file():
        raise ValueError(f"目录中未找到 LDA 实验记录 · {root}")
    pips.sort(key=lambda p: (int(p["number"]) if str(p["number"]).isdigit() else math.inf, p["folder"]))
    media = media_rows(indices, name, output, issues)
    for filename in ("results.json", "processing-events.json"):
        path = root / REPORTS / "Processing" / filename
        if path.exists():
            try:
                entries = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(entries, list):
                    raise ValueError("Expected a JSON array")
                processing.extend(e for e in entries if isinstance(e, dict))
            except (OSError, ValueError) as exc:
                issues.append(f"{path.name} · {exc}")
    proto_table = table(("Pipette", "Protocol", Phrase("状态", "Status"), Phrase("关联录制", "Linked recording"),
                         Phrase("说明", "Details")), protocols)
    psd_table = table((Phrase("来源录制", "Source recording"), Phrase("通道", "Channel"),
                       Phrase("电压（mV）", "Voltage (mV)"), Phrase("时长（s）", "Duration (s)"),
                       Phrase("频谱 CSV", "Spectrum CSV"), Phrase("分组清单", "Group manifest")), spectra)
    projection = root / REPORTS / "Processing" / "results.js"
    page = render_page(name, md, pips, events, processing, media, issues, logs, proto_table, psd_table,
                       Path(os.path.relpath(projection, output.parent)).as_posix() if projection.drive == output.drive
                       else projection.as_uri())
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False, suffix=".tmp") as tmp:
        temporary = Path(tmp.name)
    try:
        temporary.write_text(page, encoding="utf-8")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return output


def timestamp(value):
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (ValueError, OSError, OverflowError):
        return float("inf")
