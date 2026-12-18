"""Platform-specific locations for configuration, logs, protocols and data."""
from __future__ import annotations

import atexit
import datetime as _dt
import logging
from logging.handlers import QueueHandler, QueueListener
import os
import queue
import sys
import threading
from pathlib import Path

from . import APP_NAME


def config_dir() -> Path:
    override = os.environ.get("LDA_HOME") or os.environ.get("LDA_STUDIO_HOME")
    if override:
        base = Path(override)
    else:
        if sys.platform.startswith("win"):
            parent = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        elif sys.platform == "darwin":
            parent = Path.home() / "Library" / "Application Support"
        else:
            parent = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        desktop = sys.platform == "darwin" or sys.platform.startswith("win")
        legacy = parent / ("LDA Studio" if desktop else "lda-studio")
        base = legacy if legacy.is_dir() else parent / (APP_NAME if desktop else APP_NAME.lower())
    base.mkdir(parents=True, exist_ok=True)
    return base


def sub_dir(name: str) -> Path:
    p = config_dir() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def protocols_dir() -> Path:
    return sub_dir("protocols")


def hardware_dir() -> Path:
    return sub_dir("hardware")


def logs_dir() -> Path:
    return sub_dir("logs")


def default_data_root(simulated: bool) -> Path:
    root = Path.home() / "LDA-Data"
    return root / "Simulated" if simulated else root


_LOG_FORMAT = "%(asctime)s %(levelname)-7s %(threadName)-12s %(name)s: %(message)s"
_CONSOLE_LIMIT = 1024
_CONSOLE_TIMEOUT = 0.2
_logging_lock = threading.Lock()


class _ConsoleListener(QueueListener):
    """Best effort only. Never give logging.shutdown a blocked StreamHandler lock."""

    def __init__(self):
        # Reserve one slot for the stop sentinel even under sustained overload.
        super().__init__(queue.Queue(_CONSOLE_LIMIT + 1))
        self.formatter = logging.Formatter(_LOG_FORMAT)
        self.submitted = self.dropped = self.written = 0
        self.lock = threading.Lock()
        self.stopping = False
        self.stream = sys.stderr

    def _monitor(self):
        if self.stream is not None and self.stream is sys.__stderr__:
            # Interpreter finalization flushes stderr. Give the daemon its own
            # buffer so a stuck console write cannot hold that buffer's lock.
            try:
                stream = open(self.stream.fileno(), "w", closefd=False, encoding=self.stream.encoding,
                              errors=self.stream.errors)
            except (OSError, ValueError):
                self.stream = None
            else:
                with stream:
                    self.stream = stream
                    return super()._monitor()
        super()._monitor()

    def submit(self, record):
        with self.lock:
            if self.stopping:
                return
            self.submitted += 1
            if self.queue.qsize() < _CONSOLE_LIMIT:
                self.queue.put_nowait(record)
            else:
                self.dropped += 1

    def handle(self, record):
        if self.stream is None:
            return
        try:
            self.stream.write(self.formatter.format(record) + "\n")
            self.stream.flush()
        except (OSError, ValueError):
            self.stream = None
        else:
            self.written += 1

    def finish(self):
        with self.lock:
            self.stopping = True
            self.enqueue_sentinel()
        self._thread.join(_CONSOLE_TIMEOUT)
        return self.dropped, self.submitted - self.dropped - self.written


class _LogFile(logging.FileHandler):
    def __init__(self, path, console):
        super().__init__(path, encoding="utf-8")
        self.console = console

    def handleError(self, record):
        # The default error path writes synchronously to the same stderr
        # that may already be blocked, preventing the file listener exiting.
        self.console.submit(logging.LogRecord("lda", logging.ERROR, __file__, 0,
                                              "Could not write log file %s", (self.baseFilename,), sys.exc_info()))


class _LogQueue(QueueHandler):
    def __init__(self, path):
        super().__init__(queue.SimpleQueue())
        self.console = _ConsoleListener()
        self.file = _LogFile(path, self.console)
        self.file.setFormatter(logging.Formatter(_LOG_FORMAT))
        self.writer = QueueListener(self.queue, self.file)
        self.stopping = False
        self.writer.start()
        self.console.start()

    def enqueue(self, record):
        # QueueHandler.prepare freezes the message (including exception and
        # stack text) once. Only listeners add the timestamp and thread prefix.
        if self.stopping:
            return
        super().enqueue(record)
        self.console.submit(record)

    def handleError(self, record):
        # Handler.handleError writes to stderr on the caller's thread.
        self.enqueue(logging.LogRecord(record.name, logging.ERROR, record.pathname, record.lineno,
                                       "Could not format log message", (), sys.exc_info()))

    def finish(self, exit_code):
        # Ignore late calls that already selected this handler before removal.
        self.acquire()
        try:
            self.stopping = True
            # Timestamp the shutdown summary before the final marker. Its
            # counts are only known after the bounded wait for the console.
            summary = logging.LogRecord("lda", logging.WARNING, __file__, 0,
                                        "Console dropped %d log records (queue full), %d unconfirmed at shutdown",
                                        (), None)
            final = None
            if exit_code is not None:
                final = logging.LogRecord("lda", logging.INFO, __file__, 0, "%s exited normally (code %s)",
                                          (APP_NAME, exit_code), None)
                self.console.submit(final)
        finally:
            self.release()
        dropped, pending = self.console.finish()
        if dropped or pending:
            summary.args = (dropped, pending)
            self.queue.put(summary)
        if final is not None:
            self.queue.put(final)
        self.writer.stop()
        self.file.close()
        self.close()


def shutdown_logging(exit_code: int | None = None) -> None:
    with _logging_lock:
        root = logging.getLogger()
        for handler in root.handlers[:]:
            if isinstance(handler, _LogQueue):
                handler.finish(exit_code)
                root.removeHandler(handler)
        atexit.unregister(shutdown_logging)


def setup_logging(level: int = logging.INFO) -> Path:
    log_path = logs_dir() / f"lda-{_dt.date.today():%Y%m%d}.log"
    root = logging.getLogger()
    with _logging_lock:
        if not any(isinstance(h, _LogQueue) for h in root.handlers):
            root.addHandler(_LogQueue(log_path))
            # Also drain uncaught exceptions logged by sys.excepthook.
            atexit.register(shutdown_logging)
        root.setLevel(level)
    return log_path
