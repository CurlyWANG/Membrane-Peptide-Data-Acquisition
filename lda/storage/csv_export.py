"""Background CSV export of one recording. The target file appears only when it is complete."""
import ctypes
import logging
import os
import secrets
import sys
import threading
import time
from pathlib import Path

from .tdms_reader import ExportCancelled, RecordingFile

log = logging.getLogger(__name__)
CHUNK_ROWS = 500_000
ACQUIRING_CHUNK_ROWS = 20_000       # about 20 ms of formatting, so other threads get their turn in between
REST = 1.                           # pause after such a chunk, relative to the time it took
THREAD_MODE_BACKGROUND_BEGIN, THREAD_MODE_BACKGROUND_END = 0x00010000, 0x00020000


def _background_thread(on):
    """Give the calling thread low CPU and disk priority (Windows). Says nothing about Python's own lock."""
    if sys.platform != "win32":
        return
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentThread.restype = wintypes.HANDLE
    kernel32.SetThreadPriority.argtypes = wintypes.HANDLE, ctypes.c_int
    if not kernel32.SetThreadPriority(kernel32.GetCurrentThread(),
                                      THREAD_MODE_BACKGROUND_BEGIN if on else THREAD_MODE_BACKGROUND_END):
        log.warning("Could not change the priority of the CSV export (error %d)", ctypes.get_last_error())


class CsvExportJob:
    """Writes channels of `source`, samples [start, end), to `target` through a temporary file beside it.

    run() belongs on a worker thread and returns the number of rows. It raises ExportCancelled after cancel(),
    or OSError with a text for the operator. In both cases the temporary file is gone and an existing target
    is as it was. acquiring() tells whether data is being acquired; the export then works in small steps.
    """

    def __init__(self, source, target, refs, start, end, acquiring=lambda: False):
        self.source, self.target = Path(source), Path(target)
        self.refs, self.start, self.end = refs, start, end
        self.acquiring = acquiring
        self.fraction = 0.
        self.future = None                  # set by the owner of the worker thread
        self._stop = threading.Event()
        self._gentle = False
        self._chunk_started = 0.

    def cancel(self):
        self._stop.set()

    @property
    def cancelled(self):
        return self._stop.is_set()

    def run(self):
        if self.target.resolve() == self.source.resolve():
            raise OSError("Choose another name. This is the recording itself.")
        part = self.target.with_name(f"{self.target.name}.{secrets.token_hex(4)}.part")
        try:
            with RecordingFile(self.source) as rec, open(part, "x", encoding="utf-8", newline="") as fh:
                rows = rec.write_csv(fh, self.refs, self.start, self.end, self._chunk, self._stop.is_set, self._progress)
                fh.flush()
                os.fsync(fh.fileno())
            if self.cancelled:
                raise ExportCancelled()
            try:
                os.replace(part, self.target)
            except PermissionError as exc:
                raise OSError(f"{self.target.name} is in use. Close the file in other programs and export again.") from exc
            return rows
        finally:
            self._set_gentle(False)
            try:
                part.unlink(missing_ok=True)
            except OSError:
                log.warning("Could not delete %s", part, exc_info=True)

    def _chunk(self):
        self._set_gentle(bool(self.acquiring()))
        self._chunk_started = time.perf_counter()
        return ACQUIRING_CHUNK_ROWS if self._gentle else CHUNK_ROWS

    def _progress(self, rows, total):
        self.fraction = rows / total
        if self._gentle:
            self._stop.wait(REST * (time.perf_counter() - self._chunk_started))

    def _set_gentle(self, on):
        if on != self._gentle:
            self._gentle = on
            try:
                _background_thread(on)
            except Exception:           # never at the cost of the export or of deleting its temporary file
                log.warning("Could not change the priority of the CSV export", exc_info=True)
