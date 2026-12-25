import gc
import time
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context

import numpy as np
import pytest
from PIL import Image, ImageFilter
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSettings, Qt
from PySide6.QtGui import QFont, QTextDocumentFragment, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QScrollBar

from lda.core.workstation import Workstation
from lda.hardware.cameras.direct_camera.frames import sharpness
from lda.hardware.cameras.direct_camera.simulated_backend import Simulated
from lda.hardware.config import default_profile
from lda.ui.main_window import MainWindow
from lda.ui.microscope_window import Canvas, default_rect, KEY


def until(condition):
    end = time.monotonic() + 10
    while not condition():
        QApplication.processEvents()
        time.sleep(.002)
        assert time.monotonic() < end


@pytest.fixture
def main(tmp_path):
    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    w = MainWindow(ws, QSettings(str(tmp_path / "m.ini"), QSettings.IniFormat))
    w.show()
    app.processEvents()
    yield w
    w.microscope.finish_movie()
    ws.shutdown()
    ws.poll()
    assert w.close()
    w.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    gc.collect()


def test_live_window(main, monkeypatch):
    p = main.microscope
    p.live.click()
    until(lambda: p.full_frame is not None)
    client = p.feed.client
    times = []
    paint = Canvas.paintEvent

    def timed(canvas, event):
        paint(canvas, event)
        if canvas.image is not None:
            times.append(time.perf_counter() - start)

    monkeypatch.setattr(Canvas, "paintEvent", timed)
    start = time.perf_counter()
    QTest.keyClick(main, Qt.Key_F8)
    until(lambda: times)
    print("F8 to paint ms", times[0] * 1000)
    assert times[0] < .2
    v = main.large_view
    assert p.view.text() == "In microscope view"
    assert v.gain.currentText() == p.gain.currentText()
    v.exposure.activated.emit(v.exposure.findData(55))
    until(lambda: p.feed.info["exposure_ms"] == 55 and v.gain.isEnabled())
    assert p.exposure.currentText() == v.exposure.currentText() == "55 ms"
    assert v.canvas.image is p.full_frame
    assert 0 < p.sharpness < 1
    v.canvas.set_zoom(1.)
    v.canvas.magnify(1.2)
    assert v.canvas.zoom == 1.2
    QTest.mouseDClick(v.canvas, Qt.LeftButton)
    assert v.canvas.zoom == 0

    def name(parent, *args, **kwargs):
        assert parent is v
        return "test", True

    monkeypatch.setattr(QInputDialog, "getText", name)
    v.resize(760, 460)
    until(v.photos.button.isVisible)
    v.photos.button.click()
    assert v.photos.popup.isVisible()
    v.record.click()
    for shelf in (p.photos, v.photos):
        assert not shelf.isEnabled() and (shelf.popup is None or not shelf.popup.isVisible())
        shelf.show_popup()
        assert shelf.popup is None or not shelf.popup.isVisible()
    movie = p.movie
    assert movie and not v.gain.isEnabled()
    assert p.folder_button.parentWidget() is p.header
    v.snapshot.click()
    assert not main.snapshot_action.isEnabled() and not p.snapshot_button.isEnabled()
    until(lambda: p.recent_photos.count())
    assert p.folder_button.isEnabled() and main.snapshot_action.isEnabled()
    assert v.isActiveWindow()
    QTest.keyClick(v, Qt.Key_F7)
    until(lambda: p.recent_photos.count() == 2)
    QTest.keyClick(v, Qt.Key_Escape)
    until(lambda: main.isActiveWindow())
    assert not v.isVisible() and not p.view.pixmap().isNull()
    assert p.movie is movie and p.feed.client is client and p.feed.state == "live"
    count = movie.count
    until(lambda: movie.count > count)
    QTest.mouseDClick(p.view, Qt.LeftButton)
    assert main.large_view is v and v.isVisible()
    QTest.keyClick(v, Qt.Key_F8)
    assert not v.isVisible()
    p.video_button.click()
    assert p.movie is None
    p.expand.click()
    until(v.isActiveWindow)
    v.close_button.setFocus()
    assert v.close_button.hasFocus()
    rect = v.geometry()
    for checked in (False, True, False):
        v.pin.click()
        QApplication.processEvents()
        assert v.geometry() == rect and v.close_button.hasFocus()
        assert bool(v.windowHandle().flags() & Qt.WindowStaysOnTopHint) == checked
        assert bool(v.windowFlags() & Qt.WindowStaysOnTopHint) == checked
    assert v.isVisible() and p.pause_message and not v.windowFlags() & Qt.WindowStaysOnTopHint
    v.hide()
    assert not v.subscribed and p.pause_message is None
    main.open_microscope()
    v.close_button.click()
    assert not v.isVisible() and p.feed.state == "live"


