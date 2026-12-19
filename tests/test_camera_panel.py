import json
import struct
import time

import pytest
from PySide6.QtCore import QRect, QSettings, QTimer
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from lda.core.workstation import Workstation
from lda.hardware.cameras.direct_camera.client import DirectCameraClient
from lda.hardware.config import default_profile
from lda.storage.report_files import journal_dir
from lda.ui.camera_feed import InteractiveGuard, guard, camera_feed
from lda.ui.panels.microscope import MicroscopePanel
from lda.ui.theme import Theme


def until(condition, timeout=15):
    end = time.monotonic() + timeout
    while not condition():
        QApplication.processEvents()
        time.sleep(.005)
        assert time.monotonic() < end


@pytest.fixture
def panel(tmp_path):
    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    settings = QSettings(str(tmp_path / "camera.ini"), QSettings.IniFormat)
    p = MicroscopePanel(ws, Theme("light"), settings)
    p.show()
    app.processEvents()
    yield p
    p.shutdown()
    p.close()
    p.deleteLater()
    ws.shutdown()


def test_live(panel, monkeypatch):
    p = panel
    assert p.feed is camera_feed() and p.feed.client is None
    assert p.live.text() == "Camera Live"
    ticks, released = [], []
    connect, release = DirectCameraClient.connect, DirectCameraClient.release

    def slow(client):
        time.sleep(.25)
        assert ticks
        return connect(client)

    monkeypatch.setattr(DirectCameraClient, "connect", slow)
    monkeypatch.setattr(DirectCameraClient, "release", lambda c: released.append(c) or release(c))
    QTimer.singleShot(50, lambda: ticks.append(True))
    p.live.click()
    until(lambda: p.full_frame is not None)
    assert 0 <= time.monotonic_ns() - p.feed.latest_frame().arrival_ns < 1000000000
    assert "fps" in p.status.text() and "ms" not in p.status.text()
    n = p.frame_number
    p.pause_drawing("Other view")
    until(lambda: p.frame_number > n)
    assert p.view.text() == "Other view"
    p.pause_drawing()
    assert not p.view.pixmap().isNull()
    for field, key, value in [(p.exposure, "exposure_ms", 55), (p.gain, "gain", 2)]:
        field.activated.emit(field.findData(value))
        until(lambda: p.feed.info[key] == value)
        assert p.video_button.isEnabled()
    p.auto.click()
    until(lambda: p.feed.info["auto"])
    assert p.feed.info["exposure_ms"] == 40 / 1.4
    assert not any("gain" in k.lower() or "exposure" in k.lower() for k in p.settings.allKeys())
    p.live.click()
    until(lambda: p.feed.state == "paused")
    assert not released and "Connected · paused" in p.status.text()
    process = p.feed.client._process
    p.live.click()
    until(lambda: p.full_frame is not None)
    crop = QRect(12, 18, 320, 240)
    monkeypatch.setattr("lda.ui.dialogs.nis_region.select_region", lambda *_: crop)
    p.choose_region()
    p.nis_action.trigger()
    until(lambda: p.feed.state == "idle")
    assert len(released) == 1 and not process.is_alive()
    assert p.region is None and p.camera_controls.isHidden() and p.live.text() == "NIS Live"
    assert p.settings.value("camera/source") == "nis"
    p.direct_action.trigger()
    assert p.region == crop and p.feed.client is None


