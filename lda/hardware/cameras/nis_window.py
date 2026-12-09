"""Read-only preview of an existing NIS-Elements F window using Qt Multimedia."""
import ctypes
import sys
import time
from ctypes import wintypes

from PySide6.QtCore import QObject
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QMediaCaptureSession, QVideoSink, QWindowCapture


class NisPreview(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.native_control = None
        self.native_image = QImage()
        self.native_closed = False
        self.session = QMediaCaptureSession(self)
        self.capture = QWindowCapture(self)
        self.sink = QVideoSink(self)
        self.last_frame_time = time.monotonic()
        self._last_copy = 0.0
        self.sink.videoFrameChanged.connect(self._received_frame)
        self.session.setWindowCapture(self.capture)
        self.session.setVideoSink(self.sink)

    def start(self):
        windows = [window for window in self.capture.capturableWindows()
                   if window.description().startswith("NIS-Elements F")]
        if len(windows) != 1:
            raise RuntimeError("Open one NIS-Elements F window, select Live and leave it unminimized.")
        self.hwnd = None
        if sys.platform == "win32":
            user = ctypes.windll.user32
            user.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
            user.FindWindowW.restype = wintypes.HWND
            user.IsIconic.argtypes = [wintypes.HWND]
            self.hwnd = user.FindWindowW(None, windows[0].description())
            try:
                from windows_capture import WindowsCapture
            except ImportError as exc:
                raise RuntimeError(
                    r"Cursor-free preview requires windows-capture. Run .\.venv\Scripts\python -m pip install windows-capture==2.0.1 and restart."
                ) from exc
            else:
                self._start_cursor_free(WindowsCapture, windows[0].description())
                return
        self.capture.setWindow(windows[0])
        self.capture.start()

    def _start_cursor_free(self, capture_type, title):
        capture = capture_type(cursor_capture=False, window_name=title)

        @capture.event
        def on_frame_arrived(frame, capture_control):
            now = time.monotonic()
            self.last_frame_time = now
            # The preview and video use at most 12.5 frames/s. Copying every captured frame of a large
            # NIS window wastes time under the interpreter lock that the DAQ thread also needs.
            if now - self._last_copy < 0.06:
                return
            self._last_copy = now
            # The driver owns the BGRA buffer only for the duration of this callback.
            pixels = frame.frame_buffer.copy(order="C")
            height, width = pixels.shape[:2]
            self.native_image = QImage(pixels.data, width, height, pixels.strides[0],
                                       QImage.Format_RGB32).copy()
            self.last_frame_time = time.monotonic()

        @capture.event
        def on_closed():
            self.native_closed = True

        self.native_control = capture.start_free_threaded()

    def _received_frame(self, frame):
        if frame.isValid():
            self.last_frame_time = time.monotonic()

    def minimized_and_stalled(self):
        return bool(getattr(self, "hwnd", None) and ctypes.windll.user32.IsIconic(self.hwnd)
                    and time.monotonic() - self.last_frame_time > 1.5)

    def frame(self):
        if self.native_control is not None:
            if self.native_closed:
                raise RuntimeError("NIS closed. Reopen it and reconnect the preview.")
            return self.native_image
        if self.capture.error() != QWindowCapture.Error.NoError:
            raise RuntimeError(self.capture.errorString() or "Window capture failed.")
        return self.sink.videoFrame().toImage()

    def stop(self):
        if self.native_control is not None:
            try:
                self.native_control.stop()
            finally:
                self.native_control = None
        self.capture.stop()
        self.session.setWindowCapture(None)
        self.session.setVideoSink(None)
