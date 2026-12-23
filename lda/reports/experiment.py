"""Generate a standalone HTML overview from the files already saved by LDA."""
from __future__ import annotations

import json
import math
import os
import sqlite3
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from base64 import b64encode
from hashlib import sha256
from contextlib import closing
from datetime import datetime
from pathlib import Path, PureWindowsPath
from urllib.parse import quote

import numpy as np

from .observations import collect_recording, link_formation_markers
from ..storage.tdms_reader import RecordingFile
from ..storage.file_notes import apply_file_note
from ..storage.report_files import REPORTS, safe_name, archive_legacy, journal_dir, journal_paths
from ..storage.recording_paths import pipette_number, recording_paths
from .curation import overlay, read_curation
from .legacy import inspect_legacy, tiff_photo
from .file_action import report_json
from .language import Phrase, h, ui
from .layout import render_page
from .condition_display import FIELDS
from .conditions import append_folder, json_values, new_payload, recording_snapshot, unreadable_snapshot


_publish_lock = threading.Lock()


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
    return f'<a href="{h(url)}" data-detached-file="{h(path.resolve().as_uri())}">{label}</a>'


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
        if not rec.is_lda and rec.incomplete_segment:
            x, y = rec.legacy_stream_envelope(ch, 160)
        else:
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
        role = str(ch.props.get("role") or ch.name).lower()
        color = "#1F5FC8" if role == "voltage" or (role != "current" and lane == 0) else "#8E35CF"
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


def collect_snapshot(item, rec, channels):
    # Optional machine-readable evidence must never alter the display or its issues.
    try:
        item["snapshot"] = recording_snapshot(item, rec, channels)
    except Exception:
        item["snapshot"] = unreadable_snapshot(rec.props)
    finally:
        item.pop("iv_fit", None)  # release any retained estimator window


def recording(path, output, root, indices, issues, note, correction, zone):
    origin = Path(os.path.relpath(path, root)).as_posix()
    item = dict(id="f-"+stable_id(origin), origin=origin, filename=path.name, link=link(path, output),
                note=note or "", trial="", stamp="", meta=[], spark="", cells=set(), lipid="", sim=None, metrics=[], estimate="")
    props = {}
    try:
        # Opening the main stream explicitly bypasses empty or stale NI sidecar indexes.
        with path.open("rb") as stream, RecordingFile(path, stream=stream) as rec:
            props = rec.props
            if not rec.channels and not rec.is_lda:
                raise ValueError("No readable numeric TDMS channels")
            if not rec.is_lda:
                item["meta"].append(f"{path.stat().st_size/1e6:.3g} MB")
                channels = inspect_legacy(rec, item, note, correction, zone, issues)
                item["spark"], item["metrics"] = waveform(rec, channels)
                collect_snapshot(item, rec, channels)
                return item
            md = rec.json_prop("metadata_json", {}) or {}
            media = md.get("media") or {}
            if media.get("index"):
                indices.add((path.parent / media["index"]).resolve())
            if media.get("cell") and int(rec.props.get("series_file", 1)) == 1:
                item["initial_cell"] = str(media["cell"])
                item["cells"].add(item["initial_cell"])
            item["pipette_metadata"] = md.get("pipette") or {}
            item["cells"].update(str(m["label"]) for m in rec.markers if m.get("kind")=="cell" and m.get("label"))
            item.update(lipid=(md.get("lipid") or {}).get("type", ""), sim=rec.simulated if rec.is_lda else None,
                        trial=str(rec.props.get("trial_type") or ""), stamp=str(rec.props.get("start_time_estimate") or ""))
            raw = [c for c in rec.channels if c.group == "Raw" and c.length]
            channels = [c for c in raw if c.rate > 0]
            duration = max((c.length/c.rate for c in channels), default=0)
            item["duration"] = duration
            item["meta"] = [f"{duration:.3g} s", f"{path.stat().st_size/1e6:.3g} MB"]
            if rec.rate:
                item["rate_label"] = f"{rec.rate/1000:g} kHz"
                item["meta"].append(item["rate_label"])
            if rec.props.get("trial_label"):
                item["trial_label"] = str(rec.props["trial_label"])
                item["meta"].append(item["trial_label"])
            integrity = str(rec.props.get("integrity", ""))
            by_role = {str(c.props.get("role") or c.name).lower(): c for c in channels}
            selected = [by_role[k] for k in ("voltage", "current") if k in by_role] or channels[:2]
            if rec.status in ("completed", "external") and integrity in ("ok", ""):
                item["spark"], item["metrics"] = waveform(rec, selected)
                collect_recording(rec, item, by_role)
            else:
                issues.append(f"{path.name} · {rec.status} {integrity} {rec.props.get('issues', '')}".strip())
                item["meta"].append(rec.status)
            # Invalid rates can hide otherwise readable rows from the display.
            collect_snapshot(item, rec, selected or raw[:2])
            item["display_metadata"] = overlay({key: md.get(key) for key in FIELDS},
                                               correction.get("conditions", {}))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, IndexError, EOFError, struct.error) as exc:
        issues.append(Phrase(f"{path.name} · 无法读取录制 · {exc}",
                             f"{path.name} · Could not read recording · {exc}"))
        item["snapshot"] = unreadable_snapshot(props)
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


