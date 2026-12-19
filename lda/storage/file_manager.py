"""Experiment Manager: folder layout, automatic file naming, counters and event log.

Default layout (configurable patterns):
    <data root>/<experiment id>/Pipette-01/0000-IV-000.tdms
                                          pipette.json
                              Reports/Logs/<pipette directory>/{events,protocol_runs}.jsonl
                              Reports/<experiment name> Report.html
                              experiment.json
Simulated recordings get a "-SIM" suffix and default to a separate data root.
Existing files are never overwritten: the next free number is always used.
"""
from __future__ import annotations

import copy
import datetime as _dt
import json
import logging
import os
import re
import sqlite3
from contextlib import closing
import threading
import time
import uuid
from pathlib import Path

from .folder_correction import Correction, recover_logs, retry_requested
from .recording_paths import pipette_number, recording_paths
from .report_files import experiment_root, journal_dir, journal_lock, safe_name as _safe_name
from .metadata import empty_metadata, inherit_for_new_pipette, merge_metadata
from .file_notes import ACQUISITION_NOTE, NoteTarget, is_legacy_file_note, read_file_notes

log = logging.getLogger(__name__)

DEFAULT_TRIAL_TYPES = ["IV", "AP", "EP", "LT", "DT"]
TRIAL_NAMES = {"AP": "Approach", "LT": "Lift", "DT": "Detection"}
EVENT_TYPES = ["Pipette immersed", "Membrane formed", "Peptide added", "Voltage changed",
               "Image captured", "Membrane breakdown", "Note"]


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


