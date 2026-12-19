"""Visible report conditions, independent of the Notebook evidence payload."""
from datetime import datetime
import re

from .language import h, ui


FIELDS = {
    "electrolyte": ("concentration", "composition", "ph"),
    "lipid": ("type", "concentration", "solvent"),
    "peptide": ("type", "concentration"),
    "amplifier": ("model", "alpha", "beta", "filter"),
}
PREFIX = {"ph": "pH ", "alpha": "alpha ", "beta": "beta "}


def prepared_date(value):
    raw = str(value or "")
    match = re.fullmatch(r"(\d{4})([-./])(\d{1,2})\2(\d{1,2})([ T].+)?", raw.strip())
    if match:
        year, _, month, day, time = match.groups()
        try:
            return datetime.fromisoformat(f"{year}-{month.zfill(2)}-{day.zfill(2)}{time or ''}").date().isoformat()
        except ValueError:
            pass
    return raw


def concentration(value, unit):
    # Older free-text entries can already include their unit.
    unit = str(unit or "").strip().replace("μ", "µ")
    value = value.replace("μ", "µ")
    if unit and unit not in value:
        return f"{value} {unit}"
    match = re.fullmatch(r"([+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Zµμ%].*)?", value)
    if match and match[2]:
        return f"{match[1]} {match[2]}"
    if unit and value.endswith(unit):
        return f"{value[:-len(unit)].rstrip()} {unit}".strip()
    return value


def condition_text(group, obj):
    if not isinstance(obj, dict):
        return ""
    parts = []
    for key in FIELDS[group]:
        value = obj.get(key)
        if value is None or not (text := str(value).strip()):
            continue
        if key == "concentration":
            text = concentration(text, obj.get("unit"))
        parts.append(PREFIX.get(key, "") + text)
    return " · ".join(parts).replace("μ", "µ")


def pipette_peptides(files, override):
    if "peptide" in override:
        return str(override["peptide"] or "").strip().replace("μ", "µ")
    # Files are chronological. Sort the undated tail numerically even beyond 9999.
    files = [f for f in files if "display_metadata" in f]
    dated = [f for f in files if f["stamp"]]
    undated = [f for f in files if not f["stamp"]]
    undated.sort(key=lambda f: int(m[0]) if (m := re.match(r"[0-9]+", f["filename"])) else float("inf"))
    values = dict.fromkeys(condition_text("peptide", f["display_metadata"].get("peptide"))
                           for f in dated + undated)
    return "、".join(filter(None, values))


def condition_summary(files, fallback):
    sources = [f["display_metadata"] for f in files if "display_metadata" in f] or [fallback]
    for group in FIELDS:
        values, dates = set(), set()
        for md in sources:
            obj = md.get(group) or {}
            if value := condition_text(group, obj):
                values.add(value)
                dates.add(prepared_date(obj.get("prepared")))
        sub = []
        if len(values) > 1:
            main = ui(f"多个（{len(values)} 种）", f"Multiple ({len(values)})")
            sub.append('<a href="#pips">' + ui("见 Pipette 总览", "See Pipette overview") + '</a>')
        else:
            main = h(next(iter(values), "—"))
            if group != "amplifier" and len(dates) == 1 and (date := dates.pop()):
                sub.append(ui("配于", "Prepared") + " " + h(date))
        if group == "amplifier":
            rates = sorted({f["rate_label"] for f in files if f.get("rate_label")})
            if rates:
                sub.append(h(" / ".join(rates)))
        yield group, main, "<br>".join(sub)