def test_layout_and_source(main, tmp_path):
    p = main.microscope
    p.select_source(False)
    QTest.keyClick(main, Qt.Key_F8)
    QTest.mouseDClick(p.view, Qt.LeftButton)
    p.expand.click()
    assert main.large_view is None and p.expand.isHidden()
    p.select_source(True)
    p.expand.click()
    v = main.large_view
    v.setStyleSheet(main.theme.stylesheet())
    assert v.windowFlags() & Qt.WindowStaysOnTopHint
    p.show_image(tmp_path / "missing.tif")
    assert p.view.text() == p.pause_message
    rect = default_rect(QRect(0, 0, 1536, 824))
    assert rect == QRect(300, 34, 1218, 778)
    for size in (rect.size(), v.minimumSize()):
        v.resize(size)
        for compact in (False, True):
            v.collapse(compact)
            QApplication.processEvents()
            assert v.size() == size
            assert v.canvas.parentWidget().rect().contains(v.canvas.geometry())
            assert v.rect().contains(v.side.geometry())
            assert not any(s.isVisible() and s.orientation() == Qt.Horizontal for s in v.findChildren(QScrollBar))
            if not compact:
                width = v.canvas.width()
            else:
                assert v.canvas.width() > width
                assert v.readings["i"][0].y() == v.readings["r"][0].y() < 90
                assert v.large_focus.isVisible() and not v.plot_widget.isVisible()
    v.setGeometry(10, 45, 770, 500)
    v.canvas.set_zoom(2.)
    v.close()
    main.dispose_microscope()
    main.open_microscope()
    restored = main.large_view
    assert restored.compact and restored.canvas.zoom == 2
    assert restored.geometry() == QRect(10, 45, 770, 500)
    restored.fold.click()
    assert not restored.compact and restored.plot_widget.isVisible()
    restored.close()
    assert not p.settings.value(KEY + "compact", type=bool)
    p.settings.setValue(KEY + "rect", QRect(-5000, 0, 770, 500))
    main.open_microscope()
    assert restored.geometry() == default_rect(main.screen().availableGeometry())
    restored.setGeometry(10, 45, 770, 500)
    restored.close()
    p.settings.setValue(KEY + "screen", "different DPI")
    main.open_microscope()
    assert restored.geometry() == default_rect(main.screen().availableGeometry())
    p.select_source(False)
    assert not restored.isVisible() and p.pause_message is None


@pytest.mark.parametrize("compact", [False, True])
def test_readings_fit_without_moving_neighbours(main, compact):
    from PySide6.QtWidgets import QLabel

    main.ui_timer.stop()
    main.open_microscope()
    view = main.large_view
    view.resize(760, 460)
    view.collapse(compact)
    QApplication.processEvents()
    visible = [item for pair in view.readings.values() for item in pair if item.isVisible()]
    original = [item.geometry() for item in visible]
    values = [("0.0 pA", "—"), ("-1234.5 pA", "1.23e+05 Ω"), ("-1234.56 pA", "-1.23e+05 GΩ"),
              ("— Not connected", "9.99 MΩ"), ("-123456.78 pA", "-1.234e-05 Ω")]
    for current, resistance in values:
        main.measure.rows["i"].setText(current)
        main.measure.rows["r"].setText(resistance)
        view.sync()
        QApplication.processEvents()
        assert original == [item.geometry() for item in visible]
        for key, (line, caption) in view.readings.items():
            if not line.isVisible():
                continue
            assert line.x() == caption.x() and line.alignment() & Qt.AlignLeft
            expected = {"i": current, "r": resistance, "Motor Z": "— Not connected",
                        "Piezo Z": "— Not connected"}.get(key, line.toolTip())
            assert QTextDocumentFragment.fromHtml(line.text()).toPlainText().strip() == expected
            # An unconstrained label measures both rich text spans together.
            probe = QLabel()
            probe.setFont(line.font())
            probe.setTextFormat(line.textFormat())
            probe.setText(line.text())
            assert probe.sizeHint().width() <= line.contentsRect().width(), (key, expected)
            assert probe.sizeHint().height() <= line.contentsRect().height(), (key, expected)
    view.collapse(not compact)
    QApplication.processEvents()
    line = view.readings["i"][0]
    assert line.sizeHint().width() <= line.contentsRect().width()
    if compact:
        assert "font-size:17px" in line.text()


