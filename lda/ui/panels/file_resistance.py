"""Resistance of each I–V recording in the Data page list, with the estimator and the conditions of the report."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import logging

from PySide6.QtCore import QObject, QTimer, Signal

from ...reports.observations import command_channel, iv_estimate
from ...storage.tdms_reader import RecordingFile

log = logging.getLogger(__name__)
NOT_AVAILABLE = "—"


@dataclass(frozen=True)
class ResistanceCell:
    text: str                       # "2.05 GΩ" or "—"
    method: str = ""                # "Linear I–V fit" or "Final step estimate"
    reason: str = ""                # why there is no value
    estimate: bool = False          # the final step instead of a fit over the whole I–V
    resistance_ohm: float | None = None


def computed(row):
    """The condition of the report, finished I–V recordings without a data problem, and no missing samples."""
    return row.trial == "IV" and row.status in ("completed", "external") and not row.fault


def resistance_for(path) -> ResistanceCell:
    with RecordingFile(path) as rec:
        # Same channel choice as recording() in reports/experiment.py. test_file_resistance.py compares both results.
        by_role = {str(c.props.get("role") or c.name).lower(): c for c in rec.channels
                   if c.group == "Raw" and c.length and c.rate > 0}
        display, snapshot = iv_estimate(rec, command_channel(rec), by_role.get("current"))
        result = snapshot()
    if display is None:
        return ResistanceCell(NOT_AVAILABLE, reason=str(result["reason"]))
    text, method = display
    return ResistanceCell(text, method.en, estimate=result["method"] == "final_step",
                          resistance_ohm=result["resistance_ohm"])


class FileResistance(QObject):
    """Works through the listed files one at a time on its own thread. Takes no new file while `paused()`."""
    ready = Signal(object, object)          # path, cell

    def __init__(self, parent, paused, shown_folders):
        super().__init__(parent)
        self.paused, self.shown_folders = paused, shown_folders
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="File-resistance")
        self.timer = QTimer(self, interval=50, timeout=self._poll)
        self.cache = {}                     # path -> ((modified, size), cell)
        self.queue = {}                     # path -> (modified, size), in list order
        self.future = None
        self.running = None                 # path and key of the file being computed

    def request(self, rows):
        """Replace the queue with rows. Returns {path text: cell} for the results that are still valid."""
        known, self.queue = {}, {}
        for row in rows:
            if not computed(row):
                continue
            key = row.modified, row.size
            cached = self.cache.get(row.path)
            if cached and cached[0] == key:
                known[str(row.path)] = cached[1]
            elif self.running != (row.path, key):
                self.queue[row.path] = key
        if self.queue:
            self.timer.start()
        return known

    def _poll(self):
        if self.future is not None:
            if not self.future.done():
                return
            (path, key), self.running = self.running, None
            future, self.future = self.future, None
            try:
                cell = future.result()
            except Exception as exc:        # a damaged file can fail in many ways inside nptdms
                log.warning("Could not estimate the resistance of %s", path, exc_info=True)
                cell = ResistanceCell(NOT_AVAILABLE, reason=f"Cannot read this file: {exc or type(exc).__name__}")
            self.cache[path] = key, cell
            if path not in self.queue:      # queued again: the file changed in the meantime
                self.ready.emit(path, cell)
        if not self.queue:
            self.timer.stop()
        elif not self.paused():
            folders = self.shown_folders()
            path = next((p for p in self.queue if p.parent in folders), next(iter(self.queue)))
            self.running = path, self.queue.pop(path)
            self.future = self.worker.submit(resistance_for, path)

    def cancel(self):
        """Drop the waiting files. The running one finishes by itself."""
        self.queue = {}

    def shutdown(self):
        self.timer.stop()
        self.cancel()
        self.worker.shutdown(wait=False, cancel_futures=True)