@pytest.mark.parametrize("invalid", [False, True])
def test_camera_movie(panel, monkeypatch, invalid):
    p = panel
    if invalid:
        monkeypatch.setattr("lda.ui.camera_feed.DirectCameraClient",
                            lambda *_: DirectCameraClient("simulated", fault="invalid"))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("camera", True))
    p.live.click()
    until(lambda: p.video_button.isEnabled())
    until(lambda: len(p.intervals) >= 3)
    period = p.period_ms
    p.region, p.region_size = QRect(20, 20, 320, 240), p.full_frame.size()
    p.video_button.click()
    movie = p.movie
    assert all(not field.isEnabled() for field in (p.exposure, p.gain, p.auto))
    p.snapshot_button.click()
    until(lambda: p.recent_photos.count() == 1)
    assert p.movie is movie
    until(lambda: movie.count >= 15)
    intervals = p.frame_number - p.first_number
    if invalid:
        assert intervals >= 2 * (movie.count - 1)
    p.video_button.click()
    assert p.camera_controls.isEnabled()
    until(lambda: not p.finishing)
    assert movie.size == p.region.size()
    assert movie.frames_written == movie.count
    data = movie.path.read_bytes()
    # Qt writes a single video track. Read sample count and media duration from MP4 boxes.
    assert struct.unpack_from(">I", data, data.index(b"stsz")+12)[0] == movie.count
    offset = data.index(b"mdhd")
    scale, duration = struct.unpack_from(">II", data, offset+16)
    # Qt extends the last sample by the previous interval. Check the actual last PTS.
    table = data.index(b"stts")
    entries = struct.unpack_from(">I", data, table+8)[0]
    last_delta = struct.unpack_from(">I", data, table+8+8*entries)[0]
    assert (duration - last_delta) / scale == pytest.approx(intervals * period / 1000, abs=.001)
    p.ws.experiment.claim_file("IV")
    events = [json.loads(line) for line in
              (journal_dir(p.ws.experiment.folder()) / "events.jsonl").read_text().splitlines()]
    for kind in ("Video started", "Video saved"):
        event = next(e for e in events if e["type"] == kind)
        assert event["contrast"] is None
        assert event["gain_step"] == 1 and event["gain_multiplier"] == 1
        assert event["source"] == "camera-direct" and event["gain"] == 1 and event["exposure_ms"] == 40


def test_nis_refusal(panel, monkeypatch):
    monkeypatch.setattr(guard, "nis_running", lambda: True)
    monkeypatch.setattr(DirectCameraClient, "connect", lambda _: InteractiveGuard(set()).prepare())
    seen = []

    def switch(box):
        seen.append(box.text())
        next(b for b in box.buttons() if b.text() == "Use NIS window").click()

    monkeypatch.setattr(QMessageBox, "exec", switch)
    panel.live.click()
    until(lambda: not panel.direct)
    assert seen == ["Close NIS first."] and panel.feed.client is None


def test_existing_service(panel, monkeypatch):
    services = {123}
    monkeypatch.setattr(guard, "nis_running", lambda: False)
    monkeypatch.setattr(guard, "services", lambda: services.copy())
    monkeypatch.setattr(guard, "terminate", services.remove)
    monkeypatch.setattr("lda.ui.camera_feed.DirectCameraClient",
                        lambda *_: DirectCameraClient("simulated", guard=InteractiveGuard(set())))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.No)
    panel.live.click()
    until(lambda: panel.feed.state == "idle")
    assert services == {123}
    InteractiveGuard({123}).prepare()
    assert not services


def test_camera_crash_reconnect(panel, ui_sim_clock):
    panel.ws.start_monitoring()
    panel.live.click()
    until(lambda: panel.full_frame is not None)
    panel.feed.client.abort()
    until(lambda: not panel.direct_active)
    until(lambda: panel.feed.state == "idle")
    assert "Connection lost" in panel.status.text() and panel.recovery.reconnect.isVisible()
    assert panel.ws.monitoring and panel.ws.acquisition.error is None
    panel.live.click()
    until(lambda: panel.full_frame is not None)


