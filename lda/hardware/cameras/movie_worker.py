"""MP4 encoding in a separate process.

Starting Qt's video encoder can take hundreds of milliseconds on Windows, and the call holds the
Python interpreter lock. In the acquisition process that stalls the DAQ thread long enough for the
analog output buffer to run dry (4.1.0-alpha.11, 2026-12-08 00:37). The encoder therefore runs in
its own process: the UI only sends frames, so encoder start-up, errors or a crash can lose the
video but never the acquisition.

Messages to the worker (one queue, processed in order):
    ("start", movie_id, path, fps)
    ("frame", movie_id, width, height, bytes_per_line, qimage_format, data, start_time_us)
    ("stop", movie_id)
    ("quit",)
Replies:
    ("ready", pid)
    ("started", movie_id, wall_time)
    ("stopped", movie_id, frames, bytes)
    ("failed", movie_id, message)
"""
from __future__ import annotations

import multiprocessing as mp
import queue
import time
from pathlib import Path

START_TIMEOUT_S = 30.0      # first start on Windows includes Python + Qt Multimedia import
STOP_TIMEOUT_S = 60.0
FRAME_QUEUE = 24            # ~2 s at 12.5 fps; frames beyond this are dropped, never queued without bound


# --------------------------------------------------------------------------- worker process
class _Encoder:
    """Qt MP4 encoder fed with QImages. Runs only inside the worker process."""

    def __init__(self, path: Path, fps: float):
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QMediaCaptureSession, QMediaFormat, QMediaRecorder, QVideoFrameInput
        self.path = path
        fmt = QMediaFormat(QMediaFormat.MPEG4)
        codecs = fmt.supportedVideoCodecs(QMediaFormat.Encode)
        codec = next((c for c in (QMediaFormat.VideoCodec.MPEG4, QMediaFormat.VideoCodec.H264) if c in codecs), None)
        if codec is None:
            raise RuntimeError("This Qt Multimedia installation has no compatible MP4 encoder.")
        fmt.setVideoCodec(codec)
        self._recorder_type = QMediaRecorder
        self.session = QMediaCaptureSession()
        self.input = QVideoFrameInput()
        self.encoder = QMediaRecorder()
        self.session.setRecorder(self.encoder)
        self.session.setVideoFrameInput(self.input)
        self.encoder.setMediaFormat(fmt)
        self.encoder.setQuality(QMediaRecorder.HighQuality)
        self.encoder.setVideoFrameRate(fps)
        self.encoder.setOutputLocation(QUrl.fromLocalFile(str(path.absolute())))
        self.count = 0
        self.size = None
        self.encoder.record()
        self.check_error()

    def check_error(self):
        if self.encoder.error() != self._recorder_type.NoError:
            raise RuntimeError(self.encoder.errorString() or "MP4 encoder error.")

    def append(self, image, start_us: int):
        from PySide6.QtGui import QImage
        from PySide6.QtMultimedia import QVideoFrame
        self.check_error()
        if self.size is None:
            self.size = image.size()
        if self.size != image.size():
            raise RuntimeError("Image dimensions changed.")
        # Chroma-subsampled encoders need even dimensions. Pad the right/bottom edge.
        if image.width() % 2 or image.height() % 2:
            image = image.copy(0, 0, image.width() + image.width() % 2, image.height() + image.height() % 2)

        def send(source):
            frame = QVideoFrame(source)
            frame.setStartTime(start_us if self.count else 0)
            return frame.isValid() and self.input.sendVideoFrame(frame)

        accepted = send(image)
        if not accepted and image.format() == QImage.Format_Grayscale8:
            # Some Qt backends reject Y8. Keep conversion and retry in the encoder process.
            accepted = send(image.convertToFormat(QImage.Format_RGB32))
        if accepted:
            self.count += 1

    def stop(self, process_events) -> int:
        self.encoder.stop()
        deadline = time.monotonic() + STOP_TIMEOUT_S
        while (self.encoder.recorderState() != self._recorder_type.StoppedState
               and time.monotonic() < deadline):
            process_events()
            time.sleep(0.01)
        process_events()
        self.session.setVideoFrameInput(None)
        self.session.setRecorder(None)
        self.check_error()
        size = self.path.stat().st_size if self.path.is_file() else 0
        if not self.count or not size:
            raise RuntimeError("No playable video was written.")
        return size


