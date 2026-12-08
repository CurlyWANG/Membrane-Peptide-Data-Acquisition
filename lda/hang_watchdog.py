"""Capture thread stacks and cached DAQ progress if the Qt event loop stalls."""
from __future__ import annotations

import faulthandler
import os
import threading
import time
from datetime import datetime


class HangWatchdog:
    def __init__(self, path, progress, timeout=2.0):
        self.path = path
        self.progress = progress
        self.timeout = timeout
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="UI watchdog", daemon=True)

    def __enter__(self):
        self._file = self.path.open("a", encoding="utf-8", buffering=1)
        self._file.write(f"\n{datetime.now().astimezone().isoformat()} PID={os.getpid()}\n")
        self.heartbeat()
        self._thread.start()
        return self

    def heartbeat(self):
        self._last_beat = time.monotonic()

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join()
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
                    if now >= rearm_at:
                        faulthandler.dump_traceback_later(fallback, file=self._file)
                        rearm_at = now + fallback / 2
                    continue
                if captured < 3 and (not captured or now >= next_dump):
                    names = ", ".join(f"{t.ident:#x}={t.name}" for t in threading.enumerate() if t.ident)
                    self._file.write(f"{datetime.now().astimezone().isoformat()} UI heartbeat delayed {delay:.2f}s\n"
                                     f"{self.progress()}\n{names}\n")
                    faulthandler.dump_traceback(file=self._file, all_threads=True)
                    captured += 1
                    next_dump = now + self.timeout
        finally:
            faulthandler.cancel_dump_traceback_later()
