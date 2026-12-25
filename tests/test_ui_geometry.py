"""Real Qt layouts must not move controls during acquisition state changes."""
import time

import pytest

pytest.importorskip('PySide6')
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QListWidget, QPushButton


def settle(app):
    for _ in range(8):
        app.processEvents()


@pytest.fixture(params=['light', 'dark'])
def window(request, tmp_path, ui_sim_clock):
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / 'settings.ini'), QSettings.IniFormat)
    settings.setValue('ui/theme', request.param)
    ws = Workstation(default_profile(), data_root=tmp_path / 'data', library_dir=tmp_path / 'lib')
    w = MainWindow(ws, settings)
    w.show()
    w.ui_timer.stop()
    settle(app)
    yield app, w
    ws.shutdown()
    ws.poll()
    w.close()
    settle(app)


def controls(w):
    return [w.monitor_b, w.record_b, w.stop_b, w.zero_b, w.run_b, w.protocol_actions,
            w.arm_b, w.rate_combo, w.win_combo, w.quick.step.prev_b,
            w.quick.step.run_b, w.quick.step.next_b, w.quick.step.rep_b]


def snapshot(w):
    return [b.geometry().getRect() for b in controls(w)]


def test_state_labels_do_not_move_neighbors(window):
    app, w = window
    before = snapshot(w)
    for button, texts in [(w.monitor_b, ['Monitoring', 'Monitor']),
                          (w.record_b, ['Recording', 'Record']),
                          (w.arm_b, ['Armed', 'Arm'])]:
        for text in texts:
            button.setText(text)
            settle(app)
            assert snapshot(w) == before
    for mode in [1, 0, 1, 0]:
        w.quick.step.mode.setCurrentIndex(mode)
        settle(app)
        assert snapshot(w) == before


def test_press_checked_disabled_and_text_fit(window):
    app, w = window
    for button in controls(w):
        if not hasattr(button, 'setDown'):
            continue
        button.setEnabled(True)
        settle(app)
        before = snapshot(w)
        QTest.mousePress(button, Qt.LeftButton)
        settle(app)
        assert snapshot(w) == before
        # Release outside: test the pressed state without triggering output actions.
        QTest.mouseRelease(button, Qt.LeftButton, pos=button.rect().topLeft() - button.rect().bottomRight())
        for enabled in [False, True]:
            button.setEnabled(enabled)
            if button.isCheckable():
                button.setChecked(not button.isChecked())
            settle(app)
            assert snapshot(w) == before
        assert button.width() >= button.sizeHint().width(), button.text()
        assert button.height() >= button.sizeHint().height(), button.text()


def test_small_window_keeps_content_reachable(window):
    from PySide6.QtWidgets import QScrollArea
    app, w = window
    w.resize(1024, 700)
    settle(app)
    assert w.width() == 1024 and w.height() == 700
    for scroll, widget in ((w.control_scroll, w.session.trial_label), (w.experiment_scroll, w.tabs)):
        scroll.ensureWidgetVisible(widget)
        settle(app)
        assert scroll.viewport().rect().intersects(widget.rect().translated(widget.mapTo(scroll.viewport(), widget.rect().topLeft())))
    assert w.stop_b.visibleRegion().contains(w.stop_b.rect().center())
    w.quick.ensureWidgetVisible(w.quick.step.rep_b)
    settle(app)
    for button in controls(w):
        if hasattr(button, 'setDown'):
            assert button.width() >= button.sizeHint().width(), button.text()


def test_data_page_narrow_keeps_stop_all(window, tmp_path):
    from tools.dev.data_page_samples import build_experiment
    app, w = window
    path = build_experiment(tmp_path / 'data', long_seconds=3)['iv']
    w.resize(1024, 700)
    w.open_in_viewer(path)
    for _ in range(500):
        if not w.viewer.busy and w.file_catalog.future is None:
            break
        QTest.qWait(10)
    settle(app)
    viewer = w.viewer
    assert viewer.plots and w.width() == 1024 and w.height() == 700
    assert w.page_stop.visibleRegion().contains(w.page_stop.rect().center())
    for button in (viewer.measured, viewer.fit_b, viewer.details_b, viewer.export_b):
        assert button.width() >= button.sizeHint().width(), button.text()
        assert button.visibleRegion().contains(button.rect().center()), button.text()
    assert viewer.charts.main.geometry().height() > 100