@pytest.mark.parametrize("opened_after_stop", [False, True])
def test_large_window_marks_last_readings(main, opened_after_stop):
    def ink(label):
        return label.palette().color(label.foregroundRole()).name()

    main.ui_timer.stop()
    if not opened_after_stop:
        main.open_microscope()
    main.toggle_monitoring(True)
    until(lambda: main._update_ui() or main.measure.rows["i"].text() != "—")
    main.toggle_monitoring(False)
    main._update_ui()
    if opened_after_stop:
        main.open_microscope()
    view, muted = main.large_view, main.theme["muted"].lower()
    view.resize(760, 460)
    view.collapse(False)
    title = view.reading_title
    assert title.text() == "Last readings"
    assert all(ink(view.readings[key][0]) == muted for key in "rign")
    assert ink(view.readings["cmd"][0]) == main.theme["trace_v"].lower(), "the command is not a reading"
    main.ws.last_error = "device removed"
    QApplication.processEvents()
    width = view.side.width()
    main._update_ui()
    view.sync()
    for _ in range(8):
        QApplication.processEvents()
    assert view.side.width() == width
    assert title.text() == "Last · DAQ fault" and title.toolTip() == "Last readings · DAQ fault"
    assert title.sizeHint().width() <= title.width()
    view.resize(1218, 778)
    view.sync()
    for _ in range(8):
        QApplication.processEvents()
    assert title.text() == "Last readings · DAQ fault" and title.sizeHint().width() <= title.width()
    main.toggle_monitoring(True)
    main._update_ui()
    view.sync()
    assert title.text() == "Readings"
    assert ink(view.readings["i"][0]) == main.theme["trace_i"].lower()
    assert ink(view.readings["g"][0]) == main.theme["text"].lower()
    until(lambda: main._update_ui() or main.ws.acquisition.ring.end)
    main.ws.acquisition.stats["saturated"] = {main.measure.cur.name}
    main._update_ui()
    view.sync()
    assert view.readings["i"][0].value == "Saturated" and view.readings["n"][0].value == "—"
    assert ink(view.readings["i"][0]) == main.theme["rec"].lower()


def test_compact_reading_size_is_independent_of_value(main, monkeypatch):
    import re
    from unittest.mock import Mock
    from PySide6.QtWidgets import QLabel

    main.ui_timer.stop()
    main.open_microscope()
    view = main.large_view
    view.resize(1218, 778)
    current, resistance = (view.readings[key][0] for key in ("i", "r"))

    measure = Mock(wraps=current._compact_sizes)
    monkeypatch.setattr(current, "_compact_sizes", measure)

    def sizes(line):
        return tuple(map(int, re.findall(r"font-size:(\d+)px", line.text())))

    for compact in (True, False, True):
        view.collapse(compact)
        QApplication.processEvents()
        initial = sizes(current)
        assert len(initial) == 2
        measure.reset_mock()
        if not compact:
            assert initial == (17, 12)
        cells = [item for key in ("i", "r") for item in view.readings[key]]
        geometry = [item.geometry() for item in cells]
        values = ("999.9", "-1000.0", "99999.9", "-99999.9", "-1000.00", "-99999.99", "-123456.78")
        for value in (*values, *reversed(values)):
            main.measure.rows["i"].setText(f"{value} pA")
            main.measure.rows["r"].setText("-1.23e+05 GΩ" if value.startswith("-") else "1.23e+05 Ω")
            view.sync()
            QApplication.processEvents()
            assert [item.geometry() for item in cells] == geometry
            for line in (current, resistance):
                assert sizes(line) == initial, line.text()
                probe = QLabel(line.text(), textFormat=Qt.RichText)
                probe.setFont(line.font())
                assert probe.sizeHint().width() <= line.contentsRect().width(), line.text()
                assert probe.sizeHint().height() <= line.contentsRect().height(), line.text()
        measure.assert_not_called()
        if compact:
            QApplication.sendEvent(view, QEvent(QEvent.DevicePixelRatioChange))
            assert measure.called and sizes(current) == initial


def test_keys_and_readings(main, monkeypatch):
    main.open_microscope()
    v = main.large_view
    until(v.isActiveWindow)
    QTest.keyClick(v, Qt.Key_F5)
    until(lambda: main.ws.monitoring and v.curve.xData is not None)
    QTest.keyClick(v, Qt.Key_F9)
    until(lambda: "Recording" in v.output.text())
    assert main.ao_value.text() in v.output.text()
    assert v.protocol.text() == main.protocol_status and "Protocol: Idle" in v.protocol.text()
    for key in ("i", "r", "n", "g", "cmd"):
        actual = QTextDocumentFragment.fromHtml(v.readings[key][0].text()).toPlainText().strip()
        source = main.ao_value if key == "cmd" else main.measure.rows[key]
        assert actual == source.text()
    v.plot_widget.setYRange(-999, 999)
    v.fit_y.click()
    assert v.plot_widget.getViewBox().autoRangeEnabled()[1]
    for key in ("Motor Z", "Piezo Z"):
        assert "Not connected" in v.readings[key][0].text()
    stopped = []
    stop = main.ws.stop_all
    monkeypatch.setattr(main.ws, "stop_all", lambda: stopped.append(True) or stop())
    QTest.keyClick(v, Qt.Key_F12)
    assert stopped