def test_invalid_and_skipped_numbers(panel, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtGui import QImage
    import numpy as np

    p = panel
    info = dict(exposure_ms=None, exposure_display="Auto (camera)", gain=None)
    p._readback(info)
    assert p.exposure.currentText() == "Auto (camera)" and p.auto.isHidden()
    assert not p.gain.isEnabled()
    monkeypatch.setattr(p.feed, "info", info)
    frame = SimpleNamespace(number=100, arrival_ns=time.monotonic_ns(), pixels=np.zeros((8, 8), np.uint8),
                            width=8, height=8)
    monkeypatch.setattr(p.feed, "latest_frame", lambda: frame)
    p.frame_number = None
    p._camera_frame()
    frame.number += 1
    frame.arrival_ns += 85000000
    p._camera_frame()
    assert p.period_ms == 85
    sent = []

    def append(image, timestamp):
        assert image.format() == QImage.Format_Grayscale8
        sent.append(timestamp)
        p.movie.count += 1

    p.movie_period_ms = p.period_ms
    p.first_number = None
    p.movie = SimpleNamespace(count=0, append=append)
    try:
        for number in (102, 102, -1, 104, 107):
            frame.number = number
            frame.arrival_ns += 3000000
            p._camera_frame()
        assert sent == [0, 170000, 425000]
    finally:
        p.movie = None


def test_shutdown_deadline(panel, monkeypatch):
    monkeypatch.setattr("lda.ui.camera_feed.DirectCameraClient",
                        lambda *_: DirectCameraClient("simulated", fault="hang"))
    panel.live.click()
    until(lambda: panel.feed.state == "live")
    process = panel.feed.client._process
    start = time.monotonic()
    assert not panel.feed.shutdown(.15)
    assert time.monotonic() - start < 1
    until(lambda: panel.feed.state == "idle")
    assert not process.is_alive()


@pytest.mark.parametrize("fault", [None, "hang"])
def test_shutdown_cleans_only_new_services(panel, monkeypatch, fault):
    services = {41}
    terminated = []
    monkeypatch.setattr(guard, "nis_running", lambda: False)
    monkeypatch.setattr(guard, "services", services.copy)
    monkeypatch.setattr(guard, "terminate", terminated.append)
    client = DirectCameraClient("simulated", fault=fault, guard=guard.Guard())
    monkeypatch.setattr("lda.ui.camera_feed.DirectCameraClient", lambda *_: client)
    panel.live.click()
    until(lambda: panel.feed.state == "live")
    services.add(42)
    if not fault:
        # Let the child exit normally and enter the service grace period before abort.
        panel.disconnect_action.trigger()
        until(lambda: client._process is None)
    start = time.monotonic()
    assert not panel.feed.shutdown(.15)
    assert time.monotonic() - start < 3
    assert terminated == [42]
    assert client.cleanup_report["forced"]
    assert not panel.feed.thread.is_alive()


def test_pause_survives_reconnect(panel):
    panel.live.click()
    until(lambda: panel.full_frame is not None)
    panel.pause_drawing("Large view")
    panel.disconnect_action.trigger()
    until(lambda: panel.feed.state == "idle")
    assert panel.view.text() == "Large view"
    panel.live.click()
    assert panel.view.text() == "Large view"
    until(lambda: panel.full_frame is not None)
    assert panel.view.text() == "Large view"
    panel.pause_drawing()
    assert not panel.view.pixmap().isNull()


def test_readback_unknown_exposure(panel):
    panel._readback(dict(exposure_ms=None, exposure_display=None))
    assert panel.exposure.currentText() == "—"


def test_shutter_readback_and_measured_period(panel, monkeypatch):
    from types import SimpleNamespace
    import numpy as np

    panel._readback(dict(exposure_display="40", exposure_ms=25, gain=1))
    assert panel.exposure.currentText() == "25 ms" and panel.exposure.toolTip() == "40"
    assert panel.period_ms == 85
    frame = SimpleNamespace(number=0, arrival_ns=time.monotonic_ns(),
                            pixels=np.zeros((8, 8), np.uint8), width=8, height=8)
    monkeypatch.setattr(panel.feed, "latest_frame", lambda: frame)
    panel.frame_number = None
    for step, elapsed in [(1, 0), (2, 160), (1, 300), (1, 82)]:
        frame.number += step
        frame.arrival_ns += elapsed * 1_000_000
        panel._camera_frame()
    assert panel.period_ms == 82
    # The first valid interval was 160 ms over two frames. The internal
    # median has already changed while the visible rate holds for a second.
    assert panel.fps == "12.5 fps"
    for _ in range(7):
        frame.number += 1
        frame.arrival_ns += 82_000_000
        panel._camera_frame()
        assert panel.fps == "12.5 fps"
    frame.number += 1
    frame.arrival_ns += 44_000_000
    panel._camera_frame()
    assert panel.fps == "12.2 fps"
    edits = []
    monkeypatch.setattr(panel, "_configure", lambda *args: edits.append(args))
    panel._readback(dict(exposure_ms=25, exposure_options=[("16.67 ms", 1), ("40", 2)]))
    panel.exposure.activated.emit(0)
    assert edits == [("set_exposure_ms", 16.67)]


def test_gain_readback(panel):
    from lda.hardware.cameras.direct_camera.nikon_backend import gain_fields
    panel._readback(gain_fields(2, "x1.4"))
    assert panel.gain.currentText() == "1.40x"
    panel._readback(gain_fields(2, "2 dB"))
    assert panel.gain.currentText() == "Step 2"
    info = dict(gain_fields(2, None), gain_range=[0, 22])
    panel._readback(info)
    assert panel.gain.currentText() == "1.40x"
    assert "gain_multiplier" not in info
    panel._readback(dict(info, gain_range=[0, 21]))
    assert panel.gain.currentText() == "Step 2"
    panel._readback(dict(info, gain_multiplier=1.5))
    assert panel.gain.currentText() == "1.50x"


def test_snapshot(panel, monkeypatch):
    import sqlite3
    from PIL import Image
    from lda.hardware.cameras.direct_camera.nikon_backend import gain_fields
    from lda.reports.experiment import generate_report

    p = panel
    p.note.setText("test")
    p.pipette_button.click()
    p.live.click()
    until(lambda: p.full_frame is not None)
    assert p.snapshot_button.isVisible()
    p.region, p.region_size = QRect(20, 20, 320, 240), p.full_frame.size()
    frame = p.feed.latest_frame()
    with monkeypatch.context() as m:
        m.setattr(p.feed, "latest_frame", lambda: frame)
        m.setattr(p.feed, "info", dict(p.feed.info, exposure_display="40", exposure_ms=25,
                                       contrast="Normal", **gain_fields(2, "x1.5")))
        m.setattr(DirectCameraClient, "snapshot", lambda *a, **kw: pytest.fail("unexpected SDK snapshot"))
        p.snapshot_button.click()
        p.snapshot()
    context = p.contexts[-1]
    p.note.setText("later")
    until(lambda: p.photo_job is None)
    assert p.recent_photos.count() == 1 and p.feedback_timer.isActive()
    path = p.media_folder(context) / (context[4]+".tif")
    assert p.current == path
    with Image.open(path) as im:
        assert im.size == (1280, 1024) and im.mode == "L"
        assert im.tobytes() == frame.pixels.tobytes()
        meta = json.loads(im.tag_v2[270])
    assert meta["source"] == "camera-direct" and meta["frame_number"] == frame.number
    assert meta["arrival_ns"] == frame.arrival_ns and meta["frame_arrival"]
    assert meta["gain"] == meta["gain_step"] == 2
    assert meta["gain_display"] == "x1.5" and meta["gain_multiplier"] == 1.5
    assert meta["contrast"] == "Normal"
    assert meta["exposure_ms"] == 25 and meta["exposure_display"] == "40"
    p.ws.experiment.claim_file("IV")
    events = (journal_dir(context[0]) / "events.jsonl").read_text().splitlines()
    event = next(e for e in map(json.loads, events) if e["type"] == "Image captured")
    assert meta.items() <= event.items()
    with sqlite3.connect(context[5]) as db:
        assert db.execute("SELECT kind,path FROM files").fetchall() == [("photo", event["media_path"])]
    until(lambda: not p.feedback_timer.isActive())
    assert p.frame_number > frame.number
    p.note.setText("test")
    p.snapshot()
    until(lambda: p.photo_job is None)
    assert p.current.stem == path.stem + "_2"
    page = generate_report(context[0].parent, media_index=context[5]).read_text()
    assert path.name in page.split('<section id="photos"', 1)[1].split('</section>', 1)[0]
    errors = []
    p.notice.connect(errors.append)
    monkeypatch.setattr(p, "media_folder", lambda _: path)
    p.snapshot()
    until(lambda: p.photo_job is None)
    assert "Snapshot failed" in errors[-1] and p.recent_photos.count() == 2
    p.live.click()
    assert not p.snapshot_button.isEnabled()


def test_snapshot_nis_candidate_is_display_only(panel, monkeypatch):
    from PIL import Image
    from lda.hardware.cameras.direct_camera.nikon_backend import gain_fields

    panel.live.click()
    until(lambda: panel.full_frame is not None)
    info = dict(gain_fields(2, None), gain_range=[0, 22], exposure_ms=25, exposure_display="40")
    monkeypatch.setattr(panel.feed, "info", info)
    panel._readback(info)
    assert "1.40x" in panel.gain.currentText()
    panel.snapshot()
    until(lambda: panel.photo_job is None)
    with Image.open(panel.current) as im:
        meta = json.loads(im.tag_v2[270])
    panel.ws.experiment.claim_file("IV")
    events = (journal_dir(panel.ws.experiment.folder()) / "events.jsonl").read_text().splitlines()
    event = next(e for e in map(json.loads, events) if e["type"] == "Image captured")
    for record in (meta, event):
        assert record["gain"] == record["gain_step"] == 2
        assert record["gain_display"] is None and record["contrast"] is None
        assert "gain_multiplier" not in record


def test_pause_resume_photo_and_disconnect(panel):
    p = panel
    p.live.click()
    until(lambda: p.full_frame is not None)
    client = p.feed.client
    child = client._process
    p.snapshot()
    assert not p.snapshot_button.isEnabled()
    until(lambda: p.photo_job is None)
    assert p.current.name in p.feedback
    p._clear_feedback()
    p.photos_button.click()
    popup = p.photos.popup
    assert popup.isVisible()
    popup.actions()[0].trigger()
    assert not popup.isVisible()
    until(lambda: p.feed.state == "paused")
    assert client.state == "connected" and child.is_alive()
    assert "Camera held by LDA" in p.overlay.caption.text()
    p.wait_ns -= 20_000_000_000
    p._camera_frame()
    assert not p.lost
    start = time.monotonic_ns()
    p.live.click()
    until(lambda: p.full_frame is not None, 2)
    assert p.arrival_ns >= start and client._process is child
    p.disconnect_action.trigger()
    assert p.releasing and not p.live.isEnabled() and not p.nis_action.isEnabled()
    until(lambda: p.feed.state == "idle")
    assert not child.is_alive() and p.live.isEnabled()


def test_loss_retry_and_movie(panel, monkeypatch):
    p = panel
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("interrupted", True))
    p.live.click()
    until(lambda: p.full_frame is not None)
    p.video_button.click()
    movie = p.movie
    until(lambda: movie.count >= 4)
    for control in (p.live, p.disconnect_action, p.nis_action, p.direct_action, p.photos_button, p.open_photo_action):
        assert not control.isEnabled() and control.toolTip() == "Stop recording first"
    assert p.snapshot_button.isEnabled()
    messages = []
    p.notice.connect(messages.append)
    client = p.feed.client
    release = client.release
    results = iter([{"retained": {123: "busy"}}, {}])

    def fail_once():
        release()
        return next(results)

    monkeypatch.setattr(client, "release", fail_once)
    monkeypatch.setattr(p.feed, "latest_frame", lambda: None)
    p.wait_ns -= 4_000_000_000
    p._camera_frame()
    assert p.lost and p.releasing and "Connection lost" in p.status.text()
    assert "Releasing" in p.recovery.message.text() and not p.live.isEnabled()
    until(lambda: p.failed)
    assert p.recovery.retry.isVisible() and not p.nis_action.isEnabled()
    p.recovery.retry.click()
    until(lambda: p.feed.state == "idle" and not p.finishing)
    assert movie.frames_written == movie.count and b"moov" in movie.path.read_bytes()
    assert any("Recording stopped · saved interrupted.mp4" in m for m in messages)
    assert p.recovery.reconnect.isVisible() and p.recovery.nis.isVisible()
    p.recovery.nis.click()
    assert not p.direct


