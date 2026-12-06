"""Experiment metadata schema (fields inherited from LDA V3) and helpers."""
from __future__ import annotations

import copy
import datetime as _dt

# group -> [(key, label, inherit_on_new_pipette)]
METADATA_SCHEMA: dict[str, list[tuple[str, str, bool]]] = {
    "experiment": [("id", "Experiment ID", True), ("date", "Date", True),
                   ("operator", "Operator", True), ("notes", "Notes", True)],
    "pipette": [("program", "Pipette program", True), ("number", "Pipette number", False),
                ("bare_resistance_mohm", "Bare pipette resistance (MΩ)", False),
                ("resistance", "Resistance (MΩ)", False), ("size", "Size", False),
                ("notes", "Notes", False)],
    "electrolyte": [("composition", "Composition", True), ("concentration", "Concentration", True),
                    ("ph", "pH", True), ("prepared", "Preparation date", True)],
    "lipid": [("type", "Lipid type", True), ("concentration", "Concentration", True),
              ("solvent", "Solvent", True), ("prepared", "Preparation date", True)],
    "peptide": [("type", "Peptide type", True), ("concentration", "Concentration", True),
                ("unit", "Concentration unit", True), ("prepared", "Preparation date", True)],
}
GROUP_LABELS = {"experiment": "Experiment", "pipette": "Pipette", "electrolyte": "Electrolyte",
                "lipid": "Lipid", "peptide": "Peptide", "custom": "Custom fields"}


def empty_metadata() -> dict:
    md = {g: {k: "" for k, _l, _i in fields} for g, fields in METADATA_SCHEMA.items()}
    md["experiment"]["date"] = _dt.date.today().isoformat()
    md["experiment"]["id"] = "Experiment-001"
    md["pipette"]["number"] = 1
    md["peptide"]["unit"] = "µM"
    md["custom"] = {}
    return md


def merge_metadata(base: dict, other: dict) -> dict:
    out = copy.deepcopy(base)
    for g, vals in (other or {}).items():
        if isinstance(vals, dict):
            out.setdefault(g, {}).update(vals)
    return out


def inherit_for_new_pipette(md: dict) -> dict:
    out = copy.deepcopy(md)
    for g, fields in METADATA_SCHEMA.items():
        for k, _l, inherit in fields:
            if not inherit:
                out[g][k] = ""
    out["pipette"]["number"] = int(md["pipette"].get("number") or 0) + 1
    return out


def flat(md: dict) -> dict:
    """Flatten to 'group.key' for TDMS properties."""
    out = {}
    for g, vals in md.items():
        if isinstance(vals, dict):
            for k, v in vals.items():
                out[f"{g}.{k}"] = "" if v is None else v
    return out
