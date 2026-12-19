"""Platform-specific locations for configuration, logs, protocols and data."""
from __future__ import annotations

import atexit
from contextlib import suppress
import datetime as _dt
import logging
from logging.handlers import QueueHandler, QueueListener
import os
import queue
import sys
import threading
import time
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
_QT_WARNING_WINDOW = 5.0
_logging_lock = threading.Lock()


class _ConsoleListener(QueueListener):
    """Best effort only. Never give logging.shutdown a blocked StreamHandler lock."""

    def __init__(self, file_queue):
        self.file_queue = file_queue
        # submit enforces the limit. SimpleQueue.put and RLock allow same-thread
        # re-entry from a warning raised while submitting another record.
        super().__init__(queue.SimpleQueue())
        self.formatter = logging.Formatter(_LOG_FORMAT)
        self.submitted = self.dropped = self.written = self.reported = 0
        self.lock = threading.RLock()
        self.stopping = False
        self.stream = None if getattr(sys.stderr, "closed", False) else sys.stderr

    def _monitor(self):
        if self.stream is not None and self.stream is sys.__stderr__:
            # Interpreter finalization flushes stderr. Give the daemon its own
            # buffer so a stuck console write cannot hold that buffer's lock.
            try:
                stream = open(self.stream.fileno(), "w", closefd=False, encoding=self.stream.encoding,
                              errors="backslashreplace")
            except (OSError, ValueError):
                self.stream = None
            else:
                with stream:
                    self.stream = stream
                    return super()._monitor()
        super()._monitor()

    def submit(self, record):
        with self.lock:
            if self.stopping or self.stream is None:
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
        except OSError:
            self.stream = None
        except ValueError:
            # UnicodeEncodeError also derives from ValueError. A single
            # unencodable message does not mean the stream has failed.
            if getattr(self.stream, "closed", False):
                self.stream = None
            else:
                with self.lock:
                    self.dropped += 1
        else:
            with self.lock:
                self.written += 1
                if self.file_queue is not None and self.dropped > self.reported:
                    self.file_queue.put(logging.LogRecord(
                        "lda", logging.WARNING, __file__, 0,
                        "Console recovered after dropping %d log records", (self.dropped - self.reported,), None))
                    self.reported = self.dropped

    def finish(self):
        with self.lock:
            self.stopping = True
            self.enqueue_sentinel()
        self._thread.join(_CONSOLE_TIMEOUT)
        with self.lock:
            # A blocked write may still return after the file listener exits.
            self.file_queue = None
            pending = self.submitted - self.dropped - self.written if self.stream is not None else 0
            return self.dropped, pending


class _LogFile(logging.FileHandler):
    def __init__(self, path, console=None):
        # The file-only handler installed at shutdown opens only on a late log.
        super().__init__(path, encoding="utf-8", delay=console is None)
        self.setFormatter(logging.Formatter(_LOG_FORMAT))
        self.console = console

    def emit(self, record):
        try:
            super().emit(record)
        except OSError:
            # Opening a delayed FileHandler can fail outside StreamHandler.emit.
            self.handleError(record)

    def handleError(self, record):
        # The default error path writes synchronously to the same stderr
        # that may already be blocked, preventing the file listener exiting.
        if self.console is not None:
            self.console.submit(logging.LogRecord("lda", logging.ERROR, __file__, 0,
                                                  "Could not write log file %s", (self.baseFilename,), sys.exc_info()))