class ExperimentManager:
    def __init__(self, data_root: Path, simulated: bool = False, *, amplifier_snapshot=None):
        self.data_root = Path(data_root)
        self.media_roots: dict[str, str] = {}
        self.simulated = simulated
        self.amplifier_snapshot = amplifier_snapshot
        self.metadata = empty_metadata()
        self.trial_types = list(DEFAULT_TRIAL_TYPES)
        self.trial_label = ""
        self._counter_folder = None
        self._folders = {}
        self.counters: dict[str, int] = {}
        self.folder_pattern = "{experiment}/Pipette-{pipette:02d}"
        self.file_pattern = "{trial}-{n:03d}"
        self.events: list[dict] = []
        self._file_notes = {}
        self._lock = threading.RLock()
        self._corrections: dict[Path, Correction] = {}
        self._split_logs = {}
        self._moved = {}
        self.rename_ready = lambda: True
        self.before_rename = lambda folder: True
        self.after_rename = lambda old, actual, error: None
        self.rename_error = ""
        # Unclaimed pipettes share their experiment's next recording destination.
        self._pending: dict[tuple[Path, str], list[tuple[str, bytes]]] = {}
        self._recorded: set[Path] = set()
        # Journal lines (events, protocol runs) that could not be written yet, oldest first. They are
        # written as soon as their folder is reachable again; a copy goes to the program log folder.
        self._unsaved: list[tuple[Path, bytes]] = []
        self.journal_error = ""
        self._journal_retry_at = 0.0          # an unreachable disk is tried at most every few seconds
        self.journal_fallback: Path | None = None

    # ---- state persistence (across program restarts) -------------------
    def state(self) -> dict:
        return {"data_root": str(self.data_root), "media_roots": self.media_roots.copy(), "metadata": self.metadata, "trial_types": self.trial_types,
                "counter_folder": self._counter_folder, "counters": self.counters, "folder_pattern": self.folder_pattern,
                "file_pattern": self.file_pattern}

    def restore(self, d: dict) -> None:
        if not d:
            return
        self.data_root = Path(d.get("data_root", self.data_root))
        self.media_roots = dict(d.get("media_roots") or {})
        self.metadata = merge_metadata(empty_metadata(), d.get("metadata", {}))
        self.trial_types = d.get("trial_types") or list(DEFAULT_TRIAL_TYPES)
        self.counters = {k: int(v) for k, v in (d.get("counters") or {}).items()}
        self._counter_folder = d.get("counter_folder")
        fp, fl = d.get("folder_pattern", self.folder_pattern), d.get("file_pattern", self.file_pattern)
        if not validate_patterns(fp, fl):
            self.folder_pattern, self.file_pattern = fp, fl
        if self.counters and self._counter_folder is None:
            self._counter_folder = str(self.folder())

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

    @property
    def custom_media_root(self) -> str:
        return self.media_roots.get("sim" if self.simulated else "real", "")

    def set_media_root(self, folder: str) -> None:
        key = "sim" if self.simulated else "real"
        if folder:
            self.media_roots[key] = str(Path(folder).expanduser().absolute())
        else:
            self.media_roots.pop(key, None)

    def media_index(self, experiment_id: str | None = None) -> Path:
        root = self.data_root.absolute()
        media = Path(self.custom_media_root) if self.custom_media_root else root.parent / (root.name + "-Media")
        return media / _safe_name(experiment_id or self.experiment_id) / "media_index.sqlite"

    def report_root(self, folder=None, experiment=None):
        return experiment_root(folder or self.folder(), experiment or self.experiment_id, self.data_root)

    def _base_folder(self, experiment=None) -> Path:
        rel = self.folder_pattern.format(experiment=_safe_name(experiment or self.experiment_id), pipette=self.pipette)
        return self.data_root / Path(*[_safe_name(p) for p in Path(rel).parts])

    def _concentration(self) -> str:
        peptide = self.metadata["peptide"]
        value = str(peptide.get("concentration", "")).strip()
        unit = str(peptide.get("unit", "")).strip()
        if value and unit and re.fullmatch(r"[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?", value):
            return f"{value} {unit}"
        return value

    def _has_recording(self, folder: Path) -> bool:
        # Remember known destinations even while their volume is disconnected.
        if folder in self._recorded:
            return True
        if ((folder / "pipette.json").is_file() or (folder / ".recording-order.sqlite").is_file()
                or next(recording_paths(folder), None) is not None):
            self._recorded.add(folder)
            return True
        return False

    def folder(self) -> Path:
        base = self._base_folder()
        if base in self._folders:
            return self._folders[base]
        # Reopen the same pipette after restart, including older plain folders.
        if base.parent.is_dir():
            for path in sorted(base.parent.iterdir()):
                if path != base and not path.name.startswith(base.name + "__"):
                    continue
                if path.is_dir() and (self._has_recording(path) or (path / "images").is_dir()):
                    self._folders[base] = path
                    root = self.report_root(path)
                    with journal_lock:
                        recovered = recover_logs(base, path, root)
                        if recovered != journal_dir(path, root):
                            self._split_logs[path] = recovered
                    return path
        return self._desired_folder(base)

    def _desired_folder(self, base):
        md = self.metadata
        program = str(md["pipette"].get("program", "")).strip()
        solution = " ".join(str(md["electrolyte"].get(k, "")).strip()
                            for k in ("concentration", "composition")).strip()
        peptide = f'{md["peptide"].get("type", "")} {self._concentration()}'.strip()
        if program and not program.lower().startswith("program "):
            program = f"Program {program}"
        fields = [program, solution, md["lipid"].get("type"), peptide]
        suffix = "__".join(_safe_name(v) for v in fields if v)
        return base.with_name(base.name + "__" + suffix) if suffix else base

    def _numbers(self, folder, trial, db=None):
        errors = validate_patterns(self.folder_pattern, self.file_pattern)
        if errors:
            raise ValueError(errors[0])
        sequence = 0
        display = TRIAL_NAMES.get(trial, trial)
        n = self.counters.get(trial, 0) if self._counter_folder == str(folder) else 0
        if db is not None:
            sequence = db.execute("SELECT COALESCE(MAX(seq)+1,0) FROM claims").fetchone()[0]
            used = {r[0] for r in db.execute("SELECT number FROM claims WHERE trial=?", (display,))}
        else:
            used = set()
        legacy = 0
        for path in folder.glob("*.tdms"):
            stem = path.stem.removesuffix("-SIM")
            match = re.match(r"^(\d{4,})-(.+)$", stem)
            if match:
                sequence = max(sequence, int(match[1]) + 1)
                stem = match[2]
            else:
                legacy += 1
            for prefix in (trial, display):
                match = re.fullmatch(re.escape(prefix) + r"(?: .*)?-(\d+)", stem)
                if match:
                    used.add(int(match[1]))
        while n in used:
            n += 1
        return max(sequence, legacy), n

    def _next(self, folder, trial, db=None):
        seq, number = self._numbers(folder, trial, db)
        name = TRIAL_NAMES.get(trial, trial)
        parts = [name]
        if name == "Detection":
            concentration = self._concentration()
            parts.append(re.sub(r"[µμ]M$", "uM", concentration))
            parts.append(str(self.metadata["peptide"].get("type") or "").strip())
        parts.append(self.trial_label.strip())
        caption = " ".join(v for v in parts if v)
        stem = _safe_name(self.file_pattern.format(trial=caption, n=number, pipette=self.pipette,
                                                   experiment=self.experiment_id))
        suffix = "-SIM" if self.simulated else ""
        return folder / f"{seq:04d}-{stem}{suffix}.tdms", seq, number

    def set_patterns(self, folder_pattern: str, file_pattern: str) -> None:
        errs = validate_patterns(folder_pattern, file_pattern)
        if errs:
            raise ValueError("\n".join(errs))
        self.folder_pattern, self.file_pattern = folder_pattern, file_pattern

    def next_file(self, trial: str) -> Path:
        return self._preview(trial)[0]

    def _preview(self, trial):
        folder = self.folder()
        ledger = folder / ".recording-order.sqlite"
        if ledger.exists():
            with closing(sqlite3.connect(ledger)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='claims'").fetchone():
                    return self._next(folder, trial, db)
        return self._next(folder, trial)

    def claim_file(self, trial: str, *, save_metadata=True) -> Path:
        with self._lock:
            folder = self.folder()
            folder.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(folder / ".recording-order.sqlite")) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS claims (seq INTEGER PRIMARY KEY, trial TEXT, number INTEGER)")
                path, seq, n = self._next(folder, trial, db)
                db.execute("INSERT INTO claims VALUES (?, ?, ?)", (seq, TRIAL_NAMES.get(trial, trial), n))
            self._folders[self._base_folder()] = folder
            self.set_counter(trial, n + 1)
            self._recorded.add(folder)
            destination = self._split_logs.get(folder) or journal_dir(folder, self.report_root(folder))
            self._flush_pending(self.experiment_id, destination)
            if save_metadata:
                self.save()
            return path

    def next_number(self, trial: str) -> int:
        return self._preview(trial)[2]

    def set_counter(self, trial: str, n: int) -> None:
        folder = str(self.folder())
        if self._counter_folder != folder:
            self.counters.clear()
            self._counter_folder = folder
        self.counters[trial] = max(0, int(n))

    def reset_counter(self, trial: str) -> None:
        self.set_counter(trial, 0)

    def add_trial_type(self, name: str) -> None:
        name = _safe_name(name)
        if name not in self.trial_types:
            self.trial_types.append(name)

    # ---- metadata ----------------------------------------------------------
    def snapshot(self) -> dict:
        return copy.deepcopy(self.metadata)

    def recording_metadata(self) -> dict:
        md = self.snapshot()
        if self.amplifier_snapshot is not None:
            md["amplifier"] = self.amplifier_snapshot()
        return md

    def select_experiment(self, name: str, sample_index: int | None = None) -> None:
        """Restore the last claimed pipette before emitting a single toolbar edit."""
        base = self._base_folder(name)
        root = self.report_root(base, name)
        latest = None
        for manifest in base.parent.glob("*/pipette.json"):
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                if data.get("experiment_id", name if base.parent == root else None) != name:
                    continue
                candidate = manifest.stat().st_mtime_ns, int(data["pipette"]["number"])
            except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
                continue
            if latest is None or candidate > latest:
                latest = candidate
        # Legacy nested recordings can predate pipette.json. A flat folder
        # without its manifest cannot be attributed to a particular experiment.
        if latest is None and base.parent == root:
            for folder in root.glob("*"):
                number = pipette_number(folder)
                if number is None or (folder / "pipette.json").exists():
                    continue
                try:
                    if next(recording_paths(folder), None) is not None:
                        latest = max(latest or (0, 0), (folder.stat().st_mtime_ns, number))
                except OSError:
                    continue
        md = self.snapshot()
        md["experiment"]["id"] = name
        # Empty directories and old event-only journals do not identify a recorded pipette.
        md["pipette"]["number"] = latest[1] if latest else 1
        self.counters.clear()
        self._counter_folder = None
        self.update(md, sample_index)

    def update(self, md: dict, sample_index: int | None = None) -> list[str]:
        """Replace metadata; returns 'group.key' names that changed (logged as an event)."""
        base = self._base_folder()
        identity = self.experiment_id, self.pipette
        before = self.folder()
        previous = self._desired_folder(base)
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
        if base != self._base_folder():
            self.trial_label = ""
        if changed:
            self.add_event("Metadata changed", ", ".join(changed[:12]), sample_index,
                           extra={"fields": changed.copy()})
        if identity == (self.experiment_id, self.pipette) and base == self._base_folder() and self._has_recording(before):
            desired = self._desired_folder(base)
            root = self.report_root(before)
            if desired.name == before.name:
                self._corrections.pop(base, None)
            elif previous.name != desired.name or retry_requested(
                    self._split_logs.get(before) or journal_dir(before, root), desired.name):
                self._corrections[base] = Correction(base, before, desired, root,
                                                     self.experiment_id, self.pipette, self.media_index())
                self.flush_corrections()
        return changed

    @property
    def corrections_pending(self):
        return bool(self._corrections)

    def flush_corrections(self):
        """UI thread only. Keep the latest correction per pipette until the writer drains."""
        for base, change in list(self._corrections.items()):
            if not self.rename_ready() or not self.before_rename(change.old):
                return
            del self._corrections[base]
            with self._lock, journal_lock:
                if change.old in self._split_logs:
                    actual = change.old
                    error = f"Logs are still in {self._split_logs[actual]}. Close programs using them and restart LDA."
                else:
                    actual, error = change.move()
                self.rename_error = error
                old = change.old
                fields = dict(experiment=change.experiment, pipette=change.pipette,
                              old_name=old.name, new_name=actual.name, reason="correction")
                if error:
                    fields.update(error=error, requested_name=change.new.name)
                if actual.name != old.name:
                    if error:
                        fields["split_logs"] = True
                        self._split_logs[actual] = journal_dir(old, change.root)
                    self._relocate(change)
                self.add_event("Folder renamed", f"{old.name} → {actual.name}", extra=fields, folder=actual)
            self.after_rename(old, actual, error)

    def _relocate(self, change):
        old, new = change.old, change.new
        self._folders[change.base] = new
        self._recorded.discard(old)
        self._recorded.add(new)
        if old != new:  # Windows paths compare equal on case-only corrections.
            self._moved = {k: new if v == old else v for k, v in self._moved.items() if k != new}
            self._moved[old] = new
        if self._counter_folder == str(old):
            self._counter_folder = str(new)
        self._file_notes = {(new if folder == old else folder, exp, pip): notes
                            for (folder, exp, pip), notes in self._file_notes.items()}
        source = journal_dir(old, change.root)
        target = self._split_logs.get(new) or journal_dir(new, change.root)
        self._unsaved = [(target / path.name if path.parent == source else path, line)
                         for path, line in self._unsaved]
        from .media_index import relocate_recordings
        try:
            relocate_recordings(change.index, change.experiment, change.pipette, old, new)
        except (OSError, sqlite3.Error):
            log.exception("Could not update TDMS references in %s", change.index)

    def new_pipette(self) -> int:
        self.trial_label = ""
        self.metadata = inherit_for_new_pipette(self.metadata)
        self.counters = {}
        return self.pipette

    def save(self) -> None:
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        exp = {k: v for k, v in self.recording_metadata().items() if k != "pipette"}
        root = self.report_root(folder)
        root.mkdir(parents=True, exist_ok=True)
        if root != folder.parent:
            exp["pipette_layout"] = "siblings"
        (root / "experiment.json").write_text(json.dumps(exp, indent=2, ensure_ascii=False), encoding="utf-8")
        pip = {"experiment_id": self.experiment_id, "pipette": self.metadata.get("pipette", {}), "counters": self.counters}
        (folder / "pipette.json").write_text(json.dumps(pip, indent=2, ensure_ascii=False), encoding="utf-8")

    # ---- events ----------------------------------------------------------
    def _notes_for(self, target: NoteTarget) -> dict[str, str]:
        key = (target.path.parent, target.experiment, target.pipette)
        if key not in self._file_notes:
            self._file_notes[key] = read_file_notes(target, self.report_root(target.path.parent, target.experiment))
        return self._file_notes[key]

    def file_note(self, target: NoteTarget) -> str:
        return self._notes_for(target).get(target.path.name, "")

    def set_file_note(self, target: NoteTarget, text: str) -> dict | None:
        notes = self._notes_for(target)
        if notes.get(target.path.name, "") == text:
            return None
        if not target.path.is_file():
            raise FileNotFoundError(f"Recording is unavailable: {target.path}")
        event = self.add_event(ACQUISITION_NOTE, text, recording=target.path.name,
                               extra={"experiment": target.experiment, "pipette": target.pipette,
                                      "source": "user", "note_kind": "acquisition"},
                               folder=target.path.parent, require_saved=True)
        notes[target.path.name] = text
        return event

    def add_event(self, kind: str, description: str = "", sample_index: int | None = None,
                  recording: str | None = None, extra: dict | None = None, *, folder: Path | None = None,
                  require_saved: bool = False) -> dict:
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
            self._append_jsonl("events.jsonl", ev, folder, require_saved=require_saved)
            self.events.append(ev)
            if is_legacy_file_note(ev):
                self._file_notes.pop((folder or self.folder(), ev["experiment"], ev["pipette"]), None)
        return ev

    def log_protocol_run(self, record: dict) -> None:
        with self._lock:
            self._append_jsonl("protocol_runs.jsonl", record)

    def _flush_pending(self, experiment: str, destination: Path) -> None:
        """Drain in arrival order under the same lock as the following claim or append."""
        for name, line in self._pending.pop((self.data_root, experiment), ()):
            self._append_line(destination / name, line)

    def _append_jsonl(self, name: str, obj: dict, folder: Path | None = None, *, require_saved=False) -> None:
        """Append one journal line. Callers hold self._lock.

        Durable notes raise on failure. Other lines wait for the first claim
        or, for an established destination, enter the disk retry queue on error.
        """
        folder = self._moved.get(folder, folder) if folder else self.folder()
        line = (json.dumps(obj, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        experiment = obj.get("experiment") or self.experiment_id
        if not require_saved and not self._has_recording(folder):
            key = self.data_root, experiment
            self._pending.setdefault(key, []).append((name, line))
            self._fallback({"pending": name, "entry": line.decode("utf-8").rstrip("\n")})
            log.info("Pending %s: %s", name, line.decode("utf-8").rstrip())
            return
        destination = self._split_logs.get(folder) or journal_dir(folder, self.report_root(folder, experiment))
        self._flush_pending(experiment, destination)
        self._append_line(destination / name, line, require_saved)

    def _append_line(self, path: Path, line: bytes, require_saved=False) -> None:
        # A durable note must not overtake an earlier entry during disk recovery.
        urgent = require_saved and any(held == path for held, _ in self._unsaved)
        if self._unsaved and (urgent or time.monotonic() >= self._journal_retry_at):
            self._retry_unsaved()
        if any(held == path for held, _ in self._unsaved):
            if require_saved:
                raise OSError(f"Earlier events still waiting for {path}: {self.journal_error}")
            self._hold(path, line, None)
            return
        try:
            self._write_journal(path, line, require_saved)
        except OSError as exc:
            if require_saved:
                raise
            self._hold(path, line, exc)

    @staticmethod
    def _write_journal(path: Path, line: bytes, durable: bool) -> None:
        with journal_lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a+b" if durable else "ab") as fh:
                if durable and fh.tell():
                    # Separate a partial entry left by an interrupted write from the new one.
                    fh.seek(-1, os.SEEK_END)
                    if fh.read(1) != b"\n":
                        line = b"\n" + line
                fh.write(line)
                if durable:
                    fh.flush()
                    os.fsync(fh.fileno())

    @property
    def unsaved_entries(self) -> int:
        return len(self._unsaved)

    def retry_unsaved(self, force: bool = False) -> int:
        """Try again to write journal entries that failed earlier. Returns how many are still waiting."""
        with self._lock:
            if self._unsaved and (force or time.monotonic() >= self._journal_retry_at):
                self._retry_unsaved()
            return len(self._unsaved)

    def _hold(self, path: Path, line: bytes, exc: OSError | None) -> None:
        self._unsaved.append((path, line))
        if exc is not None:
            self._journal_retry_at = time.monotonic() + 5.0
            self.journal_error = f"{path}: {exc}"
            log.error("Could not write %s (%s). The entry is kept in memory and will be written when the "
                      "folder is available again; %d waiting.", path, exc, len(self._unsaved))
        self._fallback({"unsaved": str(path), "entry": line.decode("utf-8").rstrip("\n")})

    def _retry_unsaved(self) -> None:
        failed, kept, saved = set(), [], 0
        for path, line in self._unsaved:
            if path not in failed:
                try:
                    self._write_journal(path, line, True)
                    saved += 1
                    continue
                except OSError as exc:
                    failed.add(path)
                    self.journal_error = f"{path}: {exc}"
            kept.append((path, line))
        self._unsaved = kept
        self._journal_retry_at = time.monotonic() + 5.0
        if saved:
            log.warning("Wrote %d journal entries that could not be saved earlier; %d still waiting.", saved, len(kept))
            self._fallback({"recovered": saved, "still_waiting": len(kept)})
        if not kept:
            self.journal_error = ""

    def _fallback(self, record: dict) -> None:
        """Copy of unsaved entries beside the program log, in case LDA closes before the disk returns."""
        try:
            if self.journal_fallback is None:
                from ..paths import logs_dir
                self.journal_fallback = logs_dir() / "unsaved-journal-entries.jsonl"
            record = dict(record, time=_dt.datetime.now().astimezone().isoformat(timespec="milliseconds"))
            with self.journal_fallback.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            log.exception("Could not write the journal fallback file")
