"""Record the displayed microscope region to a named MP4.

The encoder runs in a separate process (movie_worker.py) so that starting, feeding or stopping it
can never stall the DAQ thread. This object is the UI-side handle of one video:

    movie = PreviewMovie(path)     # reserves the file name and asks the worker to start
    movie.append(qimage)           # call at the preview rate; frames before the encoder is ready are dropped
    movie.stop()                   # returns at once; the worker finishes the MP4
    movie.poll()                   # None while finishing, True when saved; raises RuntimeError on failure
"""
import re
import time
import uuid
from pathlib import Path

from .movie_worker import START_TIMEOUT_S, shared_worker

FPS = 12.5


def movie_path(directory: Path, name: str) -> Path:
    stem = name.strip()
    if stem.lower().endswith(".mp4"):
        stem = stem[:-4]
    if (not stem or stem.endswith((" ", ".")) or re.search(r'[<>:"/\\|?*\x00-\x1f]', stem)
            or re.fullmatch(r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?", stem, re.I)):
        raise ValueError("Enter a valid Windows file name, without a folder path.")
    return directory / (stem + ".mp4")


class PreviewMovie:
    def __init__(self, path: Path, worker=None, *, fps=FPS):
        self.path = path
        self.metadata = {}
        self.worker = worker or shared_worker()
        self.id = uuid.uuid4().hex
        self.state = "starting"          # starting | recording | stopping | done | failed
        self.error = ""
        self.requested = time.time()
        self.started = None              # wall time the encoder accepted the video (media index start)
        self.count = 0                   # frames handed to the worker
        self.dropped = 0
        self.size = None
        self.frames_written = 0
        self.bytes_written = 0
        self._t0 = None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=False)       # reserve the name (FileExistsError if taken)
        try:
            self.worker.ensure()
            self.worker.register(self)
            if not self.worker.send(("start", self.id, str(path), fps)):
                raise RuntimeError("The video encoder process is not responding.")
        except Exception:
            self._discard_empty()
            raise

    # ------------------------------------------------------------------ worker replies
    def _reply(self, msg):
        kind = msg[0]
        if kind == "started" and self.state == "starting":
            self.state, self.started = "recording", msg[2]
        elif kind == "stopped" and self.state != "failed":
            self.state = "done"
            self.frames_written, self.bytes_written = msg[2], msg[3]
            if not self.frames_written or not self.bytes_written:
                self.state, self.error = "failed", "No playable video was written."
        elif kind == "failed":
            self.state, self.error = "failed", msg[2]

    def _update(self):
        self.worker.drain()
        if self.state == "starting" and time.time() - self.requested > START_TIMEOUT_S:
            self.state, self.error = "failed", "The video encoder did not start."
        if self.state == "failed":
            raise RuntimeError(self.error)

    # ------------------------------------------------------------------ UI calls
    def append(self, image, timestamp_us=None):
        self._update()
        if self.state != "recording":
            self.dropped += 1
            return
        if self.size is None:
            self.size = image.size()
        if self.size != image.size():
            raise RuntimeError("Image dimensions changed.")
        now = time.monotonic()
        if self._t0 is None:
            self._t0 = now
        data = bytes(image.constBits())  # one copy of the displayed region; the worker owns it after this
        msg = ("frame", self.id, image.width(), image.height(), image.bytesPerLine(), int(image.format().value),
               data, timestamp_us if timestamp_us is not None else int((now - self._t0) * 1_000_000))
        if self.worker.send(msg, drop=True):
            self.count += 1
        else:
            self.dropped += 1

    def stop(self):
        """Ask the worker to finish the MP4. Returns immediately; use poll() for the result."""
        if self.state in ("starting", "recording"):
            self.worker.drain()
            if self.worker.alive and self.worker.send(("stop", self.id)):
                self.state = "stopping"
            elif self.state != "failed":
                self.state, self.error = "failed", "The video encoder process is not running."

    def poll(self):
        """None while the worker is still writing; True when the MP4 is complete. Raises on failure."""
        self.worker.drain()
        if self.state == "failed":
            self._discard_empty()
            raise RuntimeError(self.error)
        return True if self.state == "done" else None

    def wait(self, timeout: float, process_events=None):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            result = self.poll()
            if result:
                return result
            if process_events:
                process_events()
            time.sleep(0.05)
        raise RuntimeError("The video encoder did not finish in time; the MP4 may be incomplete.")

    def _discard_empty(self):
        try:
            if self.path.exists() and not self.path.stat().st_size:
                self.path.unlink()
        except OSError:
            pass
