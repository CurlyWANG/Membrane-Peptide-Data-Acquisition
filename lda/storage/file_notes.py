"""File-level notes made during acquisition. The pipette event log is authoritative."""
from dataclasses import dataclass
import json
import struct
from pathlib import Path

from nptdms import TdmsFile

from .recording_paths import pipette_number
from .report_files import journal_dir, journal_lock, journal_paths, safe_name

ACQUISITION_NOTE = "Acquisition file note"
_NOTE_BYTES = ACQUISITION_NOTE.encode()


def is_legacy_file_note(event: dict) -> bool:
    return (event.get("type") == "Note" and bool(event.get("recording"))
            and event.get("source", "user") == "user" and event.get("note_kind", "acquisition") == "acquisition")


def apply_file_note(notes: dict[str, str], event: dict) -> None:
    name, text = event.get("recording"), event.get("description")
    if not isinstance(name, str) or not name or not isinstance(text, str):
        return
    if event.get("type") == ACQUISITION_NOTE:
        notes[name] = text
    elif is_legacy_file_note(event) and text:
        # Older Add event → Note entries are individual observations rather than revisions.
        notes[name] = " · ".join(filter(None, (notes.get(name), text)))


@dataclass(frozen=True)
class NoteTarget:
    path: Path
    experiment: str
    pipette: int

    @property
    def folder(self) -> Path:
        """The pipette folder, which names the event log. Recordings may also be in its Data subfolder."""
        parent = self.path.parent
        return parent.parent if parent.name == "Data" and pipette_number(parent.parent) is not None else parent


def report_shows_notes(target: NoteTarget, root: Path) -> bool:
    """Whether the report of the experiment in root looks at the pipette folder of this file."""
    try:
        info = json.loads((root / "experiment.json").read_text(encoding="utf-8"))
        return target.folder.parent == root or info.get("pipette_layout") == "siblings"
    except (OSError, ValueError, AttributeError):
        return False


def read_file_notes(target: NoteTarget, root=None) -> dict[str, str]:
    notes = {}
    seen = set()
    folder = target.folder
    if root is None:
        flat_root = folder.parent / safe_name(target.experiment)
        root = flat_root if journal_dir(folder, flat_root).is_dir() else folder.parent
    with journal_lock:
        for path in journal_paths(folder, "events.jsonl", root):
            with path.open("rb") as stream:
                for line in stream:
                    if _NOTE_BYTES not in line and b'"Note"' not in line:
                        continue
                    try:
                        event = json.loads(line)
                    except (ValueError, UnicodeError):
                        continue
                    if not isinstance(event, dict) or event.get("type") not in (ACQUISITION_NOTE, "Note"):
                        continue
                    if event.get("experiment") != target.experiment or event.get("pipette") != target.pipette:
                        continue
                    event_id = event.get("id")
                    if event_id:
                        if event_id in seen:
                            continue
                        seen.add(event_id)
                    apply_file_note(notes, event)
    return notes


def latest_saved_recording(folder: Path, experiment: str, pipette: int) -> NoteTarget | None:
    """Recover the most recent file for this experiment after restarting LDA."""
    candidates = {folder: pipette}
    for manifest in folder.parent.glob("*/pipette.json"):
        if manifest.parent != folder:
            try:
                info = json.loads(manifest.read_text(encoding="utf-8"))
                candidates[manifest.parent] = int(info["pipette"]["number"])
            except (OSError, ValueError, KeyError, TypeError):
                continue
    recordings = []
    for directory, number in candidates.items():
        for path in directory.glob("*.tdms"):
            try:
                key = (path.stat().st_mtime_ns, path.name)
            except FileNotFoundError:
                continue
            recordings.append((key, path, number))
    for _, path, number in sorted(recordings, reverse=True):
        # Custom folder patterns can put two experiments under the same parent.
        try:
            props = TdmsFile.read_metadata(path).properties
            metadata = json.loads(props.get("metadata_json") or "{}")
            owner = metadata.get("experiment", {}).get("id")
            if owner and owner != experiment:
                continue
            if not owner and path.parent != folder:
                continue
            number = int(metadata.get("pipette", {}).get("number") or number)
        except (OSError, EOFError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, struct.error):
            if path.parent != folder:
                continue
        return NoteTarget(path, experiment, number)
    return None
