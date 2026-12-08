"""Read one video frame in a private Qt event loop and write a JPEG to stdout."""
import sys

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QTimer, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtMultimedia import QMediaPlayer, QVideoSink


def main(path):
    app = QGuiApplication(["lda-video-poster", "-platform", "offscreen"])
    player = QMediaPlayer()
    sink = QVideoSink()
    data = QByteArray()

    def capture(frame):
        if not frame.isValid() or not data.isEmpty():
            return
        image = frame.toImage()
        if image.isNull():
            return
        image = image.scaled(320, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        buffer = QBuffer(data)
        ok = buffer.open(QIODevice.WriteOnly) and image.save(buffer, "JPEG", 78)
        app.exit(0 if ok else 1)

    def start():
        player.setSource(QUrl.fromLocalFile(path))
        player.play()

    def check_status(status):
        if status == QMediaPlayer.MediaStatus.EndOfMedia and data.isEmpty():
            app.exit(1)

    sink.videoFrameChanged.connect(capture)
    player.setVideoSink(sink)
    player.errorOccurred.connect(lambda *_: app.exit(1))
    player.mediaStatusChanged.connect(check_status)
    QTimer.singleShot(0, start)
    result = app.exec()
    player.stop()
    if result == 0:
        sys.stdout.buffer.write(bytes(data))
    return result


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
