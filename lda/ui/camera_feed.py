"""One camera session per process. Only the control thread calls the blocking API."""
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
        return "需要 64 位 Windows 和 Nikon DS-U2 SDK"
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
    return "缺少 Nikon DS-U2 SDK、COM 注册或 comtypes"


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
            raise NisRunning("请先关闭 NIS")
        existing = guard.services()
        if existing - self.approved:
            raise ExistingService(existing)
        for pid in existing:
            if self.check_nis():
                raise NisRunning("请先关闭 NIS")
            guard.terminate(pid)
        if self.check_nis():
            raise NisRunning("请先关闭 NIS")
        self.baseline = guard.services()
        if self.baseline:
            raise RuntimeError("DsU2.exe 仍在运行，请稍后重试")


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
        if state == "live":
            if self.state == "stopping":
                return
            self.info = data
        else:
            self.client = self.frame = None
            self.info = {}
        self.state = "live" if state == "live" else "idle"
        self.changed.emit(state, data)

    def start(self, simulated, approved=frozenset()):
        if self.state != "idle":
            return False
        requested = time.monotonic_ns()
        self.frame = None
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
        result = ("released", None)
        try:
            if self.stop.is_set():
                return
            info = client.connect()
            if not self.stop.is_set():
                client.start_live()
                self._result.emit("live", info)
            while not self.stop.is_set():
                if client.state == "error":
                    raise RuntimeError(client.last_error)
                try:
                    method, value = self.commands.get(timeout=.05)
                except queue.Empty:
                    continue
                if not self.stop.is_set():
                    self._result.emit("live", getattr(client, method)(value))
        except NisRunning as exc:
            result = ("nis", str(exc))
        except ExistingService as exc:
            result = ("confirm", exc.args[0])
        except Exception as exc:
            result = ("error", str(exc) or repr(exc))
        finally:
            try:
                report = client.release()
                if report and (report.get("error") or report.get("retained")):
                    result = ("error", f"相机服务清理未完成 {report}")
            except Exception as exc:
                result = ("error", str(exc))
            self._result.emit(*result)

    def configure(self, method, value):
        if self.state == "live":
            self.commands.put((method, value))

    def latest_frame(self):
        """Shared, read-only UI frame. Avoid copying 1.25 MiB for each poll or consumer."""
        if self.state != "live":
            return None
        frame = self.client.latest_frame(self.frame.sequence if self.frame else 0)
        if frame is not None:
            frame.pixels.flags.writeable = False
            self.frame = frame
        return self.frame

    def release(self):
        if self.state in ("starting", "live"):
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
        return not aborted


@lru_cache(maxsize=1)
def camera_feed():
    return CameraFeed()
