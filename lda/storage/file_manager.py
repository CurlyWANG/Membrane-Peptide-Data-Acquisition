"""Experiment Manager: folder layout, automatic file naming, counters and event log.

Default layout (configurable patterns):
    <data root>/<experiment id>/Pipette-01/IV-001.tdms
                                          events.jsonl
                                          protocol_runs.jsonl
                                          pipette.json
                              experiment.json
Simulated recordings get a "-SIM" suffix and default to a separate data root.
Existing files are never overwritten: the next free number is always used.
"""
from __future__ import annotations

import copy
import datetime as _dt
import json
import re
import threading
import uuid
from pathlib import Path

from .metadata import empty_metadata, inherit_for_new_pipette, merge_metadata

DEFAULT_TRIAL_TYPES = ["IV", "AP", "EP", "LT", "DT"]
EVENT_TYPES = ["Pipette immersed", "Membrane formed", "Peptide added", "Voltage changed",
               "Image captured", "Membrane breakdown", "Note"]


MAX_FILE_NUMBER = 99_999


def validate_patterns(folder_pattern: str, file_pattern: str) -> list[str]:
    """Problems with naming patterns. The file pattern must change with the counter {n}."""
    errs = []
    kw = dict(experiment="Exp", pipette=1, trial="IV")
    try:
        a, b = file_pattern.format(n=1, **kw), file_pattern.format(n=2, **kw)
        if a == b or "{n" not in file_pattern:
            errs.append("The file pattern must contain the counter {n} (e.g. {trial}-{n:03d}).")
    except (KeyError, IndexError, ValueError) as exc:
        errs.append(f"File pattern is not valid: {exc}")
    try:
        folder_pattern.format(**kw)
    except (KeyError, IndexError, ValueError) as exc:
        errs.append(f"Folder pattern is not valid: {exc}")
    return errs


def _safe_name(s: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(s)).strip().strip(".")
    return s or "Untitled"


