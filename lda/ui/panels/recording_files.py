"""Read recording headers and group pipette directories without blocking acquisition controls."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime
import json
import logging
import struct
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from ...reports.condition_display import condition_text
from ...storage.file_notes import NoteTarget, apply_file_note, read_file_notes
from ...storage.recording_paths import pipette_number, recording_paths
from ...storage.tdms_reader import RecordingFile, require_tdms

log = logging.getLogger(__name__)
CONDITION_GROUPS = ("peptide", "lipid", "electrolyte")


@dataclass(frozen=True)
class FileSummary:
    path: Path
    trial: str
    label: str
    duration: float | None
    size: int
    modified: float
    status: str = ""            # file_status of the header; "external" for other TDMS files, "" when unreadable
    integrity: str = ""
    issues: str = ""
    conditions: dict = field(default_factory=dict)      # group -> text, only for files that carry metadata
    alpha: str = ""
    experiment: str = ""
    pipette: int | None = None
    simulated: bool = False
    error: str = ""             # why the header could not be read
    error_detail: str = ""      # the reading library's own words
    no_samples: bool = False    # opens, but holds no sampled data
    short: str = ""             # what each channel holds, when samples are missing at the end
    note: str = ""

    @property
    def clock(self):
        return datetime.fromtimestamp(self.modified).strftime("%H:%M")

    @property
    def fault(self):
        """Short reason to distrust this file, or ""."""
        if self.error:
            return "unreadable"
        if self.no_samples:
            return "no samples"
        if self.short or self.status == "incomplete":
            return "incomplete"
        if self.integrity not in ("", "ok"):
            return self.integrity.replace("_", " ")
        return "with issues" if self.status == "completed_with_issues" else ""

    @property
    def details(self):
        """Everything known about the fault, for a tooltip."""
        return "\n".join(filter(None, (self.error, self.error_detail, self.short, self.issues)))


def _short_channels(channels, count):
    """'Channel lengths differ: Voltage 50,000, Current 24,900 (header 50,000)' when a channel ends early, or ''.

    LDA writes all channels in step, so different lengths mean that the end of the file is missing.
    The lengths come from the file's index: a cut file can hold fewer samples than it lists.
    """
    lengths = [ref.length for ref in channels]
    if not lengths or min(lengths) == max(lengths) >= (count or 0):
        return ""
    problem = "Channel lengths differ" if min(lengths) != max(lengths) else "Channels shorter than the header"
    return f"{problem}: " + ", ".join(f"{ref.name} {ref.length:,}" for ref in channels) + (
        f" (header {count:,})" if count else "")


def summarize(path, size, modified, rec) -> FileSummary:
    """What the header and the channel lengths say about a recording. The file is the authority, not its folder."""
    props = rec.props
    try:
        metadata = json.loads(props.get("metadata_json") or "{}")
    except (ValueError, TypeError):
        metadata = {}
    if not isinstance(metadata, dict):
        metadata = {}
    part = lambda key: value if isinstance(value := metadata.get(key), dict) else {}
    media = part("media")
    number = media.get("pipette") or part("pipette").get("number")
    rate, count = props.get("sample_rate"), props.get("sample_count")
    channels = [ref for ref in rec.channels if ref.group in ("Raw", "Command")] if rec.is_lda else []
    if rec.is_lda:                      # what can be read, not what the header promises
        readable = min((ref.length for ref in channels if ref.length), default=0)
    else:
        readable = count
    return FileSummary(
        path, str(props.get("trial_type", "")), str(props.get("trial_label", "")),
        readable / rate if rate and readable is not None else None, size, modified, rec.status,
        str(props.get("integrity", "")), str(props.get("issues", "")),
        {group: condition_text(group, part(group)).replace(" · ", " ") for group in CONDITION_GROUPS} if metadata else {},
        str(part("amplifier").get("alpha") or ""),
        str(media.get("experiment") or part("experiment").get("id") or ""),
        int(number) if str(number or "").isdecimal() else None, rec.simulated,
        no_samples=not any(ref.length for ref in rec.channels), short=_short_channels(channels, count))


def with_note_event(row, event):
    """The summary with its note brought up to date by an event-log entry; other files' entries change nothing."""
    if (event.get("recording"), event.get("experiment"), event.get("pipette")) != (
            row.path.name, row.experiment, row.pipette):
        return row
    notes = {row.path.name: row.note}
    apply_file_note(notes, event)
    return replace(row, note=notes[row.path.name])


