"""Evidence from LabVIEW TDMS headers and OME microscope files."""
from base64 import b64encode
from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
import math
import re
from xml.etree import ElementTree

from .language import Phrase, h


def filename_trial(stem):
    for pattern, trial in ((r"electroporation|\bEP\b", "EP"), (r"(?:^|[^a-z])IV(?:$|[^a-z])", "IV"),
                           (r"detection", "DT"), (r"approach", "AP"), (r"lift", "LT"), (r"capacitance", "CAP")):
        if re.search(pattern, stem, re.I):
            return trial
    return ""


def lab_time(value, zone):
    dt = datetime.fromisoformat(str(value))
    if dt.tzinfo is None:  # npTDMS returns UTC datetime64 values for wf_start_time.
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(zone).isoformat()


def inspect_legacy(rec, item, note, correction, zone, issues):
    """Return the selected channels clipped to their shared readable sample range."""
    props = rec.props
    item["header"] = {k: str(props[k]) for k in ("04_Electrolyte", "05_pH", "07_Lipid Type",
                      "09_Peptides Type", "10_Peptides Concentration", "06_Electrolyte Date", "08_Lipid Date",
                      "11_Peptides Date", "12_a", "13_ß", "14_Filter") if props.get(k)}
    item["lipid"] = props.get("07_Lipid Type", "")
    item["trial"] = props.get("15_Trial Type") or filename_trial(rec.path.stem)
    item["note"] = props.get("16_Note", "") if note is None else note
    filename = item["filename"]
    by_name = {ch.name.lower(): ch for ch in rec.channels}
    channels = ([by_name["voltage"], by_name["current"]] if {"voltage", "current"} <= by_name.keys()
                else rec.channels[:2])
    common = min(ch.length for ch in channels)
    item["meta"].append(Phrase(f"共同可读 {common:,} 点", f"{common:,} shared readable samples"))
    rates = []
    for ch in channels:
        inc = ch.props.get("wf_increment")
        rate = float(props.get("sample_rate") or (1 / inc if inc and inc > 0 else 0))
        rates.append(rate if math.isfinite(rate) else 0)
    if rates[0] > 0 and all(r == rates[0] for r in rates):
        rate, source = rates[0], "TDMS"
    elif not any(rates) and correction.get("sample_rate_hz"):
        rate, source = correction["sample_rate_hz"], correction["sample_rate_source"]
    else:
        rate, source = None, ""
    if rate:
        item["rate_label"] = f"{rate/1000:g} kHz ({source})"
        item["duration"] = common / rate
        item["meta"] += [f'{item["duration"]:.2f} s', f"{rate/1000:g} kHz ({source})"]
    else:
        item["meta"].append(Phrase("共同采样率未确认（TDMS）", "Shared sample rate unconfirmed (TDMS)"))
    start = next((ch.props["wf_start_time"] for ch in channels if "wf_start_time" in ch.props), None)
    if start is not None:
        item["stamp"] = lab_time(start, zone)
        item["meta"].append("wf_start_time · " + item["stamp"])
    else:
        item["meta"].append(Phrase("采集起始时间未记录（TDMS）", "Acquisition start not recorded (TDMS)"))
    if any(not ch.unit for ch in channels):
        item["meta"].append(Phrase("单位未记录（TDMS 原始数值）", "Units not recorded (raw TDMS values)"))
    elif all(ch.unit in ("Volts", "V") for ch in channels):
        item["meta"].append(Phrase("DAQ 原始电压（V）", "Raw DAQ voltage (V)"))
    modified = datetime.fromtimestamp(rec.path.stat().st_mtime, timezone.utc).astimezone(zone).isoformat()
    item["modified"] = modified
    index = rec.path.with_suffix(rec.path.suffix + "_index")
    if index.is_file() and index.stat().st_size == 0:
        item["meta"].append(Phrase("旁路索引为空，已读取主文件", "Empty sidecar index; read main TDMS"))
    if rec.incomplete_segment:
        item["verify"] = True
        span = f" ({common / rate:.2f} s)" if rate else ""
        issues.append(Phrase(f"{filename} · 末段截断，共同可读 {common:,} 点{span}",
                             f"{filename} · Truncated final segment, {common:,} shared readable samples{span}"))
        item["meta"].append(Phrase("末段截断", "Truncated final segment"))
    return [replace(ch, length=common) for ch in channels]


def tiff_photo(path, issues):
    """Read the first image and its OME AcquisitionDate, independently of the index."""
    from PIL import Image

    when = None
    try:
        with Image.open(path) as image:
            description = image.tag_v2.get(270, "")
            if isinstance(description, str) and "<OME" in description:
                try:
                    xml = ElementTree.fromstring(description.strip().strip("\x00"))
                    value = xml.findtext(".//{*}Image/{*}AcquisitionDate")
                    when = datetime.fromisoformat(value.strip()).isoformat() if value else None
                except (ValueError, ElementTree.ParseError) as exc:
                    issues.append(f"{path.name} · OME · {exc}")
            image.thumbnail((220, 140))
            out = BytesIO()
            image.convert("RGB").save(out, "JPEG", quality=75)
            data = b64encode(out.getvalue()).decode("ascii")
            return f'<img class="photo" loading="lazy" alt="{h(path.name)}" src="data:image/jpeg;base64,{data}">', when
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        issues.append(f"{path.name} · TIFF · {exc}")
        return "", when
