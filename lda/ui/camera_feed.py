"""One camera session per process. Only the control thread calls the blocking API."""
import logging
import queue
import sys
import threading
import time
from functools import lru_cache
from importlib.util import find_spec

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtWidgets import QApplication

from ..hardware.cameras.direct_camera import guard
from ..hardware.cameras.direct_camera.client import DirectCameraClient


def unavailable(simulated):
    if simulated:
        return ""
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        return "Requires 64-bit Windows and the Nikon DS-U2 SDK"
    import winreg
    from ..hardware.cameras.direct_camera.nikon_backend import CONTROLLER, sdk_directory
    try:
        winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, CONTROLLER + r"\CLSID")
        directory = sdk_directory()
        if find_spec("comtypes") and all((directory / name).is_file()
                                         for name in ("DsCamera2.dll", "MipParam2.dll", "DsU2.exe")):
            return ""
    except OSError:
        pass
    return "Missing Nikon DS-U2 SDK, COM registration or comtypes"


class NisRunning(RuntimeError):
    pass


class ExistingService(RuntimeError):
    pass


class InteractiveGuard(guard.Guard):
    def __init__(self, approved):
        super().__init__()
        self.approved = approved

    def prepare(self):
        if self.check_nis():
            raise NisRunning("Close NIS first.")
        existing = guard.services()
        if existing - self.approved:
            raise ExistingService(existing)
        for pid in existing:
            if self.check_nis():
                raise NisRunning("Close NIS first.")
            guard.terminate(pid)
        if self.check_nis():
            raise NisRunning("Close NIS first.")
        self.baseline = guard.services()
        if self.baseline:
            raise RuntimeError("DsU2.exe is still running. Try again later.")

    def claim(self):
        self.owned = guard.services() - self.baseline
        if len(self.owned) > 1 or self.check_nis():
            self.owned = set()
            raise RuntimeError("Camera service ownership is unclear. Check NIS and DsU2.exe.")

    def retain_for_nis(self, pid):
        if pid in getattr(self, "owned", ()):
            return False
        return super().retain_for_nis(pid)

    def new_services(self):
        if not hasattr(self, "owned"):
            # Connection itself failed. Retain the original guarded cleanup policy.
            return super().new_services()
        return guard.services() & self.owned


log = logging.getLogger(__name__)


def _log_lost_live(stats):
    if not stats:
        log.warning("Camera lost Live stats unavailable")
        return
    last = stats["last_frame"]
    age = "none" if last is None else f"{(time.monotonic_ns() - last[1]) / 1e9:.3f}s"
    log.warning("Camera lost Live OnNewImage=%d published=%d invalid_reasons=%s last_frame=%s age=%s",
                stats["events"], stats["published"], stats["invalid_reasons"],
                "none" if last is None else last[0], age)