class RecordingFiles(QObject):
    ready = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Recording-files")
        self.timer = QTimer(self, interval=50, timeout=self._finish)
        self.future = None
        self.pending = None
        self.cache = {}

    def load(self, current_folder, current_experiment, browse_folder=None, discover=False, archive_root=None):
        self.pending = (current_folder, current_experiment, browse_folder, discover, archive_root)
        self._start()

    def _start(self):
        if self.future is None and self.pending:
            args, self.pending = self.pending, None
            self.future = self.worker.submit(self._read, *args)
            self.timer.start()

    def _read(self, current, experiment, browse, discover, archive_root=None):
        archive_root = archive_root or current.parent
        root = browse or archive_root
        experiments = {archive_root: experiment}
        if discover and archive_root.parent.is_dir():
            for manifest in archive_root.parent.glob("*/experiment.json"):
                try:
                    info = json.loads(manifest.read_text(encoding="utf-8"))
                    experiments[manifest.parent] = info["experiment"]["id"]
                except (OSError, ValueError, KeyError, TypeError):
                    continue
            for candidate in archive_root.parent.iterdir():
                if candidate not in experiments and candidate.is_dir() and not candidate.name.startswith("."):
                    if any(pipette_number(p) is not None and next(recording_paths(p), None)
                           for p in candidate.glob("P*") if p.is_dir()):
                        experiments[candidate] = candidate.name
        groups = {}
        folders = {current} if root == archive_root else set()
        if discover:
            folders.update(p.parent for p in root.glob("*/pipette.json"))
            if (root / "experiment.json").is_file():
                try:
                    meta = json.loads((root / "experiment.json").read_text(encoding="utf-8"))
                    if meta.get("pipette_layout") == "siblings":
                        for manifest in root.parent.glob("*/pipette.json"):
                            if json.loads(manifest.read_text(encoding="utf-8")).get("experiment_id") == experiments.get(root):
                                folders.add(manifest.parent)
                except (OSError, ValueError):
                    pass
            folders.update(p for p in root.glob("P*") if p.is_dir() and pipette_number(p) is not None)
        folders.add(current)
        for folder in sorted(folders):
            files = []
            for path in recording_paths(folder):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                key = (stat.st_mtime_ns, stat.st_size)
                cached = self.cache.get(path)
                if cached and cached[0] == key:
                    files.append(cached[1])
                    continue
                try:
                    with path.open("rb") as stream:
                        require_tdms(stream)
                        with RecordingFile(path, stream=stream) as rec:
                            row = summarize(path, stat.st_size, stat.st_mtime, rec)
                except (OSError, ValueError, KeyError, TypeError, RuntimeError, EOFError, struct.error) as exc:
                    # Filesystem details still apply. A file being created can be unreadable for a moment.
                    detail = str(exc.__cause__ or "")
                    log.warning("Cannot read the header of %s: %s", path, detail or exc)
                    row = FileSummary(path, "", "", None, stat.st_size, stat.st_mtime,
                                      error=str(exc) or type(exc).__name__, error_detail=detail)
                self.cache[path] = key, row
                files.append(row)
            if discover:
                files = RecordingFiles._with_notes(files)
            groups[folder] = sorted(files, key=lambda row: row.modified, reverse=True)
        return current, root, experiments, groups

    @staticmethod
    def _with_notes(files):
        """Notes come from the event log, so they are read again even when the header is cached."""
        notes = {}
        for row in files:
            owner = row.experiment, row.pipette
            if None in owner or owner in notes:
                continue
            try:
                notes[owner] = read_file_notes(NoteTarget(row.path, *owner))
            except OSError:
                log.warning("Could not read the notes of %s", row.path.parent, exc_info=True)
                notes[owner] = {}
        return [replace(row, note=notes.get((row.experiment, row.pipette), {}).get(row.path.name, "")) for row in files]

    def _finish(self):
        if not self.future.done():
            return
        future, self.future = self.future, None
        self.timer.stop()
        if self.pending is None:
            try:
                result = future.result()
            except OSError:
                return
            self.ready.emit(result)
        self._start()

    def shutdown(self):
        self.timer.stop()
        self.pending = None
        self.worker.shutdown(wait=False, cancel_futures=True)