def worker_main(commands, replies) -> None:
    """Entry point of the encoder process."""
    import os
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QImage
    app = QCoreApplication.instance() or QCoreApplication([])
    parent = mp.parent_process()
    current = None          # (movie_id, encoder)
    replies.put(("ready", os.getpid()))

    def fail(movie_id, exc):
        replies.put(("failed", movie_id, str(exc) or type(exc).__name__))

    def finish(reason_failed=None):
        nonlocal current
        if current is None:
            return
        movie_id, enc = current
        current = None
        try:
            size = enc.stop(app.processEvents)
        except Exception as exc:
            fail(movie_id, reason_failed or exc)
        else:
            if reason_failed:
                fail(movie_id, reason_failed)
            else:
                replies.put(("stopped", movie_id, enc.count, size))

    while True:
        app.processEvents()
        if parent is not None and not parent.is_alive():
            finish("LDA closed unexpectedly; the video was saved up to that point.")
            return
        try:
            msg = commands.get(timeout=0.05)
        except queue.Empty:
            continue
        kind = msg[0]
        if kind == "quit":
            finish()
            return
        if kind == "start":
            _, movie_id, path, fps = msg
            finish("A new video was started.")
            try:
                current = (movie_id, _Encoder(Path(path), fps))
            except Exception as exc:
                fail(movie_id, exc)
            else:
                replies.put(("started", movie_id, time.time()))
        elif kind == "frame":
            _, movie_id, width, height, bpl, fmt, data, start_us = msg
            if current is None or current[0] != movie_id:
                continue
            try:
                image = QImage(data, width, height, bpl, QImage.Format(fmt)).copy()
                current[1].append(image, start_us)
            except Exception as exc:
                finish(exc)         # replies "failed" for this movie
        elif kind == "stop":
            if current is not None and current[0] == msg[1]:
                finish()
            else:
                replies.put(("stopped", msg[1], 0, 0))


# --------------------------------------------------------------------------- UI process side
class MovieWorker:
    """Owns the encoder process. Used only from the UI thread."""

    def __init__(self):
        self._ctx = mp.get_context("spawn")     # never fork a process that runs Qt and DAQ threads
        self.process = None
        self.commands = None
        self.replies = None
        self.ready = False
        self._listeners: dict[str, object] = {}

    @property
    def alive(self) -> bool:
        return self.process is not None and self.process.is_alive()

    def ensure(self) -> None:
        """Start the encoder process in the background if it is not running."""
        if self.alive:
            return
        self._fail_all(self._exit_text())
        self._close_queues()
        self.commands = self._ctx.Queue(FRAME_QUEUE)
        # Never let Python wait at exit for frames that a dead encoder will not read.
        self.commands.cancel_join_thread()
        self.replies = self._ctx.Queue()
        self.ready = False
        self.process = self._ctx.Process(target=worker_main, args=(self.commands, self.replies),
                                         name="LDA video encoder", daemon=True)
        self.process.start()

    def _exit_text(self) -> str:
        code = self.process.exitcode if self.process is not None else None
        return f"The video encoder process stopped (exit code {code})." if code is not None else ""

    def register(self, movie) -> None:
        self._listeners[movie.id] = movie

    def send(self, msg, *, drop: bool = False) -> bool:
        """Queue a message. Frames are dropped when the worker is behind; control messages wait briefly."""
        if self.commands is None or not self.alive:
            return False
        try:
            if drop:
                self.commands.put_nowait(msg)
            else:
                self.commands.put(msg, timeout=2.0)
            return True
        except queue.Full:
            return False

    def drain(self) -> None:
        if self.replies is None:
            return
        while True:
            try:
                msg = self.replies.get_nowait()
            except (queue.Empty, OSError, ValueError, EOFError):
                break
            if msg[0] == "ready":
                self.ready = True
                continue
            movie = self._listeners.get(msg[1])
            if movie is not None:
                movie._reply(msg)
                if msg[0] in ("stopped", "failed") and movie.state in ("done", "failed"):
                    self._listeners.pop(msg[1], None)
        if self.process is not None and not self.process.is_alive():
            self._fail_all(self._exit_text())

    def _fail_all(self, text: str) -> None:
        for movie in list(self._listeners.values()):
            movie._reply(("failed", movie.id, text or "The video encoder process is not running."))
        self._listeners.clear()

    def _close_queues(self) -> None:
        for q in (self.commands, self.replies):
            if q is not None:
                q.cancel_join_thread()
                q.close()
        self.commands = self.replies = None

    def shutdown(self, timeout: float = 5.0) -> None:
        if self.process is None:
            return
        if self.alive:
            self.send(("quit",))
            self.process.join(timeout)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(1.0)
        self.drain()
        self._close_queues()
        self.process = None


_shared: MovieWorker | None = None


def shared_worker() -> MovieWorker:
    global _shared
    if _shared is None:
        _shared = MovieWorker()
    return _shared