def test_local_escape_and_view_controls(main):
    main.open_microscope()
    v = main.large_view
    until(v.isActiveWindow)
    main.activateWindow()
    until(main.isActiveWindow)
    QTest.keyClick(main, Qt.Key_Escape)
    assert v.isVisible()
    v.activateWindow()
    until(v.isActiveWindow)
    v.live.click()
    until(lambda: v.canvas.image is not None)
    c = v.canvas
    assert c.cross
    v.cross.click()
    assert not c.cross
    v.cross.click()
    assert c.cross
    v.actual.click()
    until(lambda: "1:1" in c.overlay.text())
    assert c.scale() == 1 and "1280×1024" in c.overlay.text()
    v.plus.click()
    assert c.zoom == 1.2
    v.minus.click()
    assert c.zoom == 1
    center = c.rect().center()
    event = QWheelEvent(center, c.mapToGlobal(center), QPoint(), QPoint(0, 120),
                        Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
    QApplication.sendEvent(c, event)
    assert c.zoom == 1.2
    QTest.mousePress(c, Qt.LeftButton, pos=center)
    QTest.mouseMove(c, center + QPoint(25, 10))
    QTest.mouseRelease(c, Qt.LeftButton, pos=center + QPoint(25, 10))
    assert c.offset == QPointF(25, 10)
    v.fit.click()
    assert c.zoom == 0 and c.offset.isNull()
    QTest.keyClick(v, Qt.Key_Escape)
    assert not v.isVisible()


def benchmark():
    pixels = Simulated(None).snapshot(8)
    blurred = np.asarray(Image.fromarray(pixels).filter(ImageFilter.GaussianBlur(5)))
    start = time.perf_counter()
    for _ in range(300):
        sharpness(pixels)
    return sharpness(pixels), sharpness(blurred), (time.perf_counter() - start) * 1000 / 300


def test_focus(main, monkeypatch):
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
        sharp, blurred, ms = pool.submit(benchmark).result()
    print("focus sharp, blurred, worker ms", sharp, blurred, ms)
    assert sharp > 2 * blurred and ms < 5
    main.open_microscope()
    v = main.large_view
    p = main.microscope
    p.live.click()
    until(lambda: p.full_frame is not None)
    v.setStyleSheet(main.theme.stylesheet())
    v.collapse(True)
    QApplication.processEvents()
    assert v.focus.height() <= 4 and not v.focus.isTextVisible()
    assert v.focus_value.isVisible() and v.focus_value.height() >= v.focus_value.fontMetrics().height()
    assert v.focus_value.text() == f"{p.sharpness:.3f}"
    initial = v.focus_value.text()
    # Different frames can round to the same value. Feed a known change.
    p.full_frame = p.full_frame.copy()
    p.sharpness = .812
    with monkeypatch.context() as patch:
        patch.setattr(time, "monotonic_ns", lambda: v.next_focus_ns - 1)
        v.frame()
        assert v.focus.value() == 812 and v.focus_value.text() == initial
        patch.setattr(time, "monotonic_ns", lambda: v.next_focus_ns)
        v.frame()
    assert v.focus_value.text() == v.large_focus.text() == "0.812" != initial
    start = time.perf_counter()
    for _ in range(100):
        v.canvas.image = None
        v.frame()
    elapsed = (time.perf_counter() - start) * 10
    print("UI metadata ms", elapsed)
    assert elapsed < 1
    start = time.perf_counter()
    for _ in range(100):
        v.canvas.image = None
        v.frame()
        v.canvas.repaint()
    print("UI including offscreen image paint ms", (time.perf_counter() - start) * 10)


def test_shared_naming_and_controls(main, monkeypatch):
    import re
    from PySide6.QtWidgets import QWidget
    main.open_microscope()
    v, p = main.large_view, main.microscope
    monkeypatch.setattr(QInputDialog, "getInt", lambda *_: (12, True))
    v.cell_button.click()
    assert p.cell_button.text() == v.cell_button.text() == "Cell12"
    v.pipette_button.click()
    assert p.pipette_button.isChecked()
    p.note.setText("one")
    assert v.note.text() == "one"
    v.note.setText("two")
    assert p.note.text() == "two"
    assert v.context.text() == p.contexts[-1][4] + ".tif"
    v.resize(760, 460)
    v.live.click()
    until(lambda: v.canvas.image is not None)
    v.actual.click()
    until(lambda: "1:1" in v.canvas.overlay.text())
    assert v.context.isVisible() and v.canvas.rect().contains(v.canvas.overlay.geometry())
    assert v.exposure.geometry().right() < v.controls.gain_label.x()
    for obj in v.findChildren(QWidget):
        assert not re.search(r"[一-龥]", obj.toolTip() + str(getattr(obj, "text", lambda: "")()))


def test_disconnected_gain_and_status_message(main):
    main.resize(1536, 824)
    main.statusBar().showMessage("Snapshot saved")
    main._update_ui()
    assert main.stage_label.isHidden()
    main.statusBar().clearMessage()
    assert main.stage_label.isVisible()
    main._update_ui()
    assert main.stage_label.isVisible()
    assert main.stage_label.text() == "SICM ○ not connected"
    main.open_microscope()
    view = main.large_view
    assert view.gain.currentText() == "—" and not view.gain.isEnabled()


def add_test_photo(panel, path, gray):
    from PySide6.QtGui import QImage

    image = QImage(40, 30, QImage.Format_Grayscale8)
    image.fill(gray)
    assert image.save(str(path))
    panel._add_photo(path)


def test_recent_owners_and_selection(main, tmp_path, monkeypatch):
    from PySide6.QtGui import QDesktopServices

    p = main.microscope
    p.setFixedSize(343, 198)
    main.open_microscope()
    v = main.large_view
    v.resize(760, 460)
    for i in range(12):
        add_test_photo(p, tmp_path / f"Cell1_long_filename_{i}.tif", 20 + i)
    until(lambda: p.photos.button.isVisible() and v.photos.button.isVisible())
    for row, (widget, owner) in enumerate(((p, main), (v, v)), 1):
        shelf = widget.photos
        shelf.button.click()
        popup = shelf.popup
        assert popup.parentWidget() is owner and popup.windowType() == Qt.Popup
        assert popup.windowHandle().transientParent() is owner.windowHandle()
        assert bool(popup.windowFlags() & Qt.WindowStaysOnTopHint) == (owner is v)
        assert owner.screen().availableGeometry().contains(popup.geometry())
        assert QApplication.activePopupWidget() is popup
        action = popup.actions()[row]
        QTest.mouseClick(popup, Qt.LeftButton, pos=popup.actionGeometry(action).center())
        assert not popup.isVisible() and QApplication.activePopupWidget() is None
        until(lambda: p.current.name.endswith(f"_{11 - row}.tif"))
        assert v.canvas.image is not None
        assert v.canvas.image.pixelColor(0, 0).red() == 31 - row
        assert v.photos.list.selectionModel() is p.recent_photos.selectionModel()
        assert p.recent_photos.selectedItems() == [p.recent_photos.item(row)]
        shelf.button.click()
        assert popup.isVisible()
        p.releasing = True
        p._refresh()
        assert not popup.isVisible()
        shelf.show_popup()
        assert not popup.isVisible()
        p.releasing = False
        p._refresh()
    for pinned in (False, True):
        v.pin.click()
        v.photos.button.click()
        popup = v.photos.popup
        assert bool(popup.windowHandle().flags() & Qt.WindowStaysOnTopHint) == pinned
        QTest.keyClick(popup, Qt.Key_Escape)
        assert not popup.isVisible() and v.isVisible()
    p.setFixedSize(480, 380)
    v.resize(1000, 700)
    until(lambda: v.photos.list.isVisible() and p.recent_photos.isVisible())
    p._add_photo(tmp_path / "new.tif")
    for shelf in (p.photos, v.photos):
        view = shelf.list
        assert view.viewport().height() >= 3 * view.sizeHintForRow(0)
        assert view.textElideMode() == Qt.ElideMiddle
        assert view.currentIndex().row() == 3
        first = view.model().index(0, 0)
        assert first.data(Qt.ToolTipRole).endswith("new.tif")
        assert first.data(Qt.BackgroundRole)
    until(lambda: not first.data(Qt.BackgroundRole))
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    for shelf in (p.photos, v.photos):
        shelf.list.doubleClicked.emit(first)
        assert shelf.list.isVisible()
    assert opened == [str(tmp_path / "new.tif")] * 2


def test_window_popups(main, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QFileDialog

    main.open_microscope()
    v, p = main.large_view, main.microscope
    for widget, owner in ((p, main), (v, v)):
        menu = widget.device_menu.menu()
        assert menu.parentWidget().window() is owner
        assert p.nis_action in menu.actions() and p.direct_action in menu.actions()
        menu.popup(QPoint(20, 20))
        assert menu.windowType() == Qt.Popup
        assert menu.windowHandle().transientParent() is owner.windowHandle()
        assert owner.screen().availableGeometry().contains(menu.geometry())
        menu.hide()
        seen = []

        def dismiss():
            dialog = QApplication.activeModalWidget()
            seen.append((dialog.parentWidget(), dialog.windowType(), dialog.windowHandle().transientParent()))
            dialog.reject()

        QTimer.singleShot(0, dismiss)
        widget.cell_button.click()
        assert seen == [(owner, Qt.Dialog, owner.windowHandle())]
        p.full_frame = QImage(64, 64, QImage.Format_Grayscale8)
        p.region_action.setEnabled(True)
        region = next(a for a in menu.actions() if a.text() == p.region_action.text())
        QTimer.singleShot(0, dismiss)
        region.trigger()
        assert seen.pop() == (owner, Qt.Dialog, owner.windowHandle())
        QTimer.singleShot(0, dismiss)
        p.video_button.setEnabled(True)
        widget.toggle_movie()
        assert seen.pop() == (owner, Qt.Dialog, owner.windowHandle())
        p.full_frame = None
        parents = []
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda parent, *a: parents.append(parent))
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda parent, *a: (parents.append(parent), ""))
        for action in menu.actions():
            if action.text() in (p.folder_choice.text(), p.file_choice.text()):
                action.trigger()
        assert parents == [owner, owner]
        p.camera_controls.setEnabled(True)
        for combo in (widget.exposure, widget.gain):
            combo.setEnabled(True)
            combo.addItem("test")
            combo.showPopup()
            popup = combo.view().window()
            assert popup.windowType() == Qt.Popup
            assert popup.parentWidget().window() is owner
            assert popup.windowHandle().transientParent() is owner.windowHandle()
            combo.setEnabled(False)
            assert not popup.isVisible()


