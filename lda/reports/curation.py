"""Optional, experiment-owned corrections and sourced historical classifications."""
from datetime import date
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .language import h, ui


def overlay(base, updates):
    result = dict(base)
    for key, value in updates.items():
        old = result.get(key)
        result[key] = overlay(old, value) if isinstance(old, dict) and isinstance(value, dict) else value
    return result


def read_curation(root, name, embedded=None):
    path = root / "Reports" / "curation.json"
    base = embedded or {}
    # These transcriptions describe particular archived specimens. Match the full
    # experiment identity and its original pipette directories before applying them.
    private_archive = Path(__file__).resolve().parents[2] / "legacy/private/report-curation"
    for profile in private_archive.glob("*.json"):
        if profile.stem == name == root.name:
            candidate = json.loads(profile.read_text(encoding="utf-8"))
            if all((root / folder).is_dir() for folder in candidate["pipette_folders"]):
                base = overlay(candidate, base)
            break
    if not path.exists() and not base:
        return {}, None
    # A broken or misplaced correction must never silently replace a reviewed report.
    try:
        data = base.copy()
        if path.exists():
            overrides = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(overrides, dict) or overrides.get("experiment") != name:
                raise ValueError("experiment must match the selected experiment")
            data = overlay(data, overrides)
        if data["experiment"] != name:
            raise ValueError("experiment must match the selected experiment")
        if "notebook_root" in data:
            value = data["notebook_root"].replace("\\", "/")
            archive = PureWindowsPath(value) if PureWindowsPath(value).drive else PurePosixPath(value)
            if not archive.is_absolute() or archive.name != root.name:
                raise ValueError("notebook_root must be the absolute path of this experiment")
            data["notebook_root"] = archive.as_posix()
        zone = ZoneInfo(data["timezone"]) if data.get("timezone") else None
        if data.get("date"):
            date.fromisoformat(data["date"])
        for origin, entry in data.get("reviewed_files", {}).items():
            if not isinstance(entry, dict) or not isinstance(origin, str):
                raise ValueError("invalid recording correction")
            if "id" in entry and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", entry["id"]):
                raise ValueError("invalid recording anchor")
        if "draft_key" in data and not re.fullmatch(r"[a-f0-9]{64}", data["draft_key"]):
            raise ValueError("invalid draft_key")
        if "sample_rate_hz" in data:
            rate = data["sample_rate_hz"]
            if not (isinstance(rate, (int, float)) and not isinstance(rate, bool) and math.isfinite(rate)
                    and rate > 0 and str(data.get("sample_rate_source") or "").strip()):
                raise ValueError("sample_rate_hz requires a positive rate and sample_rate_source")
        for group in ("conditions", "pipettes", "sources"):
            if not isinstance(data.get(group, {}), dict):
                raise ValueError(f"{group} must be an object")
        if not all(isinstance(v, dict) for g in ("conditions", "pipettes") for v in data.get(g, {}).values()):
            raise ValueError("condition and pipette entries must be objects")
        for row in data.get("classifications", []):
            if not all(isinstance(row[k], str) for k in ("origin", "status", "qc", "source")):
                raise ValueError("invalid historical classification")
        return data, zone
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ZoneInfoNotFoundError) as exc:
        raise ValueError(f"{path.name} · {exc}") from exc


def evidence_link(label, url):
    url = str(url or "")
    if url.startswith("~/"):
        path = Path(url).expanduser()
        url = path.as_uri() if path.is_file() else ""
    if urlsplit(url).scheme.lower() not in ("", "file", "https", "http"):
        return h(label)
    return f'<a href="{h(url)}">{h(label)}</a>' if url else h(label)


def historical_table(data, pips, issues):
    rows = []
    recordings = {f["origin"]: (p["label"], f) for p in pips for f in p["files"]}
    for entry in data.get("classifications", []):
        origin = entry["origin"]
        if origin not in recordings:
            issues.append(f"curation.json · {origin}")
            continue
        pip, f = recordings[origin]
        source = evidence_link(entry["source"], entry.get("url"))
        rows.append(f'<tr><td>{h(pip)}</td><td><a href="#{f["id"]}">{h(f["filename"])}</a></td>'
                    f'<td>{h(entry["status"])}</td><td>{h(entry["qc"])}</td><td>{source}</td></tr>')
    if not rows:
        return ""
    title = ui("历史判读", "Historical classifications")
    return (f'<details class="protocols"><summary>{title} · {len(rows)}</summary><div class="scroll"><table>'
            f'<thead><tr><th>Pipette</th><th>{ui("录制","Recording")}</th><th>{title}</th><th>QC</th>'
            f'<th>{ui("来源","Source")}</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div></details>')
