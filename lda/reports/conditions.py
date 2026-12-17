"""Revision 1.1 evidence, independent of display corrections and derived notes."""
from collections import Counter
from copy import deepcopy
import math
import re

import numpy as np

from .. import __version__
from .observations import command_channel, iv_result
from .segments import segment_command


def json_values(value):
    """TDMS scalars and non-finite instrument values need JSON representations."""
    if isinstance(value, dict):
        return {k: json_values(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_values(v) for v in value]
    if isinstance(value, np.datetime64):
        return str(value)
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def recorded_keys(metadata):
    keys = []
    for group, value in (metadata or {}).items():
        if isinstance(value, dict):
            keys.extend(f"{group}.{key}" for key in value)
        else:
            keys.append(group)
    return sorted(keys)


# The fallback must work even when the structured fit builder itself failed.
_UNREADABLE_IV = iv_result("unreadable")


def unreadable_snapshot(props):
    fields = ("created", "sample_rate", "trial_label", "simulated", "app_version", "schema",
              "recording_mode", "series_id", "series_file", "file_status", "integrity")
    data = {key: props.get(key) for key in fields}
    data.update(session_start_sample=props.get("start_sample"), session_end_sample=props.get("end_sample"),
                start_time=props.get("start_time_estimate"), trial=props.get("trial_type"),
                protocol=props.get("protocol_name"), source="unreadable", metadata=None, recorded=[],
                legacy_header=None, command_channel=None, command_range_mv=None, protocol_bounds=None,
                has_gaps=False, n_samples=None, segments=[], iv_fit=None)
    if data["trial"] is None:
        data["trial"] = props.get("15_Trial Type")
    if data["trial"] == "IV":
        data["iv_fit"] = _UNREADABLE_IV.copy()
    return data


def recording_snapshot(item, rec, channels):
    data = unreadable_snapshot(rec.props)
    gaps = rec.json_prop("gaps_json", [])
    n = min((c.length for c in channels), default=0)
    data.update(n_samples=n, has_gaps=bool(gaps))
    command = None
    if rec.is_lda:
        metadata = rec.json_prop("metadata_json")
        if isinstance(metadata, dict):
            data.update(metadata=metadata, recorded=recorded_keys(metadata))
        command = command_channel(rec)
        data.update(source="tdms", command_channel=command.name if command else None)
    else:
        data.update(source="legacy-tdms", legacy_header=item["header"])
    if data["trial"] == "IV":
        if gaps:
            data["iv_fit"] = iv_result("gaps")
        elif not rec.is_lda:
            data["iv_fit"] = iv_result("legacy recording")
        else:
            reason = rec.props.get("integrity")
            fit = item.get("iv_fit")
            data["iv_fit"] = fit() if fit else iv_result(rec.status if reason in (None, "", "ok") else reason)
    rate = data["sample_rate"]
    if not rate and channels:
        inc = channels[0].props.get("wf_increment")
        if inc and inc > 0 and all(c.props.get("wf_increment") == inc for c in channels):
            rate = 1 / inc
    if rate is not None and (not math.isfinite(rate) or rate <= 0):
        rate = None
    data.update(segment_command(rec, command, n, rate, gaps, data["trial"] in ("IV", "EP")))
    return data


def append_folder(payload, folder, label, number, manifest, files):
    payload["pipettes"].append(dict(label=label, number=int(number) if str(number).isdigit() else None,
                                    folder=folder.name, experiment_id=manifest.get("experiment_id"),
                                    metadata=manifest.get("pipette")))
    sequences = [int(m[0]) if (m := re.match(r"[0-9]{4,}", f["filename"])) else None for f in files]
    counts = Counter(sequences)
    for item, seq in zip(files, sequences):
        status = "missing" if seq is None else "duplicate" if counts[seq] > 1 else "ok"
        payload["recordings"].append(dict(item.pop("snapshot"), origin=item["origin"], id=item["id"],
                                          filename=item["filename"], pipette=label, pipette_folder=folder.name,
                                          file_sequence=seq, key_status=status))


def new_payload(name, metadata):
    return dict(format="lda-report-conditions/1", report_revision="1.1", generated_by=__version__,
                experiment=dict(id=name, metadata=deepcopy(metadata)), pipettes=[], recordings=[], events=[])