def test_header_widths(main):
    main.open_microscope()
    v = main.large_view
    v.note.setText("before peptide 50nM " * 5)
    for width in (760, 820, 909, 910, 990, 1000, 1018, 1059, 1060, 1218, 1500, 760):
        v.resize(width, {760: 460, 1218: 778, 1500: 820}.get(width, 600))
        QApplication.processEvents()
        assert v.width() == width
        assert v.actions.rect().contains(v.snapshot.geometry())
        assert v.note.x() - v.note_label.geometry().right() <= 6
        assert v.note_label.x() - v.pipette_button.geometry().right() >= 13
        assert 220 <= v.note.width() <= 520
        assert v.context.isVisible() and v.context.width() > 150
        assert v.context.text() == main.microscope.contexts[-1][4] + ".tif"
        assert v.note.y() > v.stop.geometry().bottom()
        naming = (v.cell_button, v.pipette_button, v.note_label, v.note, v.context)
        assert all(a.geometry().right() < b.x() for a, b in zip(naming, naming[1:]))
        assert all(w.geometry().contains(w.x(), v.note.geometry().center().y()) for w in naming)
        assert v.output.isVisible() and v.protocol.isVisible()
        if width < 1060:
            assert v.summary.y() > v.note.geometry().bottom(), width
        else:
            assert v.summary.geometry().bottom() < v.note.y()
            assert v.summary.x() - v.controls.status.geometry().right() - 1 >= 12
            assert v.summary.geometry().right() < v.device_menu.x()
        assert v.stop.mapTo(v, v.stop.rect().topRight()).x() == width - 18
        row = (v.controls.status, v.device_menu,
               v.pin, v.close_button, v.stop)
        assert all(a.geometry().right() < b.x() for a, b in zip(row, row[1:]))


