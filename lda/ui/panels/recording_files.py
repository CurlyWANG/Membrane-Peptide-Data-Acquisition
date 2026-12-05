"""Read recording headers and group pipette directories without blocking acquisition controls."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
import json
import struct
from pathlib import Path

from nptdms import TdmsFile
from PySide6.QtCore import QObject, QTimer, Signal


@dataclass(frozen=True)
class FileSummary:
    path: Path
    trial: str
    label: str
    duration: float | None
    size: int
    modified: float

    @property
    def clock(self):
        return datetime.fromtimestamp(self.modified).strftime("%H:%M")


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
            folders.update(path for path in root.glob("Pipette-*") if path.is_dir())
        folders.add(current)
        for folder in sorted(folders):
            files = []
            for path in folder.glob("*.tdms"):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                key = (stat.st_mtime_ns, stat.st_size)
                cached = self.cache.get(path)
                if cached and cached[0] == key:
                    files.append(cached[1])
                    continue
                trial = label = ""
                duration = None
                try:
                    with TdmsFile.open(str(path)) as file:
                        props = file.properties
                        trial, label = props.get("trial_type", ""), props.get("trial_label", "")
                        if props.get("sample_rate") and "sample_count" in props:
                            duration = props["sample_count"] / props["sample_rate"]
                except (OSError, ValueError, KeyError, RuntimeError, EOFError, struct.error):
                    pass  # External or in-progress file; filesystem details still apply.
                row = FileSummary(path, trial, label, duration, stat.st_size, stat.st_mtime)
                self.cache[path] = key, row
                files.append(row)
            groups[folder] = sorted(files, key=lambda row: row.modified, reverse=True)
        return current, root, experiments, groups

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
