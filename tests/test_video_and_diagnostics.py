"""4.1.0-alpha.13: MP4 encoding outside the acquisition process, DAQ stall diagnostics, channel names.

Background: on 2026-12-08 00:37 starting a microscope video held the interpreter lock long enough
(> 250 ms) for the PCI-6281 analog output buffer to run dry, which stopped the acquisition.
"""
import logging
import os
import time
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("PySide6")

from lda.core.workstation import Workstation
from lda.hardware.config import default_profile, migrate_channel_names


def wait(cond, timeout=30.0, step=0.02):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(step)
    raise AssertionError("timed out")


@pytest.fixture
def ws(tmp_path):
    w = Workstation(default_profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    w.start_monitoring()
    wait(lambda: w.sample_index > 0)
    yield w
    w.shutdown()


@pytest.fixture
def worker():
    from lda.hardware.cameras.movie_worker import MovieWorker
    w = MovieWorker()
    yield w
    w.shutdown()


def frame(shade=0x336699, w=321, h=241):
    from PySide6.QtGui import QImage
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(shade)
    return img


def record(movie, frames, period=0.04):
    for i in range(frames):
        movie.append(frame(0x010101 * (i % 200)))
        time.sleep(period)


def test_video_encoder_runs_in_child_process_without_stalling_acquisition(ws, worker, tmp_path):
    from lda.hardware.cameras.preview_movie import PreviewMovie
    ws.acquisition.stats.update(max_gap_ms=0.0, min_ao_backlog_ms=float("inf"))
    t = time.perf_counter()
    movie = PreviewMovie(tmp_path / "v.mp4", worker)
    assert time.perf_counter() - t < 0.1                  # the UI thread no longer waits for the encoder
    assert worker.process.pid != os.getpid()
    wait(lambda: (movie.append(frame()), movie.state)[1] == "recording")
    record(movie, 30)
    t = time.perf_counter()
    movie.stop()
    assert time.perf_counter() - t < 0.1                  # stopping returns at once
    assert movie.wait(30) is True
    assert movie.frames_written > 0 and (tmp_path / "v.mp4").stat().st_size == movie.bytes_written > 0
    assert movie.started is not None and movie.started >= movie.requested
    st = ws.acquisition.stats
    assert ws.acquisition.error is None
    assert st["max_gap_ms"] < 120, st                     # was ~180 ms with the in-process encoder start


def test_encoder_crash_loses_the_video_not_the_acquisition(ws, worker, tmp_path):
    from lda.hardware.cameras.preview_movie import PreviewMovie
    movie = PreviewMovie(tmp_path / "a.mp4", worker)
    wait(lambda: (movie.append(frame()), movie.state)[1] == "recording")
    worker.process.kill()
    worker.process.join(5)
    with pytest.raises(RuntimeError, match="encoder process"):
        wait(lambda: movie.append(frame()) and False, timeout=5)
    assert ws.monitoring and ws.acquisition.error is None
    second = PreviewMovie(tmp_path / "b.mp4", worker)        # a new encoder process starts on demand
    wait(lambda: (second.append(frame()), second.state)[1] == "recording")
    record(second, 10)
    second.stop()
    assert second.wait(30) is True


def test_existing_file_name_is_refused_without_starting_a_video(worker, tmp_path):
    from lda.hardware.cameras.preview_movie import PreviewMovie
    (tmp_path / "taken.mp4").write_bytes(b"x")
    with pytest.raises(FileExistsError):
        PreviewMovie(tmp_path / "taken.mp4", worker)
    assert (tmp_path / "taken.mp4").read_bytes() == b"x"


def test_acquisition_stall_records_thread_stacks(ws, tmp_path, caplog):
    from lda.hang_watchdog import HangWatchdog
    log_file = tmp_path / "hang.log"
    ws.stop_monitoring()
    calls = []

    def slow_sink_for_test(block):
        if len(calls) == 20:
            time.sleep(0.2)                               # longer than the 150 ms stall limit
        calls.append(block.start)

    ws.acquisition.add_sink(slow_sink_for_test)
    with caplog.at_level(logging.WARNING, logger="lda.hang_watchdog"):
        with HangWatchdog(log_file, lambda: "progress", timeout=60):
            ws.start_monitoring()
            wait(lambda: len(calls) > 40)
            ws.stop_monitoring()
    text = log_file.read_text(encoding="utf-8")
    assert "Acquisition loop delayed" in text and "thread stacks above were captured" in text
    assert "dump_triggered=yes" in text and "sinks_ms=" in text and "previous_ms=" in text
    assert "slow_sink_for_test" in text                   # the native dump shows where the DAQ thread was
    assert "AI=" in text and "AO_submitted=" in text
    assert any("Acquisition loop delayed" in r.getMessage() for r in caplog.records)


def test_hang_watchdog_enables_crash_tracebacks(tmp_path):
    import faulthandler
    from lda.hang_watchdog import HangWatchdog
    with HangWatchdog(tmp_path / "h.log", lambda: "", timeout=60):
        assert faulthandler.is_enabled()
    assert not faulthandler.is_enabled()


def test_default_inputs_are_named_voltage_and_current_and_old_profiles_migrate():
    p = default_profile()
    assert {c.role: c.name for c in p.inputs()} == {"Voltage": "Voltage", "Current": "Current"}
    for c in p.inputs():
        c.name = "Membrane " + c.name
    custom = next(c for c in p.channels if c.direction == "output")
    custom.name = "Membrane Voltage"                     # an output is never renamed
    assert migrate_channel_names(p)
    assert {c.role: c.name for c in p.inputs()} == {"Voltage": "Voltage", "Current": "Current"}
    assert custom.name == "Membrane Voltage"
    mine = default_profile()
    mine.inputs()[0].name = "Vm (10 Vm out)"             # names the user chose stay
    assert not migrate_channel_names(mine) and mine.inputs()[0].name == "Vm (10 Vm out)"


def test_video_indicator_is_always_visible_while_recording(tmp_path):
    from pathlib import Path
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from lda.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    w = MainWindow(Workstation(default_profile(), data_root=tmp_path / "d", library_dir=tmp_path / "lib"),
                   QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    w.show()
    w.microscope.movie = SimpleNamespace(started=time.time() - 65, requested=time.time() - 66,
                                         path=Path("Cell1.mp4"), state="recording")
    w._update_ui()
    app.processEvents()
    assert w.video_label.isVisible() and w.video_label.text() == "● Video 01:05"
    w.microscope.movie = None
    w._update_ui()
    assert not w.video_label.isVisible()
    w.close()


def test_encoder_retries_rejected_grayscale_in_rgb():
    from PySide6.QtGui import QImage
    from PySide6.QtMultimedia import QVideoFrameFormat
    from lda.hardware.cameras.movie_worker import _Encoder

    sent = []

    def send(frame):
        sent.append((frame.pixelFormat(), frame.startTime()))
        return frame.pixelFormat() != QVideoFrameFormat.Format_Y8

    encoder = _Encoder.__new__(_Encoder)
    encoder.input = SimpleNamespace(sendVideoFrame=send)
    encoder.check_error = lambda: None
    encoder.size = None
    encoder.count = 1
    image = QImage(32, 24, QImage.Format_Grayscale8)
    image.fill(80)
    encoder.append(image, 85000)
    assert sent[0] == (QVideoFrameFormat.Format_Y8, 85000)
    assert len(sent) == 2 and sent[1][0] != sent[0][0] and sent[1][1] == 85000
    assert encoder.count == 2 and image.format() == QImage.Format_Grayscale8