class _LogQueue(QueueHandler):
    def __init__(self, path):
        super().__init__(queue.SimpleQueue())
        self.console = _ConsoleListener(self.queue)
        self.file = _LogFile(path, self.console)
        self.writer = QueueListener(self.queue, self.file)
        self.qt_warnings: dict[str, tuple[float, int]] = {}
        self.qt_timer = None
        self.deferred = None
        self.late_file = None
        self.writer.start()
        self.writer._thread.name = "Log file"
        self.console.start()
        self.console._thread.name = "Log console"

    def enqueue(self, record):
        # QueueHandler.prepare freezes the message (including exception and
        # stack text) once. Only listeners add the timestamp and thread prefix.
        if self.deferred is None and record.name == "lda.qt" and record.levelno == logging.WARNING:
            # Handler.handle serializes producers. Use one timer for all messages,
            # so even a burst followed by silence gets a summary.
            now = time.monotonic()
            deadline, count = self.qt_warnings.get(record.msg, (0, 0))
            if now < deadline:
                self.qt_warnings[record.msg] = deadline, count + 1
                if self.qt_timer is None:
                    self._schedule_summary()
                return
            if record.msg in self.qt_warnings:
                self._end_window(record.msg)
            elif len(self.qt_warnings) >= 256:
                self._end_window(next(iter(self.qt_warnings)))
            self.qt_warnings[record.msg] = now + _QT_WARNING_WINDOW, 0
        self._deliver(record)

    def _schedule_summary(self):
        deadline = min(end for end, _ in self.qt_warnings.values())
        self.qt_timer = threading.Timer(max(0, deadline - time.monotonic()), self._expire_warnings)
        self.qt_timer.daemon = True
        self.qt_timer.start()

    def _expire_warnings(self):
        self.acquire()
        try:
            self.qt_timer = None
            now = time.monotonic()
            for message, (end, _) in list(self.qt_warnings.items()):
                if end <= now:
                    self._end_window(message)
            if any(count for _, count in self.qt_warnings.values()):
                self._schedule_summary()
        finally:
            self.release()

    def _end_window(self, message):
        _, count = self.qt_warnings.pop(message)
        if count:
            self._deliver(logging.LogRecord("lda.qt", logging.WARNING, __file__, 0,
                                            f"suppressed {count} repeats of {message}", (), None))

    def _deliver(self, record):
        if self.late_file is not None:
            # A producer may have selected this handler just before handover.
            self.late_file.handle(record)
        elif self.deferred is not None:
            self.deferred.append(record)
        else:
            super().enqueue(record)
            self.console.submit(record)

    def handleError(self, record):
        # Handler.handleError writes to stderr on the caller's thread.
        self.enqueue(logging.LogRecord(record.name, logging.ERROR, record.pathname, record.lineno,
                                       "Could not format log message at %s:%d: msg=%r args=%r",
                                       (record.pathname, record.lineno, record.msg, record.args), sys.exc_info()))

    def finish(self, exit_code):
        # Keep producers off the console while it drains. Buffer concurrent
        # records until the exit marker is on disk, without blocking callers.
        self.acquire()
        try:
            if self.qt_timer is not None:
                self.qt_timer.cancel()
                self.qt_timer = None
            for message in list(self.qt_warnings):
                self._end_window(message)
            self.deferred = []
            # Timestamp the shutdown summary before the final marker. Its
            # counts are only known after the bounded wait for the console.
            summary = logging.LogRecord("lda", logging.WARNING, __file__, 0, "", (), None)
            final = None
            if exit_code is not None:
                final = logging.LogRecord("lda", logging.INFO, __file__, 0, "%s exited normally (code %s)",
                                          (APP_NAME, exit_code), None)
                self.console.submit(final)
        finally:
            self.release()
        dropped, pending = self.console.finish()
        counts = []
        if dropped:
            counts.append(f"dropped {dropped} log record" + ("s" if dropped != 1 else ""))
        if pending:
            counts.append(f"{pending} unconfirmed at shutdown")
        if counts:
            summary.msg = "Console " + ", ".join(counts)
            self.queue.put(summary)
        if final is not None:
            self.queue.put(final)
        self.writer.stop()
        with suppress(OSError, ValueError):
            self.file.close()

    def hand_over(self, root):
        self.acquire()
        try:
            self.late_file = _LogFile(self.file.baseFilename)
            for record in self.deferred:
                self.late_file.handle(record)
            self.deferred.clear()
            # Swap in place: add/remove would briefly duplicate records or
            # leave a gap in which logging.lastResort writes to stderr.
            root.handlers[root.handlers.index(self)] = self.late_file
        finally:
            self.release()
            self.close()


def _capture_messages(handler):
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler

    levels = {QtMsgType.QtDebugMsg: logging.DEBUG, QtMsgType.QtInfoMsg: logging.INFO,
              QtMsgType.QtWarningMsg: logging.WARNING, QtMsgType.QtCriticalMsg: logging.ERROR,
              QtMsgType.QtFatalMsg: logging.CRITICAL}
    logger = logging.getLogger("lda.qt")

    def enqueue(kind, context, message):
        if kind == QtMsgType.QtFatalMsg:
            # Qt aborts when this callback returns. Leave a synchronous copy
            # without acquiring a logging lock or the buffered stderr lock.
            line = " ".join(message.splitlines())
            with suppress(OSError):
                os.write(2, f"Qt fatal: {line}\n".encode("utf-8", errors="replace"))
        logger.log(levels[kind], "%s", message)

    previous = qInstallMessageHandler(enqueue)
    logging.captureWarnings(True)

    def restore():
        qInstallMessageHandler(previous)
        logging.captureWarnings(False)

    handler.restore_messages = restore


def shutdown_logging(exit_code: int | None = None) -> None:
    with _logging_lock:
        root = logging.getLogger()
        try:
            for handler in root.handlers[:]:
                if isinstance(handler, _LogQueue):
                    try:
                        handler.restore_messages()
                        handler.finish(exit_code)
                    finally:
                        handler.hand_over(root)
        finally:
            atexit.unregister(shutdown_logging)


def setup_logging(level: int = logging.INFO) -> Path:
    log_path = logs_dir() / f"lda-{_dt.date.today():%Y%m%d}.log"
    root = logging.getLogger()
    with _logging_lock:
        if not any(isinstance(h, _LogQueue) for h in root.handlers):
            handler = _LogQueue(log_path)
            late = next((h for h in root.handlers if isinstance(h, _LogFile)), None)
            if late is None:
                root.addHandler(handler)
            else:
                root.handlers[root.handlers.index(late)] = handler
                with suppress(OSError, ValueError):
                    late.close()
            _capture_messages(handler)
            # Also drain uncaught exceptions logged by sys.excepthook.
            atexit.register(shutdown_logging)
        root.setLevel(level)
    return log_path