def test_simulated_actions_preserve_geometry(window):
    app, w = window
    before = snapshot(w)
    def check():
        w._update_ui()
        settle(app)
        assert snapshot(w) == before
    QTest.mouseClick(w.monitor_b, Qt.LeftButton)
    assert w.ws.monitoring
    check()
    QTest.mouseClick(w.record_b, Qt.LeftButton)
    assert w.ws.recording.active is not None
    check()
    QTest.mouseClick(w.arm_b, Qt.LeftButton)
    assert w.ws.output.armed
    check()
    QTest.mouseClick(w.quick.step.run_b, Qt.LeftButton)
    assert w.ws.protocols.active
    check()
    QTest.qWait(150)
    check()
    QTest.mouseClick(w.stopp_b, Qt.LeftButton)
    for _ in range(100):
        w.ws.poll()
        if not w.ws.protocols.active:
            break
        QTest.qWait(20)
    assert not w.ws.protocols.active
    assert w.ws.recording.active is not None
    check()
    QTest.mouseClick(w.zero_b, Qt.LeftButton)
    check()
    QTest.mouseClick(w.record_b, Qt.LeftButton)
    for _ in range(100):
        w.ws.poll()
        if w.ws.recording.active is None:
            break
        QTest.qWait(20)
    assert w.ws.recording.active is None
    assert w.ws.monitoring
    check()
    QTest.mouseClick(w.monitor_b, Qt.LeftButton)
    assert not w.ws.monitoring
    check()


def test_larger_font_recomputes_reserved_width(window):
    from PySide6.QtGui import QFont
    app, w = window
    for button, labels in [(w.monitor_b, ['Monitor', 'Monitoring']),
                           (w.arm_b, ['Arm', 'Armed']),
                           (w.record_b, ['Record', 'Recording']),
                           (w.quick.step.run_b, ['Run All', 'Run Trial'])]:
        button.setText(labels[0])
        settle(app)
        original = button.sizeHint().width()
        font = QFont(button.font())
        font.setPointSize(20)
        button.setFont(font)
        settle(app)
        widths = []
        for text in labels:
            button.setText(text)
            settle(app)
            widths.append(button.sizeHint().width())
            assert button.width() >= button.sizeHint().width()
        assert widths[0] == widths[1]
        assert widths[0] > original


def test_output_readout_does_not_move_buttons(window):
    app, w = window
    before = snapshot(w)
    channel = w.ws.profile.channel(w.ws.profile.amplifier.command_channel)
    for value in [channel.out_min, -150, 0, 150, channel.out_max]:
        w.ao_value.setText(f'{value:.1f} {channel.unit}')
        settle(app)
        assert snapshot(w) == before


def test_initial_window_fits_available_screen(window):
    app, w = window
    available = w.screen().availableGeometry()
    assert w.frameGeometry().width() <= available.width()
    assert w.frameGeometry().height() <= available.height()