@pytest.mark.real_message_prompts
def test_camera_prompts_follow_initiator(main, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    main.open_microscope()
    p, v = main.microscope, main.large_view
    monkeypatch.setattr(p, "_connect_camera", lambda: None)
    seen = []

    def dismiss():
        box = QApplication.activeModalWidget()
        seen.append((type(box), box.parentWidget(), box.windowType(),
                     box.windowHandle().transientParent() is owner.windowHandle()))
        box.reject()

    for widget, owner in ((p, main), (v, v)):
        for state, data in (("nis", "Close NIS first."), ("confirm", {123})):
            widget.live.click()
            p.direct_active = True
            QTimer.singleShot(0, dismiss)
            p._feed_changed(state, data)
            assert seen.pop() == (QMessageBox, owner, Qt.Dialog, True)


def test_recent_live_dismissal(main, tmp_path, monkeypatch):
    """Exercise the popup while the main window alone is receiving frames."""
    p = main.microscope
    p.setFixedSize(343, 198)
    p.live.click()
    until(lambda: p.full_frame is not None and p.photos.button.isVisible())
    path = tmp_path / "Cell1_E.coli.tif"
    assert p.full_frame.save(str(path))
    p._add_photo(path)
    from PySide6.QtCore import QThread
    from PySide6.QtWidgets import QMenu

    select = p.select_photo
    calls, nested = [], []
    level = QThread.currentThread().loopLevel()

    def traced_select(item):
        calls.append((QApplication.activePopupWidget(), QThread.currentThread().loopLevel()))
        with monkeypatch.context() as patch:
            patch.setattr(QApplication, "processEvents", lambda *args: nested.append("processEvents"))
            select(item)

    monkeypatch.setattr(p, "select_photo", traced_select)
    for how in ("outside", "escape", "select"):
        assert main.large_view is None
        QTest.mouseClick(p.photos_button, Qt.LeftButton)
        menu = QApplication.activePopupWidget()
        assert isinstance(menu, QMenu) and menu is p.photos.popup
        frame = p.frame_number
        until(lambda: p.frame_number >= frame + 2)
        assert QApplication.activePopupWidget() is menu
        if how == "outside":
            # A grabbed mouse press arrives at the popup with an out-of-bounds position.
            QTest.mouseClick(menu.windowHandle(), Qt.LeftButton, pos=QPoint(-20, -20))
        elif how == "escape":
            QTest.keyClick(menu, Qt.Key_Escape)
        else:
            assert len(menu.actions()) == 1
            row = menu.actionGeometry(menu.actions()[0])
            assert menu.height() - row.bottom() <= 8
            QTest.mouseClick(menu, Qt.LeftButton, pos=row.center())
            assert not calls and not menu.isVisible()
        QApplication.processEvents()
        assert not menu.isVisible() and QApplication.activePopupWidget() is None
        assert main.isActiveWindow()
        QTest.mouseClick(p.note, Qt.LeftButton)
        QTest.keyClicks(p.note, "x")
        assert p.note.hasFocus() and p.note.text().endswith("x")
        p.note.clear()
    assert calls == [(None, level)] and not nested
    assert p.photo_mode and p.current == path
    until(lambda: p.feed.state == "paused")


def test_hidden_view_does_not_intercept_photo_escape(main):
    p = main.microscope
    p.setFixedSize(343, 198)
    main.open_microscope()
    main.large_view.close()
    until(lambda: main.isActiveWindow() and p.photos_button.isVisible())
    p.photos_button.click()
    menu = p.photos.popup
    assert QApplication.activePopupWidget() is menu
    QTest.keyClick(menu, Qt.Key_Escape)
    assert QApplication.activePopupWidget() is None
    assert not menu.isVisible() and not main.large_view.isVisible()


@pytest.mark.parametrize("state", ["disconnected", "paused", "live"])
def test_recent_photo_pixels(main, tmp_path, state):
    p = main.microscope
    for gray in (40, 90, 140, 190):
        add_test_photo(p, tmp_path / f"photo_{gray}.tif", gray)
    for large, inline, row in ((True, True, 1), (True, False, 2), (False, True, 3), (False, False, 0)):
        if large:
            main.open_microscope()
            widget = main.large_view
            widget.resize(760, 600 if inline else 460)
        else:
            main.large_view.close()
            widget = p
            p.setFixedSize(343, 320 if inline else 198)
        if state != "disconnected":
            p.live.click()
            until(lambda: p.feed.state == "live" and p.full_frame is not None)
            if state == "paused":
                p.live.click()
                until(lambda: p.feed.state == "paused")
        shelf = widget.photos
        until(lambda: shelf.isEnabled() and shelf.list.isVisible() == inline and shelf.button.isVisible() != inline)
        if inline:
            view = shelf.list
            index = view.model().index(row, 0)
            QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.visualRect(index).center())
        else:
            shelf.button.click()
            menu = shelf.popup
            QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(menu.actions()[row]).center())
        gray = 190 - 50 * row
        until(lambda: p.current == tmp_path / f"photo_{gray}.tif")
        if state != "disconnected":
            until(lambda: p.feed.state == "paused")
        image = widget.canvas.image if large else p.view.pixmap().toImage()
        assert image is not None and not image.isNull()
        assert image.pixelColor(0, 0).red() == gray