def embedded_preview(path, jpeg):
    url = b64encode(jpeg).decode("ascii")
    return f'<img class="photo" loading="lazy" alt="{h(path.name)}" src="data:image/jpeg;base64,{url}">'


def video_preview(path):
    # Export also runs on a pool thread or without a GUI. Isolate the multimedia
    # event loop and bound the time spent on an incomplete recording.
    try:
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("video_poster.py")), str(path)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    return embedded_preview(path, result.stdout) if result.stdout.startswith(b"\xff\xd8") else ""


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
    return embedded_preview(path, bytes(data))


def media_rows(indices, experiment, output, issues, discovered):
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
                    key = path, kind
                    if key in seen:
                        continue
                    seen.add(key)
                    preview, ome = "", None
                    missing = not path.is_file()
                    if missing:
                        issues.append(Phrase(f"{path.name} · 媒体文件缺失",
                                             f"{path.name} · Missing media file"))
                    elif kind == "photo" and path.suffix.lower() in (".tif", ".tiff"):
                        preview, ome = tiff_photo(path, issues)
                    elif kind == "photo":
                        preview = photo_preview(path)
                    else:
                        preview = video_preview(path)
                    rows.append(dict(path=path, pipette=pipette, cell=str(cell or ""), kind=kind, name=path.name,
                                     link=link(path, output), preview=preview, missing=missing,
                                     time=when if when is not None else ome, source="Index" if when is not None else "OME" if ome else ""))
        except (sqlite3.Error, OSError) as exc:
            issues.append(f"{index} · {exc}")
    new_rows = []
    for path, pipette, cell in discovered:
        key = path.resolve(), "photo"
        if key in seen:
            continue
        seen.add(key)
        preview, when = tiff_photo(path, issues)
        new_rows.append(dict(path=path, pipette=pipette, cell=cell, kind="TIFF", name=path.name,
                             link=link(path, output), preview=preview, time=when, source="OME" if when else ""))
    # Indexed photos retain their original anchors. Unindexed photos follow in acquisition order.
    rows.extend(sorted(new_rows, key=lambda m: (m["time"] or "~", m["name"])))
    return rows


