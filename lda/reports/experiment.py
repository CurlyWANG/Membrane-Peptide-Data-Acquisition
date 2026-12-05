"""Generate a standalone HTML overview from the files already saved by LDA."""
from __future__ import annotations

import json
import math
import os
import sqlite3
import struct
import tempfile
from base64 import b64encode
from collections import Counter
from contextlib import closing
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import quote

import numpy as np

from ..storage.tdms_reader import RecordingFile
from ..storage.file_notes import ACQUISITION_NOTE, apply_file_note
from .layout import conditions, render_page


def h(value):
    return escape(str(value)) if value is not None else ""


def link(path, output, label=None):
    path = Path(path)
    label = h(path.name if label is None else label)
    if not path.is_file():
        return f'<span class="missing">{label}（文件缺失）</span>'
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
        with path.open(encoding="utf-8") as stream:
            for number, line in enumerate(stream, 1):
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError()
                    yield row
                except ValueError:
                    issues.append(f"{path.parent.name}/{path.name} 第 {number} 行无法读取")
    except (OSError, UnicodeError) as exc:
        issues.append(f"{path.name} · {exc}")


def waveform(rec, channel):
    x, y = rec.envelope(channel, 0, channel.length, 240, chunk=250_000)
    valid = np.isfinite(y)
    if not valid.any():
        return ""
    low, high = float(min(y[valid])), float(max(y[valid]))
    span = high - low
    commands = []
    pen = "M"
    for pos, val in zip(x, y):
        if not math.isfinite(val):
            pen = "M"
            continue
        px = 2 + 476 * pos / max(1, channel.length - 1)
        py = 30 if span == 0 else 55 - 50 * (val - low) / span
        commands.append(f"{pen}{px:.1f},{py:.1f}")
        pen = "L"
    label = f"{channel.name} · {low:.3g} 至 {high:.3g} {channel.unit} · 0–{channel.length/channel.rate:.3g} s"
    return (f'<figure><svg viewBox="0 0 480 60" role="img" aria-label="{h(label)}">'
            f'<path d="{" ".join(commands)}" fill="none" stroke="currentColor" '
            f'stroke-width="1" vector-effect="non-scaling-stroke"/></svg><figcaption>{h(label)}</figcaption></figure>')


def recording(path, output, indices, issues, note=""):
    title = link(path, output)
    field_note = f'<p class="file-note"><strong>实验期间备注</strong>　{h(note)}</p>' if note else ""
    try:
        with RecordingFile(path) as rec:
            if not rec.is_lda and not rec.channels:
                raise ValueError("未找到可读的 TDMS 数值通道")
            data = rec.json_prop("metadata_json", {}) or {}
            media = data.get("media") or {}
            if media.get("index"):
                indices.add((path.parent / media["index"]).resolve())
            status = rec.status
            integrity = str(rec.props.get("integrity", ""))
            details = [status, integrity, rec.props.get("trial_label"), rec.props.get("app_version")]
            if rec.simulated:
                details.append("模拟采集")
            traces = ""
            if status == "completed" and integrity in ("ok", ""):
                for channel in rec.channels:
                    if channel.group == "Raw" and channel.length and channel.rate > 0:
                        traces += waveform(rec, channel)
            elif status != "external":
                issues.append(f"{path.name} · {status} {integrity} {rec.props.get('issues', '')}".strip())
            description = " · ".join(h(d) for d in details if d)
            settings = conditions(data)
            context = f'<p class="context">{" / ".join(h(c) for c in settings)}</p>' if settings else ""
            return (f'<article class="record"><h4>{title}</h4><small>{description}</small>{field_note}{context}{traces}</article>',
                    rec.simulated if rec.is_lda else None)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, IndexError, EOFError, struct.error) as exc:
        issues.append(f"{path.name} · {exc}")
        return f'<article class="record"><h4>{title}</h4><small>无法读取录制</small>{field_note}</article>', None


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
                issues.append(f"{path.parent.name}/groups.json · 无效的 PSD 分组")
                continue
            csv = path.parent / group["file"]
            if not csv.is_file():
                issues.append(f"{path.parent.name}/{csv.name} · 缺少 PSD 文件")
            rows.append((link(folder / source, output) if source else "未记录", h(manifest.get("channel")),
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
            issues.append(f"媒体索引不可用 · {index}")
            continue
        try:
            with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True)) as db:
                result = db.execute("SELECT kind, path, pipette, cell FROM files WHERE experiment=? "
                                    "AND kind IN ('photo','video') ORDER BY start_time, path", (experiment,))
                for kind, stored, pipette, cell in result:
                    path = (index.parent / stored).resolve()
                    key = path, pipette, cell, kind
                    if key in seen:
                        continue
                    seen.add(key)
                    preview = ""
                    if not path.is_file():
                        issues.append(f"{path.name} · 媒体文件缺失")
                    elif kind == "photo":
                        preview = photo_preview(path)
                    rows.append((h(pipette), h(cell), "照片" if kind == "photo" else "录像",
                                 preview + link(path, output)))
        except (sqlite3.Error, OSError) as exc:
            issues.append(f"{index} · {exc}")
    return rows


