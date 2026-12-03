"""Encode the displayed microscope region to a named MP4 using Qt's multimedia backend."""
import re
import time
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QMediaCaptureSession, QMediaFormat, QMediaRecorder, QVideoFrame, QVideoFrameInput


def movie_path(directory: Path, name: str) -> Path:
    stem = name.strip()
    if stem.lower().endswith(".mp4"):
        stem = stem[:-4]
    if (not stem or stem.endswith((" ", ".")) or re.search(r'[<>:"/\\|?*\x00-\x1f]', stem)
            or re.fullmatch(r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?", stem, re.I)):
        raise ValueError("Enter a valid Windows file name, without a folder path.")
    return directory / (stem + ".mp4")


class PreviewMovie:
    def __init__(self, path):
        self.path = path
        fmt = QMediaFormat(QMediaFormat.MPEG4)
        codecs = fmt.supportedVideoCodecs(QMediaFormat.Encode)
        codec = next((c for c in (QMediaFormat.VideoCodec.MPEG4, QMediaFormat.VideoCodec.H264)
                      if c in codecs), None)
        if codec is None:
            raise RuntimeError("This Qt Multimedia installation has no compatible MP4 encoder.")
        fmt.setVideoCodec(codec)
        self.session = QMediaCaptureSession()
        self.input = QVideoFrameInput()
        self.encoder = QMediaRecorder()
        self.session.setRecorder(self.encoder)
        self.session.setVideoFrameInput(self.input)
        self.encoder.setMediaFormat(fmt)
        self.encoder.setQuality(QMediaRecorder.HighQuality)
        self.encoder.setVideoFrameRate(12.5)
        self.encoder.setOutputLocation(QUrl.fromLocalFile(str(path.absolute())))
        self.started = time.monotonic()
        self.count = 0
        self.size = None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=False)
        try:
            self.encoder.record()
            self.check_error()
        except Exception:
            self.encoder.stop()
            if path.exists() and not path.stat().st_size:
                path.unlink()
            raise

    def check_error(self):
        if self.encoder.error() != QMediaRecorder.NoError:
            raise RuntimeError(self.encoder.errorString() or "MP4 encoder error.")

    def append(self, image):
        self.check_error()
        if self.size is None:
            self.size = image.size()
        if self.size != image.size():
            raise RuntimeError("Image dimensions changed.")
        # Chroma-subsampled encoders need even dimensions. Pad the right/bottom edge.
        if image.width() % 2 or image.height() % 2:
            image = image.copy(0, 0, image.width() + image.width() % 2, image.height() + image.height() % 2)
        frame = QVideoFrame(image)
        elapsed = time.monotonic() - self.started
        frame.setStartTime(int(elapsed * 1_000_000) if self.count else 0)
        if self.input.sendVideoFrame(frame):
            self.count += 1
        elif not self.count and elapsed > 5:
            raise RuntimeError("The MP4 encoder did not accept any frames.")

    def stop(self):
        self.encoder.stop()
        self.session.setVideoFrameInput(None)
        self.session.setRecorder(None)
        if not self.count and self.path.exists() and not self.path.stat().st_size:
            self.path.unlink()
        self.check_error()
        if not self.count or not self.path.is_file() or not self.path.stat().st_size:
            raise RuntimeError("No playable video was written.")