def tiffs(directory):
    if directory.is_dir():
        yield from (p for p in sorted(directory.rglob("*")) if p.suffix.lower() in (".tif", ".tiff")
                    and not p.name.startswith(".") and p.is_file())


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
    issues = []
    md = read_object(root / "experiment.json", issues) if (root / "experiment.json").exists() else {}
    name = str(experiment_name or md.get("experiment", {}).get("id") or root.name)
    conditions = new_payload(name, md if not issues and (root / "experiment.json").exists() else None)
    canonical = root / REPORTS / (safe_name(name) + " Report.html")
    normal_export = output is None
    output = Path(output).resolve() if output else canonical
    if output.suffix.lower() != ".html":
        raise ValueError("报告输出需要 .html 扩展名")
    inherited, photo_indices, embedded = [], {}, {}
    notebook_root = root.as_posix()
    for previous in dict.fromkeys((canonical, root / REPORTS / "experiment.html", output)):
        if not previous.is_file():
            continue
        prior = report_json(previous)
        prior_root = str(prior.get("report-root") or "").replace("\\", "/").rstrip("/")
        if prior_root.rsplit("/", 1)[-1] != root.name:
            continue
        # Keep Notebook's registered archive identity when re-exporting a carried
        # report on the other platform. File launch still resolves the local source.
        if previous.parent == canonical.parent and notebook_root == root.as_posix():
            if bool(PureWindowsPath(prior_root).drive) != bool(PureWindowsPath(notebook_root).drive):
                notebook_root = prior_root
        embedded = embedded or prior.get("curation-seed", {})
        photo_indices = photo_indices or prior.get("photo-index", {})
        inherited = inherited or prior.get("inherited-trace", [])
        if not inherited:
            seed = prior.get("trace-seed", [])
            if prior.get("trial"):
                inherited = seed
            elif not (root / REPORTS / "Processing" / "results.json").is_file():
                inherited = [e for e in seed if isinstance(e, dict) and e.get("outputs")]
    correction, zone = read_curation(root, name, embedded)
    issues.extend(Phrase(*pair) for pair in correction.get("issues", []))
    indices = {Path(media_index).resolve()} if media_index and Path(media_index).is_file() else set()
    if (root / "media_index.sqlite").is_file():
        indices.add((root / "media_index.sqlite").resolve())
    discovered = []
    seen_events, seen_runs = set(), set()
    pips, events, processing, protocols, spectra, logs = [], [], [], [], [], []
    for folder in experiment_folders(root, md, name):
        paths = sorted(recording_paths(folder))
        manifest = folder / "pipette.json"
        if not (paths or manifest.is_file() or journal_dir(folder, root).is_dir() or
                any((folder / f).is_file() for f in ("events.jsonl", "protocol_runs.jsonl")) or (folder / "PSD").is_dir()):
            continue
        pipette_md = read_object(manifest, issues) if manifest.is_file() else {}
        if pipette_md.get("experiment_id") not in (None, "", name):
            continue
        if output == canonical:
            archive_legacy(folder, root)
        info = pipette_md.get("pipette", {})
        notes, p_events = {}, []
        for journal in journal_paths(folder, "events.jsonl", root):
            logs.append(link(journal, canonical, f"{folder.name} / {os.path.relpath(journal, journal_dir(folder, root))}"))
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
        if number is None:
            number = pipette_number(folder)
        label = f"P{int(number):02d}" if str(number).isdigit() else folder.name
        pip_id = "pip-"+stable_id(folder.name)
        for event in p_events:
            raw = Path(os.path.relpath(folder / event["recording"], root)).as_posix() if event.get("recording") else ""
            if event.get("note_kind") == "analysis":
                processing.append(dict(id=str(event.get("id") or stable_id(str(event))), time=event.get("wall_time"),
                                       kind="process", action=event.get("type"), note=event.get("description"),
                                       source=raw, origin=raw, outputs=[]))
                continue
            conditions["events"].append(dict(event, pipette_label=label, recording_origin=raw or None))
            events.append(dict(pip=label, stamp=event.get("wall_time"), kind=event.get("type"),
                               text=event.get("description"), target="f-"+stable_id(raw) if raw else pip_id,
                               file=event.get("recording"), event_id=event.get("id"), sample=event.get("sample_index"),
                               cell=event.get("cell"), previous_um=event.get("previous_um"), position_um=event.get("position_um")))
        files = [recording(path, canonical, root, indices, issues, notes.get(path.relative_to(folder).as_posix(),
                           notes.get(path.name)), correction, zone) for path in paths]
        override = correction.get("pipettes", {}).get(label, {})
        classifications = {c["origin"]: c for c in correction.get("classifications", [])}
        for f in files:
            if f["origin"] in classifications:
                f["classification"] = classifications[f["origin"]]["status"]
            f["lipid"] = override.get("lipid", correction.get("conditions", {}).get("lipid", {}).get("type", f["lipid"]))
            review = correction.get("reviewed_files", {}).get(f["origin"], {})
            if review:
                if review.get("id") and review["id"] != f["id"]:
                    f["alias"] = f["id"]
                for field in ("id", "trial", "highlight", "issues", "observations"):
                    if field in review:
                        f[field] = review[field]
                issues.extend(Phrase(f"{f['filename']} · {issue}", f"{f['filename']} · {issue}") for issue in review.get("issues", []))
        # The TDMS snapshot can be the sole surviving pipette metadata.
        recorded_info = {}
        for f in sorted(files, key=lambda row: (timestamp(row["stamp"]), row["filename"])):
            recorded_info.update({k: v for k, v in f.get("pipette_metadata", {}).items() if v not in (None, "")})
        info = {**recorded_info, **{k: v for k, v in info.items() if v not in (None, "")}, **override}
        discovered.extend((path, number, "") for path in tiffs(folder / "Pic"))
        files.sort(key=lambda f: (timestamp(f["stamp"]), f["filename"]))
        append_folder(conditions, folder, label, number, pipette_md, files)
        corrections = [event for event in p_events if event.get("type") == "Folder renamed"
                       and not event.get("error") and event.get("old_name") and event.get("new_name")]
        pips.append(dict(id=pip_id, label=label, number=number, info=info, files=files, folder=folder.name,
                         corrections=corrections))
        for journal in journal_paths(folder, "protocol_runs.jsonl", root):
            logs.append(link(journal, canonical, f"{folder.name} / {os.path.relpath(journal, journal_dir(folder, root))}"))
            for run in log_entries(journal, issues):
                uid = run.get("run_id")
                if uid and uid in seen_runs:
                    continue
                if uid:
                    seen_runs.add(uid)
                source = run.get("recording")
                protocols.append((h(label), h(run.get("name")), h(run.get("state")),
                                  link(folder / source, canonical) if source else ui("未关联录制", "No linked recording"), h(run.get("message"))))
        spectra.extend(psd_rows(folder, canonical, issues))
    if not pips and not (root / "experiment.json").is_file():
        raise ValueError(f"目录中未找到 LDA 实验记录 · {root}")
    pips.sort(key=lambda p: (int(p["number"]) if str(p["number"]).isdigit() else math.inf, p["folder"]))
    link_formation_markers(pips, events)
    # Cell folders can be at the experiment root or one level below a microscope folder.
    for cell in [*root.glob("Cell*"), *root.glob("*/Cell*")]:
        if cell.name[4:].isdigit() and cell.parent.name != REPORTS:
            discovered.extend((path, None, cell.name) for path in tiffs(cell))
    media = media_rows(indices, name, canonical, issues, discovered)
    for group, fields in (("electrolyte", {"composition": "04_Electrolyte", "ph": "05_pH", "prepared": "06_Electrolyte Date"}),
                          ("lipid", {"type": "07_Lipid Type", "prepared": "08_Lipid Date"}),
                          ("amplifier", {"alpha": "12_a", "beta": "13_ß", "filter": "14_Filter"}),
                          ("peptide", {"type": "09_Peptides Type", "concentration": "10_Peptides Concentration", "prepared": "11_Peptides Date"})):
        info = md.setdefault(group, {})
        for field, key in fields.items():
            values = sorted({f["header"][key] for p in pips for f in p["files"] if key in f.get("header", {})})
            if values and not info.get(field):
                info[field] = " / ".join(values)
    for group, values in correction.get("conditions", {}).items():
        md.setdefault(group, {}).update(values)
    for m in media:
        m["origin"] = Path(os.path.relpath(m["path"], root)).as_posix() if m["path"].drive == root.drive else str(m["path"])
    # The trial report can be the sole surviving journal of earlier NPA3 saves.
    # Carry that history forward; live journals remain authoritative for matching IDs.
    next_index = max(photo_indices.values(), default=-1) + 1
    for m in media:
        if m["origin"] not in photo_indices:
            photo_indices[m["origin"]] = next_index
            next_index += 1
        m["index"] = photo_indices[m["origin"]]
        if zone and m["time"] and m["source"] == "OME":
            when = datetime.fromisoformat(m["time"])
            m["time"] = (when.replace(tzinfo=zone) if when.tzinfo is None else when.astimezone(zone)).isoformat()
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
    processing = list({e["id"]: e for e in [*inherited, *processing] if isinstance(e, dict) and e.get("id")}.values())
    missing_times = [f for p in pips for f in p["files"] if not f["stamp"] and "header" in f]
    if missing_times:
        count = len(missing_times)
        issues.append(Phrase(f"{count} 份旧 TDMS 未登记采集起始时刻，按文件序号列出。", f"{count} legacy TDMS files lack acquisition start times and are listed by file number."))
        for f in missing_times:
            f["verify"] = True
    proto_table = table(("Pipette", "Protocol", Phrase("状态", "Status"), Phrase("关联录制", "Linked recording"),
                         Phrase("说明", "Details")), protocols)
    psd_table = table((Phrase("来源录制", "Source recording"), Phrase("通道", "Channel"),
                       Phrase("电压（mV）", "Voltage (mV)"), Phrase("时长（s）", "Duration (s)"),
                       Phrase("频谱 CSV", "Spectrum CSV"), Phrase("分组清单", "Group manifest")), spectra)
    projection = root / REPORTS / "Processing" / "results.js"
    page = render_page(name, md, pips, events, processing, media, issues, logs, proto_table, psd_table,
                       projection.relative_to(canonical.parent).as_posix(), correction=correction, root=root, canonical=canonical,
                       inherited=inherited, projection_uri=projection.as_uri(), photo_indices=photo_indices,
                       recording_conditions=json_values(conditions), notebook_root=correction.get("notebook_root") or notebook_root)
    publish_html(output, page, root / REPORTS / "experiment.html" if normal_export else None)
    return output


def publish_html(output, page, compatibility):
    """Replace complete HTML files. Roll back the old URL if the named file is locked."""
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".lda-report-") as directory:
        staged = Path(directory) / "new.html"
        staged.write_text(page, encoding="utf-8")
        if compatibility is None:
            staged.replace(output)
            return
        second = Path(directory) / "compat.html"
        shutil.copyfile(staged, second)
        with _publish_lock:
            backup = Path(directory) / "previous.html"
            if compatibility.exists():
                shutil.copyfile(compatibility, backup)
            second.replace(compatibility)
            try:
                staged.replace(output)
            except OSError:
                if backup.exists():
                    backup.replace(compatibility)
                else:
                    compatibility.unlink()
                raise


def timestamp(value):
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (ValueError, OSError, OverflowError):
        return float("inf")