def test_manual_bias_apply_stays_readable_when_armed(window):
    from PySide6.QtGui import QColor

    app, w = window
    bias = w.quick.by_key["bias"]
    button = bias.apply_b
    QTest.mouseClick(w.monitor_b, Qt.LeftButton)
    settle(app)
    geometry = button.geometry()
    assert not button.isEnabled()
    QTest.mouseClick(w.arm_b, Qt.LeftButton)
    settle(app)
    assert button.isEnabled() and button.isVisible()
    assert button.geometry() == geometry
    # Sample the painted interior, away from both the border and the label.
    image = button.grab().toImage()
    x = int(5 * image.devicePixelRatio())
    assert image.pixelColor(x, image.height() // 2) == QColor(w.theme["accent"])
    bias.target.setValue(100)
    QTest.mouseClick(button, Qt.LeftButton)
    assert w.ws.output.hold_value(bias.channel_id) == 100


def test_manual_bias_return_updates_command_voltage(window):
    app, w = window
    bias = w.quick.by_key["bias"]
    QTest.mouseClick(w.monitor_b, Qt.LeftButton)
    QTest.mouseClick(w.arm_b, Qt.LeftButton)
    settle(app)
    bias.target.setValue(50)
    bias.apply_b.click()
    for requested, expected in [(0, 0), (-50, -50), (999999, -50)]:
        bias.ret.setValue(requested)
        bias.ret_b.click()
        assert w.ws.output.hold_value(bias.channel_id) == expected
        assert bias.target.value() == expected


def test_run_protocol_label_fits_before_menu_arrow(window):
    from PySide6.QtWidgets import QStyle, QStyleOptionToolButton

    app, w = window
    button = w.run_b
    for pixel_size in (None, 18, 22):
        if pixel_size:
            font = button.font()
            font.setPixelSize(pixel_size)
            button.setFont(font)
        settle(app)
        option = QStyleOptionToolButton()
        button.initStyleOption(option)
        menu = button.style().subControlRect(
            QStyle.CC_ToolButton, option, QStyle.SC_ToolButtonMenu, button)
        content = button.iconSize().width() + button.fontMetrics().horizontalAdvance(button.text())
        # The main area includes two padded edges and a gap between icon and text.
        assert menu.left() >= content + 2 * 8 + 4


def test_top_bar_keeps_control_widths_and_stop_at_the_right_edge(window):
    from lda.ui.main_window import RECORD_WIDTH
    app, w = window
    tiles = (w.input_tile, w.output_tile, w.zero_tile, w.protocol_tile, w.record_tile)
    fields = (w.session.exp, w.session.pip, w.session.trial, w.session.trial_no, w.session.trial_label)
    layouts, record_widths = [], {}
    for width in (1024, 1536, 1920):
        w.resize(width, 900)
        for action in (w.run_b, w.stopp_b):
            w.protocol_actions.setCurrentWidget(action)
            settle(app)
            w._update_ui()
            settle(app)
            preferred = max(w.run_b.sizeHint().width(), w.stopp_b.sizeHint().width())
            margins = w.protocol_tile.layout().contentsMargins()
            assert action.width() == preferred
            assert w.protocol_tile.width() == preferred + margins.left() + margins.right()
            # Every tile starts at the same place; only the Next file button may be longer.
            left = tuple(tile.mapTo(w, QPoint()).x() for tile in tiles)
            widths = tuple(widget.width() for widget in tiles[:-1] + fields)
            # The session fields follow the Next file button as one block.
            block = tuple(field.mapTo(w, QPoint()).x() - w.record_b.width() for field in fields)
            stop_margin = w.width() - w.stop_b.mapTo(w, QPoint()).x() - w.stop_b.width()
            layouts.append((left, widths, block, stop_margin, w.stop_b.width()))
            record_widths[width] = w.record_b.width()
            assert w.stop_b.visibleRegion().contains(w.stop_b.rect().center())
    assert all(layout == layouts[0] for layout in layouts)
    # Base width up to the lab resolution, where the bar is full; longer only into space that is free.
    assert record_widths[1024] == record_widths[1536] == RECORD_WIDTH[0]
    assert RECORD_WIDTH[0] < record_widths[1920] <= RECORD_WIDTH[1]
    w.resize(1920, 900)
    settle(app)
    assert w.session.file_note.width() == w.session.file_note.maximumWidth()   # the note field grew first
    assert w.control_scroll.horizontalScrollBar().maximum() == 0


def test_strip_tiles_respond_to_the_pointer_only_when_clickable(window):
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    app, w = window

    def hover(tile, inside):
        QApplication.sendEvent(tile, QEvent(QEvent.Enter if inside else QEvent.Leave))
        deadline = time.time() + 1.0
        while tile._level != tile.feedback and time.time() < deadline:      # let the fade finish
            settle(app)

    # Each tile is tinted with its own button's colour.
    theme = w.theme
    tints = [tile.tint.name().lower() for tile in
             (w.input_tile, w.output_tile, w.zero_tile, w.protocol_tile, w.record_tile)]
    assert tints == [theme[key].lower() for key in ("ok", "armed", "armed", "accent", "rec")]
    w.toggle_monitoring(False)
    w._update_ui()
    settle(app)
    before = snapshot(w)
    tile = w.input_tile
    assert tile.feedback == 0 and tile.cursor().shape() == Qt.PointingHandCursor
    hover(tile, True)
    assert tile.feedback == tile.HOVER and tile._level == tile.HOVER
    hover(tile, False)
    assert tile.feedback == 0 and tile._level == 0
    # Record, Zero and Run Protocol cannot be used yet: no tint, ordinary cursor.
    for tile in (w.record_tile, w.zero_tile, w.protocol_tile):
        hover(tile, True)
        assert tile.feedback == 0 and tile.cursor().shape() == Qt.ArrowCursor
        hover(tile, False)
    # Becoming available while the pointer rests on the tile lights it up; holding it down darkens it.
    hover(w.record_tile, True)
    w.toggle_monitoring(True)
    w._update_ui()
    settle(app)
    assert w.record_tile.feedback == w.record_tile.HOVER
    assert w.record_tile.cursor().shape() == Qt.PointingHandCursor
    QTest.mousePress(w.record_b, Qt.LeftButton)
    assert w.record_tile.feedback == w.record_tile.PRESSED
    QTest.mouseRelease(w.record_b, Qt.LeftButton, pos=w.record_b.rect().topLeft() - w.record_b.rect().bottomRight())
    assert w.record_tile.feedback == w.record_tile.HOVER and w.ws.recording.active is None
    hover(w.record_tile, False)
    assert snapshot(w) == before                                         # feedback never moves anything


def test_custom_fields_button_saves_and_reopens(window):
    import json
    from PySide6.QtWidgets import QTabWidget
    from lda.ui.dialogs.metadata_dialog import MetadataDialog

    app, w = window
    w.tabs.setCurrentWidget(w.metadata_tab)
    button = next(b for b in w.metadata_tab.actions.findChildren(QPushButton) if b.text() == "Custom fields…")
    operator = w.metadata_tab.fields["experiment", "operator"]
    QTest.keyClicks(operator, "Test operator")
    visits = []

    def visit():
        dialog = app.activeModalWidget()
        if not isinstance(dialog, MetadataDialog):
            return
        try:
            table = dialog.custom
            page = dialog.findChild(QTabWidget).currentWidget()
            visits.append((page.isAncestorOf(table), [table.item(i, 0).text() for i in range(table.rowCount())]))
            if len(visits) == 1:
                add = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Add field")
                add.click()
                table.item(0, 0).setText("Bath temperature")
                table.item(0, 1).setText("22 C")
                next(b for b in dialog.findChildren(QPushButton) if b.text() == "Save").click()
            else:
                table.item(0, 1).setText("discarded edit")
        finally:
            if dialog.isVisible():
                dialog.reject()

    for _ in range(2):
        QTimer.singleShot(0, visit)
        QTest.mouseClick(button, Qt.LeftButton)
        settle(app)
    assert visits == [(True, []), (True, ["Bath temperature"])]
    md = w.ws.experiment.recording_metadata()
    assert md["custom"] == {"Bath temperature": "22 C"}
    assert md["experiment"]["operator"] == operator.text() == "Test operator"
    assert json.loads(w.settings.value("experiment/state"))["metadata"]["custom"] == md["custom"]


def test_fit_y_refreshes_visible_range_and_resumes_auto(window):
    import numpy as np

    app, w = window
    area = w.plots
    area.hist_b.click()
    plot, _, _, curve = area.curves[0]
    plot.setXRange(1, 3, padding=0)
    settle(app)
    for _, _, _, other in area.curves:
        other.setData([1, 2, 3], [900, 900, 900])
        other.hide()
    curve.show()
    curve.setData(np.arange(5), [999, -2, np.nan, 3, 999])
    area.yscale.setCurrentText("Manual")
    before = plot.viewRange()[0][:]
    area.fit_y_b.click()
    settle(app)
    assert area.yscale.currentText() == "Auto"
    assert plot.viewRange()[0] == before
    low, high = plot.viewRange()[1]
    assert -4 < low <= -2 and 3 <= high < 5
    curve.setData([1, 2, 3], [200, 200, 200])
    settle(app)
    assert plot.viewRange()[1] != [low, high]
    low, high = plot.viewRange()[1]
    assert low < 200 < high


@pytest.mark.parametrize("size", [(1536, 824), (1920, 1040)])
def test_experiment_layout_at_lab_resolution(window, size):
    app, w = window
    w.resize(*size)
    settle(app)
    fields = [w.session.exp, w.session.pip, w.session.trial, w.session.trial_no, w.session.trial_label,
              w.session.file_note]
    assert len({(field.y(), field.height()) for field in fields}) == 1
    assert w.session.file_note.x() > w.session.trial_label.geometry().right()
    assert w.session.file_note.width() >= 135
    assert min(w.session.exp.width(), w.session.trial_label.width()) >= 190
    assert len({(b.y(), b.height()) for b in (w.plots.live_b, w.plots.hist_b, w.psd_full)}) == 1
    for scroll in (w.experiment_scroll, w.control_scroll, w.quick):
        assert scroll.horizontalScrollBar().maximum() == 0
        assert scroll.verticalScrollBar().maximum() == 0
    assert not w.psd_tab.isVisible()
    assert 310 <= w.tabs.height() <= 380
    for panel in (w.quick.by_key["bias"], w.quick.iv, w.quick.step, w.quick.by_key["function"]):
        assert panel.plot.isVisible()
        assert panel.plot.height() >= 56
        assert panel.plot.geometry().top() - panel.grid.geometry().bottom() < 110
    w.psd_b.click()
    settle(app)
    assert w.psd_tab.isVisible() and w.plots.gw.isVisible()
    assert w.tabs.currentWidget() is w.quick
    cycle = w.quick.by_key["cycle"]
    w.quick._toggle(cycle, True)
    settle(app)
    w.quick.jump_buttons["cycle"].click()
    settle(app)
    assert w.quick.jump_buttons["cycle"].isChecked()

    def reorder():
        dialog = app.activeModalWidget()
        items = dialog.findChild(QListWidget)
        items.setCurrentRow(4)
        up = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Move up")
        for _ in range(3):
            up.click()
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()

    QTimer.singleShot(0, reorder)
    menu = w.quick.panels_menu(w)
    next(action for action in menu.actions() if action.text() == "Reorder panels…").trigger()
    settle(app)
    visible = [p for p in w.quick.panels if p.isVisible()]
    assert len({p.y() for p in visible}) == 1
    assert w.quick.panels[1] is cycle
    assert w.settings.value("quick/order").split(",")[1] == "cycle"
    if size[0] == 1536:
        assert w.quick.horizontalScrollBar().maximum() > 0
    w.quick.jump_buttons["function"].click()
    assert w.quick.verticalScrollBar().maximum() == 0
    w.navigate("hw")
    assert w.page_stop.isVisible()
    w.navigate("data")
    assert w.page_stop.isVisible()


def test_strip_padding_uses_the_current_action_once(window):
    from PySide6.QtTest import QSignalSpy
    app, w = window
    w.resize(1536, 824)
    settle(app)

    def click_padding(tile):
        point = QPoint(3, 3)
        assert tile.childAt(point) is None
        QTest.mouseClick(tile, Qt.LeftButton, pos=point)
        w._update_ui()
        settle(app)

    arm = QSignalSpy(w.arm_b.clicked)
    click_padding(w.output_tile)
    assert arm.count() == 0
    click_padding(w.input_tile)
    assert w.ws.monitoring
    click_padding(w.output_tile)
    assert arm.count() == 1 and w.ws.output.armed
    zero = QSignalSpy(w.zero_b.clicked)
    click_padding(w.zero_tile)
    assert zero.count() == 1 and w.ws.output.armed
    record = QSignalSpy(w.record_b.clicked)
    click_padding(w.record_tile)
    assert record.count() == 1 and w.ws.recording.active is not None
    w.builder.protocol.name = "Padding check"        # an unnamed protocol opens the saved list instead
    run = QSignalSpy(w.run_b.clicked)
    stop = QSignalSpy(w.stopp_b.clicked)
    click_padding(w.protocol_tile)
    assert run.count() == 1 and w.ws.protocols.active
    click_padding(w.protocol_tile)
    assert stop.count() == 1 and run.count() == 1
    QTest.mouseClick(w.record_b, Qt.LeftButton)
    assert record.count() == 2
    w.stop_all()


@pytest.mark.parametrize("size", [(1536, 824), (1920, 1040)])
def test_direct_camera_card(window, size):
    app, w = window
    w.resize(*size)
    p = w.microscope
    p._readback(dict(exposure_ms=40, gain=1, auto_available=True))
    settle(app)
    p.snapshot_button.show()
    settle(app)
    for field in (p.snapshot_button, p.live, p.video_button, p.exposure, p.gain, p.auto, p.view, p.note):
        assert field.isVisible()
        assert p.rect().contains(field.rect().translated(field.mapTo(p, QPoint())))
    assert p.width() >= 343 and p.height() >= 198
    assert p.view.height() >= 135
    assert p.photos_button.mapTo(p, p.photos_button.rect().bottomRight()).y() < p.height()
    assert w.experiment_scroll.horizontalScrollBar().maximum() == 0


def test_snapshot_shortcut(window):
    app, w = window
    p = w.microscope
    w.activateWindow()
    settle(app)
    QTest.keyClick(w, Qt.Key_F7)
    assert p.photo_job is None and not p.snapshot_button.isEnabled()
    p.live.click()
    end = time.monotonic() + 15
    while p.full_frame is None:
        QTest.qWait(20)
        assert time.monotonic() < end
    QTest.keyClick(w.session.file_note, Qt.Key_F7)
    while not p.recent_photos.count():
        QTest.qWait(20)
        assert time.monotonic() < end
    assert p.current.is_file()
    p.nis_action.trigger()
    QTest.keyClick(w, Qt.Key_F7)
    assert not p.snapshot_button.isEnabled() and p.photo_job is None
