"""Diagnostics written to the per-run hang log (logs/lda-YYYYMMDD-hang-PID.log):

* UI stalls: thread stacks and DAQ progress when the Qt event loop is blocked for 2 s.
* Acquisition stalls: thread stacks when the DAQ loop does not come round within its limit
  (StallWatch). Captured by CPython's native timer, so it works even while another thread
  holds the interpreter lock - the usual reason the DAQ thread cannot run.
* Native crashes: faulthandler writes the Python stacks of every thread before the process dies.
"""
from __future__ import annotations

import faulthandler
import logging
import os
import threading
import time
from datetime import datetime

log = logging.getLogger(__name__)
_active = None              # HangWatchdog of this process, if one is running
_acquisition_watch = False  # True while StallWatch owns faulthandler's one native timer


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _thread_names() -> str:
    return ", ".join(f"{t.ident:#x}={t.name}" for t in threading.enumerate() if t.ident)


class StallWatch:
    """Arm before each DAQ loop iteration; check() reports the iteration that just finished.

    A native timer requests a stack dump after `limit` seconds without needing the interpreter
    lock. A process-wide stall can delay the timer itself. After a stall the
    native dumps pause for `quiet` seconds so a persistent problem does not flood the file; the
    main log still gets a rate-limited warning for each stall.
    """

    def __init__(self, limit: float, quiet: float = 30.0):
        global _acquisition_watch
        self.limit = limit
        self.quiet = quiet
        self.file = _active._file if _active is not None else None
        self._quiet_until = 0.0
        self._last_warning = 0.0
        self._suppressed = 0
        self.stalls = 0
        self._armed = False
        if self.file is not None:
            try:
                self._offset = self.file.tell()
            except (OSError, ValueError):
                self.file = None
            else:
                _acquisition_watch = True

    def arm(self) -> None:
        if self.file is not None and time.monotonic() >= self._quiet_until:
            faulthandler.dump_traceback_later(self.limit, file=self.file)
            self._armed = True

    @staticmethod
    def _context(context):
        try:
            return str(context())
        except Exception:
            log.exception("Could not format acquisition stall context")
            return "context unavailable"

    def _report(self, message, context):
        # A delayed native timer may never have fired. Check its actual header
        # after cancellation instead of inferring a dump from elapsed time.
        faulthandler.cancel_dump_traceback_later()
        armed, self._armed = self._armed, False
        try:
            status = "suppressed"
            if armed:
                try:
                    with open(self.file.name, "rb") as reader:
                        reader.seek(self._offset)
                        status = "yes" if any(line.startswith(b"Timeout (") for line in reader) else "no"
                except (OSError, ValueError, AttributeError, TypeError):
                    log.exception("Could not check the hang log for a native dump")
                    status = "unknown"
            note = " thread stacks above were captured" if status == "yes" else ""
            self.file.write(f"{_now()} {message} dump_triggered={status}{note} {self._context(context)}\n"
                            f"{_thread_names()}\n")
            self._offset = self.file.tell()
        except (OSError, ValueError):
            log.exception("Could not write acquisition diagnostics to the hang log")

    def error(self, context):
        if self.file is not None:
            self._report("Acquisition loop error", context)

    def check(self, seconds: float, context) -> bool:
        """Report a finished iteration that took `seconds`. Returns True for a stall."""
        if seconds < self.limit:
            return False
        self.stalls += 1
        now = time.monotonic()
        if self.file is not None:
            if self._armed:
                self._quiet_until = now + self.quiet
            self._report(f"Acquisition loop delayed {seconds * 1000:.0f} ms", context)
        if now - self._last_warning >= 5.0:
            more = f" ({self._suppressed} more since the last warning)" if self._suppressed else ""
            log.warning("Acquisition loop delayed %.0f ms%s; %s. Details in the hang log.",
                        seconds * 1000, more, self._context(context))
            self._last_warning, self._suppressed = now, 0
        else:
            self._suppressed += 1
        return True

    def close(self) -> None:
        global _acquisition_watch
        if self.file is not None:
            faulthandler.cancel_dump_traceback_later()
            _acquisition_watch = False


class HangWatchdog:
    def __init__(self, path, progress, timeout=2.0):
        self.path = path
        self.progress = progress
        self.timeout = timeout
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="UI watchdog", daemon=True)

    def __enter__(self):
        global _active
        self._file = self.path.open("a", encoding="utf-8", buffering=1)
        self._file.write(f"\n{datetime.now().astimezone().isoformat()} PID={os.getpid()}\n")
        faulthandler.enable(file=self._file, all_threads=True)     # stacks of a native crash
        _active = self
        self.heartbeat()
        self._thread.start()
        return self

    def heartbeat(self):
        self._last_beat = time.monotonic()

    def __exit__(self, *_):
        global _active
        self._stop.set()
        self._thread.join()
        _active = None
        faulthandler.disable()
        self._file.close()

    def _watch(self):
        # CPython's native fallback can capture stacks even when the Python
        # watchdog cannot acquire the GIL. Arm sparingly, only while healthy.
        fallback = max(10.0, self.timeout * 5)
        rearm_at = 0.0
        captured = 0
        next_dump = 0.0
        try:
            while not self._stop.wait(min(0.25, self.timeout / 4)):
                now = time.monotonic()
                delay = now - self._last_beat
                if delay < self.timeout:
                    if captured:
                        self._file.write(f"UI heartbeat resumed at {datetime.now().astimezone().isoformat()}\n")
                    captured = 0
                    if now >= rearm_at and not _acquisition_watch:   # StallWatch owns the timer while monitoring
                        faulthandler.dump_traceback_later(fallback, file=self._file)
                        rearm_at = now + fallback / 2
                    continue
                if captured < 3 and (not captured or now >= next_dump):
                    names = _thread_names()
                    self._file.write(f"{datetime.now().astimezone().isoformat()} UI heartbeat delayed {delay:.2f}s\n"
                                     f"{self.progress()}\n{names}\n")
                    faulthandler.dump_traceback(file=self._file, all_threads=True)
                    captured += 1
                    next_dump = now + self.timeout
        finally:
            if not _acquisition_watch:
                faulthandler.cancel_dump_traceback_later()