class CameraFeed(QObject):
    changed = Signal(str, object)
    _result = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.client = None
        self.thread = None
        self.state = "idle"
        self.info = {}
        self._result.connect(self._receive)

    @Slot(str, object)
    def _receive(self, state, data):
        if state == "lost":
            self.lost(data)
            return
        if state in ("live", "paused"):
            if self.state == "stopping" or (self.state == "pausing" and state == "live"):
                return
            self.info = data
            self.state = state
        elif state == "failed":
            self.state = state
        else:
            self.client = self.frame = None
            self.info = {}
            self.state = "idle"
        self.changed.emit(state, data)

    def pause(self):
        if self.state == "live":
            self.state = "pausing"
            self.commands.put(("pause", None))

    def resume(self):
        if self.state == "paused":
            self.frame = None
            self.state = "starting"
            self.commands.put(("resume", None))

    def lost(self, reason):
        if self.state in ("idle", "stopping", "failed"):
            return
        age = (time.monotonic_ns() - self.last_ns) / 1e9
        log.warning("Camera connection lost: %s, last frame or start %.3fs ago", reason, age)
        self._lost = True
        self.release()
        self.changed.emit("lost", reason)

    def start(self, simulated, approved=frozenset()):
        if self.state != "idle":
            return False
        requested = time.monotonic_ns()
        self.frame = None
        self._lost = False
        self.last_ns = requested
        self.state = "starting"
        self.stop = threading.Event()
        self.commands = queue.Queue()
        self.client = (DirectCameraClient("simulated") if simulated else
                       DirectCameraClient(guard=InteractiveGuard(approved)))
        self.client.requested_ns = requested
        self.thread = threading.Thread(target=self._run, daemon=True, name="CameraFeed")
        self.thread.start()
        return True

    def _run(self):
        client = self.client
        connected = False
        result = ("released", None)
        try:
            if self.stop.is_set():
                return
            info = client.connect()
            if isinstance(client.guard, InteractiveGuard):
                client.guard.claim()
            connected = True
            if not self.stop.is_set():
                self.live_since = time.monotonic_ns()
                client.start_live()
                self._result.emit("live", info)
            while not self.stop.is_set():
                if client.event_errors:
                    raise RuntimeError(f"Camera callback failed: {client.first_event_error}")
                if client.state == "error":
                    raise RuntimeError(client.last_error)
                try:
                    method, value = self.commands.get(timeout=.05)
                except queue.Empty:
                    continue
                if not self.stop.is_set():
                    if method == "pause":
                        client.stop_live()
                        client.live_summary = None  # A later loss while paused has no active Live.
                        self._result.emit("paused", info)
                    elif method == "resume":
                        self.live_since = time.monotonic_ns()
                        client.start_live()
                        self._result.emit("live", info)
                    else:
                        info = getattr(client, method)(value)
                        self._result.emit("live", info)
        except NisRunning as exc:
            result = ("nis", str(exc))
        except ExistingService as exc:
            result = ("confirm", exc.args[0])
        except Exception as exc:
            if connected:
                # Cleanup can finish before Qt delivers the queued lost signal.
                self._lost = True
                self._result.emit("lost", str(exc) or repr(exc))
            else:
                result = ("error", str(exc) or repr(exc))
        finally:
            self._cleanup(result)

    def _cleanup(self, result=("released", None), retry=False):
        client = self.client
        try:
            report = client.release()
            if retry and report and client.guard:
                report = client.cleanup_report = client.guard.cleanup()
            if report and (report.get("error") or report.get("retained")):
                result = ("failed", f"Camera service cleanup incomplete: {report}")
        except Exception as exc:
            if (client._aborted.is_set() and not client._process
                    and not (client.cleanup_report.get("error") or client.cleanup_report.get("retained"))):
                log.warning("Camera worker exited during release: %s", exc)
            else:
                result = ("failed", str(exc) or repr(exc))
        if not retry and self._lost:
            try:
                _log_lost_live(client.live_summary)
            except Exception:
                log.warning("Camera lost Live stats unavailable", exc_info=True)
        log.info("Camera release: %s %s, cleanup=%s", *result, client.cleanup_report)
        self._result.emit(*result)

    def retry(self):
        if self.state == "failed":
            self.state = "stopping"
            self.thread = threading.Thread(target=self._cleanup, kwargs={"retry": True}, daemon=True)
            self.thread.start()

    def configure(self, method, value):
        if self.state == "live":
            self.commands.put((method, value))

    def latest_frame(self):
        """Shared, read-only UI frame. Avoid copying 1.25 MiB for each poll or consumer."""
        if self.state != "live":
            return None
        frame = self.client.latest_frame(self.frame.sequence if self.frame else 0)
        if frame is not None and frame.arrival_ns >= self.live_since:
            self.last_ns = frame.arrival_ns
            frame.pixels.flags.writeable = False
            self.frame = frame
        return self.frame

    def release(self):
        if self.state == "failed":
            self.retry()
        elif self.state in ("starting", "live", "paused", "pausing"):
            self.state = "stopping"
            self.stop.set()

    def shutdown(self, timeout=4):
        self.release()
        deadline = time.monotonic() + min(timeout, 4)
        aborted = False
        while self.thread and self.thread.is_alive():
            if time.monotonic() >= deadline:
                if aborted:
                    return False
                aborted = True
                deadline += 2.5  # Allow release() to reap the child and clean up the SDK service.
                if self.client:
                    self.client.abort()
            QApplication.processEvents()
            self.thread.join(.01)
        QApplication.processEvents()
        return not aborted and self.state != "failed"


@lru_cache(maxsize=1)
def camera_feed():
    return CameraFeed()