class ExperimentManager:
    def __init__(self, data_root: Path, simulated: bool = False):
        self.data_root = Path(data_root)
        self.simulated = simulated
        self.metadata = empty_metadata()
        self.trial_types = list(DEFAULT_TRIAL_TYPES)
        self.counters: dict[str, int] = {}
        self.folder_pattern = "{experiment}/Pipette-{pipette:02d}"
        self.file_pattern = "{trial}-{n:03d}"
        self.events: list[dict] = []
        self._lock = threading.Lock()

    # ---- state persistence (across program restarts) -------------------
    def state(self) -> dict:
        return {"data_root": str(self.data_root), "metadata": self.metadata, "trial_types": self.trial_types,
                "counters": self.counters, "folder_pattern": self.folder_pattern,
                "file_pattern": self.file_pattern}

    def restore(self, d: dict) -> None:
        if not d:
            return
        self.data_root = Path(d.get("data_root", self.data_root))
        self.metadata = merge_metadata(empty_metadata(), d.get("metadata", {}))
        self.trial_types = d.get("trial_types") or list(DEFAULT_TRIAL_TYPES)
        self.counters = {k: int(v) for k, v in (d.get("counters") or {}).items()}
        fp, fl = d.get("folder_pattern", self.folder_pattern), d.get("file_pattern", self.file_pattern)
        if not validate_patterns(fp, fl):
            self.folder_pattern, self.file_pattern = fp, fl

    # ---- identity ----------------------------------------------------------
    @property
    def experiment_id(self) -> str:
        return str(self.metadata["experiment"].get("id") or "Experiment")

    @property
    def pipette(self) -> int:
        try:
            return int(self.metadata["pipette"].get("number") or 1)
        except (TypeError, ValueError):
            return 1

    def folder(self) -> Path:
        rel = self.folder_pattern.format(experiment=_safe_name(self.experiment_id), pipette=self.pipette)
        return self.data_root / Path(*[_safe_name(p) for p in Path(rel).parts])

    # ---- file naming -------------------------------------------------------
    def _candidate(self, trial: str, n: int) -> Path:
        stem = _safe_name(self.file_pattern.format(trial=trial, n=n, pipette=self.pipette,
                                                   experiment=self.experiment_id))
        return self.folder() / (stem + ("-SIM" if self.simulated else "") + ".tdms")

    def _taken(self, trial: str, n: int) -> bool:
        stem = _safe_name(self.file_pattern.format(trial=trial, n=n, pipette=self.pipette,
                                                   experiment=self.experiment_id))
        f = self.folder()
        return (f / f"{stem}.tdms").exists() or (f / f"{stem}-SIM.tdms").exists()

    def _free_number(self, trial: str) -> int:
        errs = validate_patterns(self.folder_pattern, self.file_pattern)
        if errs:
            raise ValueError(errs[0])
        n = max(1, self.counters.get(trial, 1))
        while self._taken(trial, n):
            n += 1
            if n > MAX_FILE_NUMBER:
                raise RuntimeError(f"No free file number for {trial} below {MAX_FILE_NUMBER}.")
        return n

    def set_patterns(self, folder_pattern: str, file_pattern: str) -> None:
        errs = validate_patterns(folder_pattern, file_pattern)
        if errs:
            raise ValueError("\n".join(errs))
        self.folder_pattern, self.file_pattern = folder_pattern, file_pattern

    def next_file(self, trial: str) -> Path:
        return self._candidate(trial, self._free_number(trial))

    def claim_file(self, trial: str) -> Path:
        with self._lock:
            n = self._free_number(trial)
            self.counters[trial] = n + 1
            path = self._candidate(trial, n)
            path.parent.mkdir(parents=True, exist_ok=True)
            self.save()
            return path

    def next_number(self, trial: str) -> int:
        return self._free_number(trial)

    def set_counter(self, trial: str, n: int) -> None:
        """Requested next number; existing files are still skipped (never overwritten)."""
        self.counters[trial] = max(1, int(n))

    def reset_counter(self, trial: str) -> None:
        self.counters[trial] = 1

    def add_trial_type(self, name: str) -> None:
        name = _safe_name(name)
        if name not in self.trial_types:
            self.trial_types.append(name)

    # ---- metadata ----------------------------------------------------------
    def snapshot(self) -> dict:
        return copy.deepcopy(self.metadata)

    def update(self, md: dict, sample_index: int | None = None) -> list[str]:
        """Replace metadata; returns 'group.key' names that changed (logged as an event)."""
        changed = []
        for g, vals in md.items():
            if not isinstance(vals, dict):
                continue
            old = self.metadata.get(g, {})
            for k, v in vals.items():
                if str(old.get(k, "")) != str(v):
                    changed.append(f"{g}.{k}")
            if g == "custom":
                for k in old:
                    if k not in vals:
                        changed.append(f"{g}.{k}")
        self.metadata = merge_metadata(empty_metadata(), md)
        if changed:
            self.add_event("Metadata changed", ", ".join(changed[:12]), sample_index)
        return changed

    def new_pipette(self) -> int:
        self.metadata = inherit_for_new_pipette(self.metadata)
        self.counters = {}
        return self.pipette

    def save(self) -> None:
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        exp = {k: v for k, v in self.metadata.items() if k != "pipette"}
        (folder.parent / "experiment.json").write_text(json.dumps(exp, indent=2, ensure_ascii=False), encoding="utf-8")
        pip = {"pipette": self.metadata.get("pipette", {}), "counters": self.counters}
        (folder / "pipette.json").write_text(json.dumps(pip, indent=2, ensure_ascii=False), encoding="utf-8")

    # ---- events ----------------------------------------------------------
    def add_event(self, kind: str, description: str = "", sample_index: int | None = None,
                  recording: str | None = None, extra: dict | None = None) -> dict:
        ev = {
            "id": uuid.uuid4().hex[:10],
            "type": kind,
            "wall_time": _dt.datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "sample_index": sample_index,
            "experiment": self.experiment_id,
            "pipette": self.pipette,
            "recording": recording,
            "description": description,
        }
        if extra:
            ev.update(extra)
        with self._lock:
            self.events.append(ev)
            self._append_jsonl("events.jsonl", ev)
        return ev

    def log_protocol_run(self, record: dict) -> None:
        with self._lock:
            self._append_jsonl("protocol_runs.jsonl", record)

    def _append_jsonl(self, name: str, obj: dict) -> None:
        try:
            folder = self.folder()
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / name, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass  # event remains in memory; disk problems are reported by the recorder