@pytest.mark.parametrize("fault", ["read_error", "paused_error", "resume_stall"])
def test_connection_loss(panel, monkeypatch, fault):
    p = panel
    if fault == "read_error":
        monkeypatch.setattr("lda.ui.camera_feed.DirectCameraClient",
                            lambda *_: DirectCameraClient("simulated", fault="read_error"))
    p.live.click()
    if fault != "read_error":
        until(lambda: p.full_frame is not None)
        p.live.click()
        until(lambda: p.feed.state == "paused")
        if fault == "paused_error":
            p.feed.client.event_errors = 1
            p.feed.client.first_event_error = "simulated paused callback error"
        else:
            monkeypatch.setattr(p.feed, "latest_frame", lambda: None)
            p.live.click()
            until(lambda: p.feed.state == "live")
            p.feed.info["exposure_ms"] = 5000
            p.wait_ns -= 4_000_000_000
            p._camera_frame()
            assert "Next frame in" in p.overlay.caption.text() and p.overlay.progress.isVisible()
            p.wait_ns -= 2_000_000_000
            p._camera_frame()
            assert "Waiting for next frame" in p.overlay.caption.text() and not p.lost
            p.wait_ns -= 10_000_000_000
            p._camera_frame()
    until(lambda: p.lost and p.feed.state == "idle")
    assert p.live.text() == "Reconnect" and p.recovery.nis.isVisible()
    assert not p.photos_button.isEnabled()
    for button in (p.recovery.nis, p.recovery.reconnect):
        assert p.recovery.rect().contains(button.geometry())


