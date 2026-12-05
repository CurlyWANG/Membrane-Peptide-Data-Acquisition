"""Locations shared by acquisition, note lookup and report export."""
from contextlib import suppress
from pathlib import Path
import re
import tempfile
import threading
from datetime import datetime

REPORTS = "Reports"
JOURNALS = ("events.jsonl", "protocol_runs.jsonl")
journal_lock = threading.RLock()


def safe_name(value):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(value)).strip().strip(".") or "Untitled"


def experiment_root(folder, experiment, data_root):
    # Flat naming patterns place the pipettes beside the experiment's report directory.
    return folder.parent / safe_name(experiment) if folder.parent == data_root else folder.parent


def journal_dir(folder, root=None):
    return (root or folder.parent) / REPORTS / "Logs" / folder.name


def journal_paths(folder, name, root=None):
    directory = journal_dir(folder, root)
    paths = sorted(directory.glob(f"legacy/*/{name}"))
    return paths + [p for p in (folder / name, directory / name) if p.is_file()]


def archive_legacy(folder, root):
    """Rename old journals on the same volume, keeping independent captures losslessly."""
    directory = journal_dir(folder, root)
    with journal_lock:
        old = [folder / name for name in JOURNALS if (folder / name).is_file()]
        if not old:
            return
        archive = directory / "legacy"
        archive.mkdir(parents=True, exist_ok=True)
        batch = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("%Y%m%d-%H%M%S-%f-"), dir=archive))
        try:
            for source in old:
                source.rename(batch / source.name)
        finally:
            with suppress(OSError):
                batch.rmdir()  # Only an empty batch can be removed.
