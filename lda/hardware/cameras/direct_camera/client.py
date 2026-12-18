import itertools
import logging
import multiprocessing as mp
import os
import threading
import time

from .frames import Ring, SLOTS
from .guard import Guard
from .protocol import Command, Heartbeat, Reply
from .worker import run
from .worker_log import channel

_spawn_lock = threading.Lock()


class _ReplyError(RuntimeError):
    """Command completed but its result could not be transported."""


class DirectCameraClient:
    """Blocking control calls. latest_frame only takes the short memory lock."""

    def __init__(self, backend="nikon", *, timeout=20, heartbeat_timeout=3,
                 diagnostics=False, fault=None, guard=None):
        if backend not in ("nikon", "simulated"):
            raise ValueError(backend)
        self.backend = backend
        self.guard = guard if guard is not None else (Guard() if backend == "nikon" else None)
        self.timeout = timeout
        self.heartbeat_timeout = heartbeat_timeout
        self.diagnostics = diagnostics
        self.fault = fault
        self.state = "closed"
        self.live_summary = None
        self.last_error = ""
        self.event_errors = 0
        self.first_event_error = ""
        self.cleanup_report = {}
        self.requested_ns = None
        self.connect_timing = {}
        self._timing_open = False
        # The guard may still be waiting for DsU2 after the child has exited.
        self._aborted = self.guard.abort_event if isinstance(self.guard, Guard) else threading.Event()
        self._control = threading.RLock()
        self._memory = threading.Lock()
        self._ids = itertools.count()
        self._ring = self._process = self._pipe = None
        self._finish_logs = None

    def _mark(self, key):
        now = time.monotonic_ns()
        self.connect_timing[key] = (now - self._previous_ns) / 1e6
        self._previous_ns = now

    def _log_connection(self, outcome):
        if self._timing_open:
            self._timing_open = False
            self.connect_timing["total"] = (time.monotonic_ns() - self._started_ns) / 1e6
            logging.getLogger(__name__).info("Camera connect_timing (ms) %s %s",
                                             outcome, self.connect_timing)

    def connect(self):
        with self._control:
            if self._process:
                raise RuntimeError("already connected")
            self._started_ns = self._previous_ns = self.requested_ns or time.monotonic_ns()
            self.requested_ns = None
            self.connect_timing = {}
            self._timing_open = True
            self._mark("request_to_connect")
            self._aborted.clear()
            self.last_error = ""
            self.failed_live_stats = self.live_summary = None
            self.event_errors = 0
            self.first_event_error = ""
            self.cleanup_report = {}
            try:
                if self.guard:
                    if isinstance(self.guard, Guard):
                        self.guard.nis_ms = 0.0
                    try:
                        self.guard.prepare()
                    finally:
                        self._mark("guard")
                        if isinstance(self.guard, Guard):
                            self.connect_timing["nis_check"] = self.guard.nis_ms
                if self._aborted.is_set():
                    raise RuntimeError("camera connection cancelled")
                context = mp.get_context("spawn")
                locks = [context.Lock() for _ in range(SLOTS)]
                self._ring = Ring(locks)
                self._pipe, child = context.Pipe()
                logs, self._finish_logs = channel(self.backend, context)
                process = context.Process(target=run, daemon=True, args=(
                    child, self._ring.memory.name, locks, self.backend, self.fault, self.diagnostics, logs))
                try:
                    with _spawn_lock:
                        previous = os.environ.get("PYTHONUTF8")
                        os.environ["PYTHONUTF8"] = "1"
                        try:
                            process.start()
                            self._process = process
                            if self._aborted.is_set():
                                process.kill()
                                raise InterruptedError("camera connection cancelled")
                        finally:
                            if previous is None:
                                del os.environ["PYTHONUTF8"]
                            else:
                                os.environ["PYTHONUTF8"] = previous
                finally:
                    child.close()
                self._mark("process_start")
                info = self._call("connect")
                self._mark("ready_to_connected")
                threading.Thread(target=self._watch, args=(process,), daemon=True).start()
                return info
            except _ReplyError as error:
                self._log_connection("failed")
                try:
                    self.release()
                except Exception as exc:
                    error.add_note(f"Failed to release camera: {exc!r}")
                raise
            except Exception as exc:
                self._fail(exc)
                raise

    def _watch(self, process):
        while self._process is process:
            time.sleep(.05)
            with self._control:
                if self._process is not process:
                    return
                try:
                    while self._pipe.poll():
                        self._receive()
                    if time.monotonic()-self._last > self.heartbeat_timeout:
                        raise TimeoutError("camera heartbeat timeout")
                except Exception as exc:
                    self._fail(exc)
                    return

    def _receive(self):
        message = self._pipe.recv()
        self._last = time.monotonic()
        if self._timing_open and message.timing is not None:
            if message.state == "idle" and "worker_ready" not in self.connect_timing:
                self._mark("worker_ready")
            self.connect_timing.update(message.timing)
            if not message.error and "first_frame_wait" in message.timing:
                self._log_connection("live")
        if isinstance(message, Heartbeat) and message.event_errors:
            self.event_errors = message.event_errors
            if message.first_event_error:
                self.first_event_error = message.first_event_error
        if isinstance(message, Heartbeat) and message.live_stats is not None:
            self.failed_live_stats = message.live_stats
        if message.live_summary is not None:
            self.live_summary = message.live_summary
        if isinstance(message, Reply) and message.original is not None:
            fmt, size, fmt_text, size_text = message.original
            info = message.result
            fields = ("mode", "exposure_display", "exposure_raw", "gain", "gain_display")
            logging.getLogger(__name__).info(
                "Camera original Format=%s (%s) Resolution=%s (%s) mode=%s "
                "exposure=%s (raw=%s) gain=%s (%s)", fmt, fmt_text, size, size_text,
                *(info[k] if info.get(k) is not None else "unavailable" for k in fields))
        if message.error and message.state == "error":
            raise RuntimeError(message.error)
        return message

    def _call(self, name, value=None):
        with self._control:
            if not self._process:
                raise RuntimeError("camera disconnected")
            cmd = Command(next(self._ids), name, self.timeout, value)
            deadline = time.monotonic() + cmd.timeout
            try:
                self._pipe.send(cmd)
                while time.monotonic() < deadline and self._pipe.poll(deadline-time.monotonic()):
                    message = self._receive()
                    if isinstance(message, Heartbeat):
                        continue
                    if message.id != cmd.id:
                        raise RuntimeError("unexpected reply")
                    self.state = message.state
                    if message.error:
                        raise _ReplyError(message.error)
                    return message.result
                raise TimeoutError(f"camera {name} timeout")
            except _ReplyError:
                self._log_connection("failed")
                raise
            except Exception as exc:
                self._fail(exc)
                raise

    def _fail(self, exc):
        self._log_connection("failed")
        self.last_error = str(exc) or repr(exc)
        if self._process and isinstance(exc, RuntimeError):
            # A worker reporting a device error enters its cleanup block.
            self._process.join(self.timeout)
        self._finish(self._aborted.is_set() or bool(self._process and self._process.is_alive()))
        self.state = "error"

    def _finish(self, forced):
        self._log_connection("released_before_frame")
        process = self._process
        self._process = None
        if process:
            if process.is_alive():
                process.kill()
            process.join()
        if self._finish_logs is not None:
            self._finish_logs()
            self._finish_logs = None
        if self._pipe:
            self._pipe.close()
            self._pipe = None
        with self._memory:
            if self._ring:
                self._ring.close()
                self._ring = None
        if process and self.guard:
            try:
                self.cleanup_report = self.guard.cleanup(forced=forced or self._aborted.is_set())
            except Exception as exc:
                self.cleanup_report = {"error": repr(exc)}

    def abort(self):
        """Exit deadline expired. Unblock control I/O so its owner can finish cleanup."""
        self._aborted.set()
        process = self._process
        if process and process.is_alive():
            process.kill()

    def release(self):
        with self._control:
            if self._process:
                if self.state == "live":
                    self.stop_live()
                self._call("disconnect")
                self._call("quit")
                self._process.join(self.timeout)
                if self._process.is_alive():
                    error = TimeoutError("camera exit timeout")
                    self._fail(error)
                    raise error
                else:
                    self._finish(False)
            return self.cleanup_report

    def latest_frame(self, after_sequence=0):
        with self._memory:
            return self._ring.latest(after_sequence) if self._ring else None

    def start_live(self):
        with self._control:
            if self.state != "live":
                if self._timing_open:
                    self._mark("connected_to_start")
                self.live_summary = None
                self._call("start")

    def stop_live(self):
        with self._control:
            result = self._call("stop")
            self._log_connection("stopped_before_frame")
            return result

    def set_exposure_ms(self, ms):
        return self._call("set_exposure", ms)

    def set_gain(self, gain):
        return self._call("set_gain", gain)

    def set_auto(self, enabled):
        return self._call("set_auto", enabled)

    def snapshot(self, bits=8):
        if bits not in (8, 16):
            raise ValueError("expected 8 or 16 bits")
        with self._control:
            live = self.state == "live"
            if live:
                self.stop_live()
            result = self._call("snapshot", bits)
            if live:
                self.start_live()
            return result