def test_controls_and_layout(panel, monkeypatch):
    import re
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget
    from lda.ui.camera_controls import EXPOSURE_ORDER, NIS_HINT, elapsed
    p = panel
    info = dict(exposure_options=[("1 s", 1), ("40", 2), ("1/180", 3), ("1/4000", 4), ("666.667 ms", 5)],
                exposure_ms=25, gain=2, gain_range=[0, 22], auto_available=True)
    # SDK decimal milliseconds and fractional seconds share the same parser.
    p._readback(info)
    assert elapsed(3600) == "1:00:00"
    assert EXPOSURE_ORDER == "short_to_long" and not p.exposure.isEditable()
    assert [p.exposure.itemText(i) for i in range(5)] == ["0.25 ms", "5.56 ms", "25 ms", "667 ms", "1 s"]
    assert p.controls.gain_label.toolTip() == NIS_HINT
    assert not p.gain.model().item(0).isEnabled() and "NIS table" in p.gain.itemText(0)
    monkeypatch.setattr(p, "_configure", lambda *_: None)
    for index in (1, 0, 0):
        QTest.keyClick(p.exposure, Qt.Key_Up)
        assert p.exposure.currentIndex() == index
    for index in (1, 2, 3, 4, 4):
        event = QWheelEvent(QPoint(), QPoint(), QPoint(), QPoint(0, -240), Qt.NoButton,
                            Qt.NoModifier, Qt.ScrollUpdate, False)
        QApplication.sendEvent(p.exposure, event)
        assert p.exposure.currentIndex() == index
    p._readback(dict(info, auto=True))
    assert not p.exposure.isEnabled() and p.exposure.currentText() == "25 ms"
    p.theme.apply(QApplication.instance())
    for size in ((343, 198), (420, 340)):
        p.resize(*size)
        QApplication.processEvents()
        assert p.size().toTuple() == size
        fields = (p.exposure, p.gain, p.auto, p.pipette_button, p.photos_button)
        assert len({(f.mapTo(p, QPoint()).x(), f.width()) for f in fields}) == 1
        assert p.snapshot_button.width() == p.note.width() == 158
        assert p.note.mapTo(p, QPoint()).x() == p.snapshot_button.mapTo(p, QPoint()).x()
        assert p.note.height() == 22 and p.view.height() >= 135
        assert p.note.placeholderText() == "Note (optional)"
        p.note.setText("before peptide 50nM")
        assert p.note.toolTip() == f"Photo filename: {p.contexts[-1][4]}.tif"
        assert p.view.width() == p.live.width() + 4 + p.video_button.width()
        assert p.view.width() == size[0] - 174
    for obj in [*p.findChildren(QWidget), *p.device_menu.menu().actions()]:
        assert not re.search(r"[一-龥]", obj.toolTip() + str(getattr(obj, "text", lambda: "")()))


def test_owned_service_scope(monkeypatch):
    services = set()
    monkeypatch.setattr(guard, "services", services.copy)
    monkeypatch.setattr(guard, "nis_running", lambda: False)
    monkeypatch.setattr(guard, "terminate", services.remove)
    session = InteractiveGuard(set())
    session.prepare()
    services.add(100)
    session.claim()
    services.add(101)
    monkeypatch.setattr(guard, "nis_running", lambda: True)
    session.cleanup(wait=0)
    assert services == {101}