def generate_report(root, *, media_index=None, output=None, experiment_name=None):
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError(f"找不到实验目录 · {root}")
    output = Path(output).resolve() if output else root / "Reports" / "experiment.html"
    if output.suffix.lower() != ".html":
        raise ValueError("报告输出需要 .html 扩展名")
    issues = []
    md = read_object(root / "experiment.json", issues)
    experiment = md.get("experiment") or {}
    name = str(experiment.get("id") or experiment_name or root.name)
    indices = set()
    if media_index and Path(media_index).is_file():
        indices.add(Path(media_index).resolve())
    counts = Counter()
    observations, files, logs, protocols, spectra = [], [], [], [], []
    flags = set()
    seen_events = set()
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        tdms = sorted(folder.glob("*.tdms"))
        events_path = folder / "events.jsonl"
        pipette_path = folder / "pipette.json"
        runs_path = folder / "protocol_runs.jsonl"
        if not (tdms or events_path.exists() or pipette_path.exists() or runs_path.exists() or (folder / "PSD").is_dir()):
            continue
        counts["pipettes"] += 1
        pip = read_object(pipette_path, issues).get("pipette", {}) if pipette_path.exists() else {}
        label = f'Pipette {pip["number"]}' if pip.get("number") is not None else folder.name.split("__")[0]
        context = " · ".join(h(x) for x in [pip.get("program"), pip.get("notes")] if x)
        file_notes = {}
        event_rows, motion = [], 0
        for event in log_entries(events_path, issues):
            if event.get("experiment") and event["experiment"] != name:
                continue
            uid = event.get("id")
            if uid and uid in seen_events:
                continue
            if uid:
                seen_events.add(uid)
            kind = event.get("type", "")
            if event.get("media_index"):
                indices.add((folder / event["media_index"]).resolve())
            counts["events"] += 1
            if kind in ("Motor Z changed", "Piezo Z changed"):
                motion += 1
                continue
            stamp = str(event.get("wall_time") or "")
            clock = h(stamp.replace("T", " "))
            filename = event.get("recording")
            ref = link(folder / filename, output) if filename else "—"
            display_kind = kind
            apply_file_note(file_notes, event)
            if kind == ACQUISITION_NOTE and filename:
                display_kind = "实验期间备注" if event.get("description") else "实验期间备注（已清空）"
            row = (clock, h(display_kind), h(event.get("description")), ref)
            event_rows.append((stamp, row))
            if kind != ACQUISITION_NOTE and (event.get("source") == "user" or kind == "Note"):
                observations.append((stamp, (h(label), *row)))
        if events_path.is_file():
            timeline = table(("本地时间", "事件", "说明", "关联录制"),
                             [row for _, row in sorted(event_rows, key=lambda e: e[0])])
            logs.append(f'<details><summary>{h(label)} · {len(event_rows) + motion} 条事件</summary>'
                        f'{timeline}<p>{motion} 条位置变动 · {link(events_path, output, "完整事件日志")}</p></details>')
        entries = []
        for path in tdms:
            card, simulated = recording(path, output, indices, issues, file_notes.get(path.name, ""))
            entries.append(card)
            if simulated is not None:
                flags.add(simulated)
        counts["files"] += len(tdms)
        if entries:
            more = ""
            if len(entries) > 2:
                more = (f'<details><summary>其余 {len(entries)-2} 份录制</summary>'
                        f'<div class="records">{"".join(entries[2:])}</div></details>')
            files.append(f'<details open><summary>{h(label)} · {len(entries)} 份录制</summary>'
                         f'<small>{context}</small><div class="records">{"".join(entries[:2])}</div>{more}</details>')
        for run in log_entries(runs_path, issues):
            source = run.get("recording")
            protocols.append((h(label), h(run.get("name")), h(run.get("state")),
                              link(folder / source, output) if source else "未关联录制", h(run.get("message"))))
        spectra.extend(psd_rows(folder, output, issues))
    if not counts["pipettes"] and not (root / "experiment.json").is_file():
        raise ValueError(f"目录中未找到 LDA 实验记录 · {root}")
    media = media_rows(indices, name, output, issues)
    counts["media"] = len(media)
    sections = [
        ("观察", table(("Pipette", "记录时间", "事件", "现场描述", "关联录制"),
                      [row for _, row in sorted(observations, key=lambda e: e[0])]), "尚无现场观察记录。"),
        ("录制与波形", "".join(files), "尚无 TDMS 录制。"),
        ("时间线", "".join(logs), "未找到事件日志。"),
        ("协议与 PSD", table(("Pipette", "Protocol", "状态", "关联录制", "说明"), protocols)
         + '<h3>PSD 分组</h3>' + (table(("来源录制", "通道", "电压（mV）", "时长（s）", "频谱 CSV", "分组清单"), spectra)
                               or '<p class="empty">未找到已导出的 PSD 分组。</p>'), ""),
        ("照片与录像", table(("Pipette", "Cell", "类型", "文件"), media),
         "没有读到已登记的照片或录像。" if indices else "未找到媒体索引。"),
        ("待核对", '<ul>' + ''.join(f'<li>{h(i)}</li>' for i in issues) + '</ul>' if issues else "",
         "已读取的记录中未发现文件或完整性异常。"),
    ]
    page = render_page(name, md, flags, counts, sections, datetime.now().astimezone())
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False, suffix=".tmp") as tmp:
        temporary = Path(tmp.name)
    try:
        temporary.write_text(page, encoding="utf-8")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return output