def test_recent_menu_does_not_reactivate_inactive_app(main, monkeypatch):
    p = main.microscope
    p.setFixedSize(343, 198)
    until(p.photos_button.isVisible)
    activated = []
    monkeypatch.setattr(main, "activateWindow", lambda: activated.append(True))
    p.photos_button.click()
    assert p.photos.popup.isVisible()
    monkeypatch.setattr(QApplication, "applicationState", lambda: Qt.ApplicationInactive)
    p.photos.popup.close()
    QApplication.processEvents()
    assert not activated


@pytest.mark.parametrize("width", [760, 1060, 1218, 1500])
def test_live_readout_geometry(main, width, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from PySide6.QtGui import QImage

    main.resize(1536, 824)
    main.open_microscope()
    v, p = main.large_view, main.microscope
    v.resize(width, 600)
    p.note.setText("before peptide 50nM")
    main.ui_timer.stop()
    QApplication.processEvents()
    with monkeypatch.context() as patch:
        patch.setattr(p.feed, "state", "live")
        patch.setattr(p.feed, "info", dict(exposure_ms=40))
        patch.setattr(p, "direct_active", True)
        p._readback(p.feed.info)
        base = now = time.monotonic_ns()
        patch.setattr(time, "monotonic_ns", lambda: now)
        adjust = Mock(wraps=v.canvas.overlay.adjustSize)
        patch.setattr(v.canvas.overlay, "adjustSize", adjust)
        widgets = (v.controls.status, v.summary, v.output, v.protocol, v.device_menu, v.pin,
                   v.close_button, v.stop, v.cell_button, v.pipette_button, v.note, v.context,
                   v.focus, v.focus_value, v.canvas.overlay, p.status, p.folder_button,
                   p.device_menu, p.note, p.live, p.video_button, p.view, p.overlay.caption,
                   main.st["camera"], main.st["rate"], main.stage_label)
        permanent = (main.video_label, main.st["buf"], main.st["drop"], main.st["disk"])
        if hasattr(QFont, "Tag") and hasattr(QFont, "featureValue"):
            # Reparenting into the final layout can reset a font set too early.
            for label in (v.controls.status, p.status, p.video_button, v.record, main.st["camera"],
                          main.video_label, v.output, v.protocol, v.canvas.overlay, p.overlay.caption,
                          v.overlay.caption, v.focus_value, v.large_focus, v.readings["i"][0]):
                assert label.font().featureValue(QFont.Tag("tnum")) == 1, label.text()

        def geometry(group):
            return [(widget.mapTo(widget.window(), QPoint()), widget.size()) for widget in group]

        for i, seconds in enumerate((None, None, 1, 8, 3599, 3600, 6000, 36001)):
            now = base + i * 250_000_000
            p.frame_number = 10 ** i - 1
            p.arrival_ns = p.wait_ns = now - (1, 8, 99, 111, 888, 999, 1000, 2200)[i] * 1_000_000
            p.full_frame = QImage(32, 32, QImage.Format_Grayscale8)
            p.full_frame.fill(40)
            p.fps = ("9.9", "10.0", "11.1", "12.8")[i % 4] + " fps"
            p.sharpness = i / 10
            movie = None if seconds is None else SimpleNamespace(started=time.time() - seconds)
            patch.setattr(p, "movie", movie)
            p._refresh()
            v.frame()
            main._update_ui()
            QApplication.processEvents()
            QApplication.processEvents()
            assert f"#{p.frame_number} " in v.canvas.overlay.text()
            assert p.overlay.caption.text() in v.canvas.overlay.text()
            assert v.focus_value.text() == f"{p.sharpness:.3f}"
            assert p.fps in main.st["camera"].text()
            if i == 0:
                initial = geometry(widgets)
            assert geometry(widgets) == initial
            if seconds is not None:
                assert main.video_label.isVisible()
                if seconds == 1:
                    recording = geometry(permanent)
                assert geometry(permanent) == recording
                for label in (p.status, v.controls.status, main.st["camera"], main.video_label):
                    assert label.sizeHint().width() <= label.width(), label.text()
        adjust.assert_not_called()
        previous = v.canvas.overlay.text()
        p.frame_number += 1
        now += 249_000_000
        p._refresh()
        v.frame()
        assert v.canvas.overlay.text() == previous and p.overlay.caption.text() in previous
        now += 1_000_000
        p._refresh()
        v.frame()
        assert v.canvas.overlay.text() != previous and p.overlay.caption.text() in v.canvas.overlay.text()
        p.frame_number += 1
        p.flash.emit()
        assert f"#{p.frame_number} " in v.canvas.overlay.text()
        p.frame_number += 1
        p.feed.state = "pausing"
        p._refresh()
        assert f"#{p.frame_number} " in v.canvas.overlay.text()


def test_countdown_reuses_text_but_advances_progress(main, monkeypatch):
    from unittest.mock import Mock
    overlay = main.microscope.overlay
    update = Mock(wraps=overlay.caption.setText)
    monkeypatch.setattr(overlay.caption, "setText", update)
    overlay.display("Next frame in 1.0 s", .01)
    overlay.display("Next frame in 1.0 s", .04)
    update.assert_called_once()
    assert overlay.progress.value() == 40
    overlay.display("Next frame in 0.9 s", .10)
    assert update.call_count == 2 and overlay.progress.value() == 100
