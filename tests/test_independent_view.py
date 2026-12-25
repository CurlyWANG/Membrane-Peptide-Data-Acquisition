"""Top-level microscope, application shortcuts and shutdown in Simulation."""
import gc
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import shiboken6
from PySide6.QtCore import QEvent, QSettings, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox, QWidget

from lda.core.workstation import Workstation
from lda.hardware.config import default_profile
from lda.protocols.models import step_trial
from lda.ui.main_window import MainWindow


@pytest.fixture
def window(tmp_path, caplog, ui_sim_clock):
    caplog.set_level(logging.INFO, logger="lda")
    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    main = MainWindow(ws, QSettings(str(tmp_path / "test.ini"), QSettings.IniFormat))
    main.show()
    main.activateWindow()
    app.processEvents()
    yield main
    if main.isVisible():
        ws.shutdown()
        ws.poll()
        assert main.close()
    main.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    gc.collect()


def wait_for(condition):
    deadline = time.monotonic() + 5
    while not condition():
        QTest.qWait(10)
        assert time.monotonic() < deadline


def open_view(main):
    QTest.keyClick(main, Qt.Key_F8)
    view = main.large_view
    wait_for(view.isActiveWindow)
    return view


def top(view):
    return bool(view.windowHandle().flags() & Qt.WindowStaysOnTopHint)


def test_independent_recall_and_close(window, monkeypatch, caplog):
    v = open_view(window)
    assert v.parent() is None and v.isWindow() and top(v)
    assert v.windowTitle() == "Microscope view – LDA" and not v.testAttribute(Qt.WA_QuitOnClose)
    assert "Microscope view opened geometry=" in caplog.text
    for minimized in (False, True):
        if minimized:
            v.showMinimized()
        window.activateWindow()
        wait_for(window.isActiveWindow)
        with monkeypatch.context() as patch:
            for name in ("raise_", "activateWindow"):
                patch.setattr(v, name, Mock(wraps=getattr(v, name)))
            QTest.keyClick(window, Qt.Key_F8)
            assert v.isVisible() and not v.isMinimized()
            v.raise_.assert_called()
            v.activateWindow.assert_called()
        wait_for(v.isActiveWindow)
    v.pin.click()
    assert "On top requested=False actual=False" in caplog.text
    v.pin.click()
    assert "On top requested=True actual=True" in caplog.text
    for name, close in (("F8", lambda: QTest.keyClick(v, Qt.Key_F8)),
                        ("Esc", lambda: QTest.keyClick(v, Qt.Key_Escape)),
                        ("Close button", v.close_button.click), ("window button", v.close),
                        ("NIS", lambda: window.microscope.select_source(False))):
        caplog.clear()
        window.open_microscope()
        wait_for(v.isActiveWindow)
        close()
        wait_for(window.isActiveWindow)
        assert not v.isVisible()
        assert f"Microscope view closed ({name})" in caplog.messages
        assert "Microscope view hidden by system" not in caplog.messages


def test_plot_menus_destroyed_with_view(window):
    def menus():
        return {id(m): m for m in gc.get_objects()
                if isinstance(m, QMenu) and shiboken6.isValid(m) and m.parent() is None}

    baseline = set(menus())
    view = open_view(window)
    current = menus()
    # Even retained wrappers must not keep native widgets alive past teardown.
    added = [current[key] for key in current.keys() - baseline]
    assert view.plot_widget.getViewBox().menu in added
    assert view.plot_widget.getPlotItem().ctrlMenu in added
    window.dispose_microscope()
    assert_disposed(window, view)
    assert all(not shiboken6.isValid(menu) for menu in added)
    assert set(menus()) <= baseline


def test_monitoring_rebuild_releases_menus_on_gui_thread(window, monkeypatch):
    ws, area = window.ws, window.plots
    gui = threading.get_ident()
    destroyed = []

    def observe():
        destroyed.append(threading.get_ident())

    def monitor_old_widgets():
        menus = []
        for index, item in enumerate(area.plots):
            pair = item.getViewBox().menu, item.ctrlMenu
            menus.extend(pair)
            for root in (area.gw.widget(index), *pair):
                for widget in (root, *root.findChildren(QWidget)):
                    widget.destroyed.connect(observe, Qt.DirectConnection)
        return menus

    gc.collect()
    old_items = list(area.plots)
    menus = monitor_old_widgets()
    assert menus and all(shiboken6.isValid(m) and m.parent() is None for m in menus)
    ws.start_monitoring()
    with monkeypatch.context() as patch:
        collect = Mock(wraps=gc.collect)
        patch.setattr(gc, "collect", collect)
        area.rebuild(ws.profile)
        collect.assert_not_called()
    assert ws.monitoring and ws.acquisition.worker_alive
    assert all(not shiboken6.isValid(m) for m in menus)
    for item in old_items:
        assert not item.menuEnabled() and item.getMenu() is None
        assert not item.getViewBox().menuEnabled() and item.getViewBox().menu is None
    assert all(item.menuEnabled() and item.getViewBox().menuEnabled() for item in area.plots)
    del old_items, item, menus
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert destroyed and set(destroyed) == {gui}
    destroyed.clear()
    worker = threading.Thread(target=gc.collect)
    worker.start()
    worker.join(5)
    assert not worker.is_alive() and not destroyed


def test_close_leaves_main_minimized(window):
    view = open_view(window)
    window.showMinimized()
    view.close_button.click()
    QApplication.processEvents()
    assert not view.isVisible() and window.isMinimized()


def test_live_owner_shutdown(window, monkeypatch):
    exceptions = []
    monkeypatch.setattr(sys, "excepthook", lambda *args: exceptions.append(args))
    confirm = Mock(return_value=QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "question", confirm)
    view = open_view(window)
    view.live.click()
    panel = window.microscope
    wait_for(lambda: panel.full_frame is not None)
    assert panel.connection_owner is view
    ws = window.ws
    ws.start_monitoring()
    ws.start_recording()
    assert window.close()
    QApplication.processEvents()
    confirm.assert_called_once()
    assert confirm.call_args.args[1] == "Quit"
    assert not exceptions
    assert panel.feed.state == "idle" and not panel.releasing
    assert not ws.acquisition.worker_alive and not ws.backend._running
    assert_disposed(window, view)


def test_view_hidden_while_camera_shuts_down(window, monkeypatch):
    view = open_view(window)
    view.live.click()
    panel = window.microscope
    wait_for(lambda: panel.full_frame is not None)
    feed = panel.feed
    camera_thread = feed.thread
    shutdown = feed.shutdown
    observed = []
    enabled = []
    start = Mock(return_value=False)
    monkeypatch.setattr(feed, "start", start)

    def check_shutdown(timeout):
        result = shutdown(timeout)
        enabled.append(panel.live.isEnabled())
        panel.live.clicked[bool].emit(True)
        panel._connect_camera()  # late reply from the DsU2 confirmation dialog

        # Record inside the Qt callback, assert outside so pytest sees failures.
        observed.append((shiboken6.isValid(view), view.isVisible()))
        window.toggle_microscope()  # F8 during the nested event processing
        observed.append((shiboken6.isValid(view), view.isVisible()))
        return result

    monkeypatch.setattr(feed, "shutdown", check_shutdown)
    confirm = Mock(return_value=QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "question", confirm)
    window.ws.start_monitoring()
    window.ws.start_recording()
    assert window.close()
    confirm.assert_called_once()
    assert confirm.call_args.args[1] == "Quit"
    assert observed == [(True, False), (True, False)]
    assert enabled == [False] and not panel.live.isEnabled()
    start.assert_not_called()
    assert feed.state == "idle" and not camera_thread.is_alive()
    assert_disposed(window, view)


def test_cancel_quit_allows_camera_start(window, monkeypatch):
    window.ws.start_monitoring()
    window.ws.start_recording()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.No)
    assert not window.close()
    panel = window.microscope
    assert panel.live.isEnabled()
    panel.live.click()
    wait_for(lambda: panel.full_frame is not None)
    assert panel.feed.state == "live"


def test_daq_still_stopping_restores_camera_controls(window, monkeypatch):
    ws, panel = window.ws, window.microscope
    ws.start_monitoring()
    ws.start_recording()
    finish = threading.Event()
    stop_backend, stop_acquisition = ws.backend.stop, ws.acquisition.stop
    during_stop = []

    def delayed_release():
        finish.wait(10)
        stop_backend()

    def short_wait():
        # Observe both entry points after Yes, before shutdown returns.
        window.open_microscope()
        during_stop.append((panel.live.isEnabled(), window.large_view is None))
        return stop_acquisition(timeout=.1)

    monkeypatch.setattr(ws.backend, "stop", delayed_release)
    monkeypatch.setattr(ws.acquisition, "stop", short_wait)
    confirm = Mock(return_value=QMessageBox.Yes)
    warning, safety = Mock(), Mock()
    monkeypatch.setattr(QMessageBox, "question", confirm)
    monkeypatch.setattr(QMessageBox, "warning", warning)
    monkeypatch.setattr(QMessageBox, "critical", safety)
    try:
        assert not window.close()
        assert confirm.call_args.args[1] == "Quit"
        assert ws.acquisition.worker_alive
        assert warning.call_args.args[1] == "DAQ still stopping"
        assert during_stop == [(False, True)]
        assert window.isVisible() and panel.live.isEnabled()
        window.open_microscope()
        assert window.large_view.isVisible()
    finally:
        finish.set()
        assert stop_acquisition()
    panel.live.click()
    wait_for(lambda: panel.full_frame is not None)
    assert panel.feed.state == "live" and window.large_view.live.isChecked()
    safety.assert_called_once()
    assert safety.call_args.args[1] == "Safe output not confirmed"


def test_late_camera_release_after_view_deletion(window):
    view = open_view(window)
    panel = window.microscope
    panel.connection_owner = view
    window.dispose_microscope()
    assert_disposed(window, view)
    panel.releasing = True
    panel._feed_changed("released", None)
    assert panel.connection_owner is window and not panel.releasing


def test_missing_screen_or_handle(window, caplog, monkeypatch):
    view = open_view(window)
    with monkeypatch.context() as patch:
        patch.setattr(view, "windowHandle", lambda: None)
        view.pin.click()
        assert view.pin.isChecked()
        assert "On top requested=False actual=n/a" in caplog.text
    view.close()
    with monkeypatch.context() as patch:
        patch.setattr(window, "screen", lambda: None)
        patch.setattr(view, "screen", lambda: None)
        view.open_view()
        assert not view.isVisible()


def test_shortcuts_stop_all(window, monkeypatch):
    actions = {a.shortcut().toString(): a for a in window.actions() if isinstance(a, QAction)}
    for key in ("F5", "F7", "F8", "F9", "F12"):
        assert actions[key].shortcutContext() == Qt.ApplicationShortcut
    ws = window.ws
    v = open_view(window)
    snapshots = []
    window.snapshot_action.setEnabled(True)
    window.snapshot_action.triggered.connect(lambda: snapshots.append(True))
    QTest.keyClick(v, Qt.Key_F7)
    assert snapshots
    QTest.keyClick(v, Qt.Key_F5)
    assert ws.monitoring
    ws.arm_output(True)
    channel = ws.output.outputs[0]
    ws.set_output(channel.id, 10.)
    wait_for(lambda: ws.output.value_at(channel.id, ws.sample_index) == 10.)
    QTest.keyClick(v, Qt.Key_F9)
    assert ws.recording.active
    ws.run_protocol(step_trial(channel.id, 20, 8, 0, record=False))
    wait_for(lambda: ws.output.value_at(channel.id, ws.sample_index) == 20.)
    monkeypatch.setattr(ws, "stop_all", Mock(wraps=ws.stop_all))
    assert v.isActiveWindow()
    QTest.keyClick(v, Qt.Key_F12)
    ws.stop_all.assert_called_once()
    wait_for(lambda: ws.recording.idle and not ws.output.safety_pending)
    assert not ws.output.armed and ws.monitoring
    wait_for(lambda: ws.output.value_at(channel.id, ws.sample_index) == channel.safe_value)
    wait_for(lambda: not ws.protocols.run.state.active)
    QTest.keyClick(v, Qt.Key_F8)
    assert not v.isVisible()


@pytest.mark.real_message_prompts
def test_confirm_cancel_and_exit(window, caplog):
    view = open_view(window)
    ws = window.ws
    ws.start_monitoring()
    ws.arm_output(True)
    ws.start_recording()
    seen = []

    def respond():
        box = QApplication.activeModalWidget()
        try:
            seen.append((box.parentWidget(), box.windowModality(), top(view), view.pin.isChecked()))
            for key in (Qt.Key_F5, Qt.Key_F9, Qt.Key_F12, Qt.Key_F8):
                QTest.keyClick(view.windowHandle(), key)
            for button in (view.stop, view.live, view.record):
                point = button.mapTo(view, button.rect().center())
                QTest.mouseClick(view.windowHandle(), Qt.LeftButton, Qt.NoModifier, point)
        finally:
            box.button(answer).click()

    for answer in (QMessageBox.No, QMessageBox.Yes):
        QTimer.singleShot(0, respond)
        closed = window.close()
        assert seen.pop() == (window, Qt.ApplicationModal, False, True)
        if answer == QMessageBox.No:
            assert not closed and view.isVisible() and top(view) and view.pin.isChecked()
            assert ws.monitoring and ws.output.armed and ws.recording.active
            assert not view.live.isChecked() and window.microscope.movie is None
    assert closed and not ws.acquisition.worker_alive and not ws.backend._running
    assert "Microscope view closed (main window closing)" in caplog.messages
    assert_disposed(window, view)


def assert_disposed(main, view):
    assert main.large_view is None
    assert not shiboken6.isValid(view)


@pytest.mark.parametrize("pinned", [False, True])
def test_nested_dialogs(window, pinned):
    view = open_view(window)
    if not pinned:
        view.pin.click()
    first = QMessageBox(window)
    second = QDialog(first)
    for dialog in (first, second):
        dialog.setWindowModality(Qt.ApplicationModal)
        dialog.show()
        QApplication.processEvents()
        assert not top(view) and view.pin.isChecked() == pinned
    second.reject()
    assert not top(view)
    first.reject()
    assert top(view) == view.pin.isChecked() == pinned


def test_fault_exit(window, monkeypatch):
    view = open_view(window)
    alerts = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: alerts.append(box.text().splitlines()[0]))
    ws = window.ws
    ws.start_monitoring()
    ws.backend.inject_error()
    wait_for(lambda: alerts and not ws.acquisition.worker_alive)
    assert alerts == ["Acquisition stopped: Simulated DAQ error: device not responding"]
    assert not ws.monitoring and not ws.backend._running
    assert window.close()
    assert_disposed(window, view)


def test_diagnostics_and_screens(window, caplog, monkeypatch):
    def resources():
        return [r.message for phase in ("setup", "call") for r in caplog.get_records(phase)
                if r.message.startswith("Resource usage:")]
    assert window.diagnostic_timer.interval() == 1000 and window.diagnostic_timer.isActive()
    assert len(resources()) == 1 and "table_rows=" in resources()[0]
    assert "allocated_blocks=" in resources()[0]
    start = window.next_resource_log - 600
    window.ws.start_monitoring()
    with monkeypatch.context() as patch:
        scan = Mock(return_value=[])
        patch.setattr(gc, "get_objects", scan)
        patch.setattr("lda.ui.main_window.time", SimpleNamespace(monotonic=lambda: start + elapsed))
        for elapsed, expected in ((1, 1), (599, 1), (600, 2)):
            window._diagnostics()
            assert len(resources()) == expected
        scan.assert_not_called()
    window.ws.stop_monitoring()
    screen = window.screen()
    screen.geometryChanged.emit(screen.geometry())
    screen.logicalDotsPerInchChanged.emit(screen.logicalDotsPerInch())
    window._primary_changed(screen)
    window._screen_removed(screen)
    window._screen_added(screen)
    for reason in ("added", "removed", "primary changed", "geometry changed", "DPI changed"):
        assert f"Screen {reason}: name={screen.name()} geometry={screen.geometry().getRect()} dpi=" in caplog.text
    view = open_view(window)
    window.showMinimized()
    assert view.isVisible() and not view.isMinimized()
    window.showNormal()
    assert caplog.messages.count("Main window minimized") == caplog.messages.count("Main window restored") == 1
    view.hide()
    assert "Microscope view hidden by system" in caplog.messages


@pytest.mark.parametrize("mode", ["close", "exit", "exception"])
def test_event_loop_shutdown(mode, tmp_path):
    # A private QApplication lets us really return from exec without
    # shutting down the pytest process's shared application.
    code = """
import gc
import sys
from pathlib import Path
import shiboken6
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
import main
from lda import paths, diagnostics
from lda.ui.main_window import MainWindow

paths.default_data_root = lambda simulated: paths.config_dir() / "data"
mode = sys.argv[1]
original = QApplication.exec
seen = []
def execute():
    win = next(w for w in QApplication.topLevelWidgets() if isinstance(w, MainWindow))
    win.open_microscope()
    seen.append((win, win.large_view))
    assert diagnostics.gc_monitor.callback in gc.callbacks
    if mode == "exception":
        raise RuntimeError("test exec failure")
    if mode == "close":
        QTimer.singleShot(0, win.close)
    else:
        QTimer.singleShot(0, lambda: QApplication.exit(7))
    QTimer.singleShot(5000, lambda: QApplication.exit(99))
    return original()

QApplication.exec = staticmethod(execute)
try:
    result = main.main(["--simulation"])
except RuntimeError as exc:
    assert mode == "exception" and str(exc) == "test exec failure"
else:
    assert result == {"close": 0, "exit": 7}[mode]
win, view = seen.pop()
assert win.large_view is None and not shiboken6.isValid(view)
assert diagnostics.gc_monitor.callback not in gc.callbacks
"""
    subprocess.run([sys.executable, "-c", code, mode], cwd=Path(__file__).resolve().parents[1],
                   env=dict(os.environ, LDA_HOME=str(tmp_path)), check=True, timeout=40)


def test_viewer_rebuild_releases_menus_on_gui_thread(window, tmp_path, monkeypatch):
    import numpy as np
    from PySide6.QtTest import QTest
    from tools.dev.data_page_samples import write_recording

    viewer = window.viewer
    files = [tmp_path / f"test{i}.tdms" for i in range(2)]
    for path in files:
        write_recording(path, np.zeros(50), np.arange(50.), rate=1000, stage=([0., .01], [2., 3.]))

    def until_read():
        for _ in range(500):
            if not viewer.busy:
                return
            QTest.qWait(10)
        raise AssertionError("the viewer is still reading")

    def reopen():
        viewer.open(files[1])
        until_read()

    viewer.open(files[0])
    until_read()
    stage = next(viewer.channels.item(i) for i in range(viewer.channels.count())
                 if viewer.channels.item(i).text().startswith("Motor Z"))
    stage.setCheckState(Qt.Checked)
    # Current, command and the stage position, which is not in viewer.plots (only sampled channels are).
    assert len(viewer.gw.ci.items) == 3 and len(viewer.plots) == 2
    destroyed = []

    def observe():
        destroyed.append(threading.get_ident())

    def watch():
        # Current and command keep their plots for every file; the extra plots are rebuilt.
        menus = []
        for plot in viewer.charts.extras:
            menus.extend((plot.getViewBox().menu, plot.ctrlMenu))
        for menu in menus:
            assert menu.parent() is None and shiboken6.isValid(menu)
            for widget in (menu, *menu.findChildren(QWidget)):
                widget.destroyed.connect(observe, Qt.DirectConnection)
        return menus

    gc.collect()
    for rebuild in (reopen, lambda: next(
            viewer.channels.item(i) for i in range(viewer.channels.count())
            if viewer.channels.item(i).text().startswith("Motor Z")).setCheckState(Qt.Unchecked)):
        menus = watch()
        with monkeypatch.context() as patch:
            collect = Mock(wraps=gc.collect)
            patch.setattr(gc, "collect", collect)
            rebuild()
            collect.assert_not_called()
        assert menus and all(not shiboken6.isValid(menu) for menu in menus)
        assert destroyed and set(destroyed) == {threading.get_ident()}
        destroyed.clear()
        del menus
        # Also catch destruction outside the menu trees during worker GC.
        for widget in QApplication.allWidgets():
            widget.destroyed.connect(observe, Qt.DirectConnection)
        del widget
        worker = threading.Thread(target=gc.collect)
        worker.start()
        worker.join(5)
        assert not worker.is_alive() and not destroyed


def test_recording_file_refresh_only_touches_changed_rows(window, monkeypatch):
    from dataclasses import replace
    from PySide6.QtWidgets import QPushButton
    from lda.ui.panels.recording_files import FileSummary

    tab = window.recording_tab
    folder = window.ws.experiment.folder()
    a, b, c = [FileSummary(folder / name, "IV", "", 1., 100, 1234.) for name in ("a", "b", "c")]
    tab.display_files([a, b])
    table = tab.files
    table.selectRow(1)
    selected = table.item(1, 0)
    note = table.item(1, tab.NOTE_COLUMN)
    spy = Mock(wraps=table.setItem)
    monkeypatch.setattr(table, "setItem", spy)
    tab.display_files([replace(a), replace(b)])
    spy.assert_not_called()
    with monkeypatch.context() as patch:
        patch.setattr(window.ws.recording, "_active", SimpleNamespace(active=True, path=b.path))
        tab.display_files([a, b])
        assert table.item(1, 3).text() == "Recording…"
        spy.assert_not_called()
    tab.display_files([c, a, b])
    assert table.item(2, 3).text() == "00:01.0"
    assert spy.call_count == table.columnCount()
    assert table.currentRow() == 2 and table.item(2, 0) is selected
    spy.reset_mock()
    monkeypatch.setattr(window.ws.experiment, "file_note", lambda target: target.path.name)
    tab.display_files([a, replace(b, size=5_000_000)])
    assert table.currentRow() == 1 and table.item(1, 0) is selected
    assert table.item(1, 4).text() == "5.0 MB"
    assert note.text() == note.toolTip() == "b" and note.data(Qt.UserRole).path == b.path
    spy.assert_not_called()
    tab.display_files([b, a])
    assert table.item(table.currentRow(), 0).data(Qt.UserRole) == str(b.path)
    assert tab.edit_note.isEnabled()
    tab.display_files([a, b, c])
    assert table.currentRow() == 1
    tab.display_files([a, c])
    assert not table.selectedItems() and not tab.edit_note.isEnabled()
    assert table.currentRow() == -1
    button = next(b for b in tab.findChildren(QPushButton) if b.text() == "Open in Data")
    open_row = Mock()
    monkeypatch.setattr(tab, "_open_row", open_row)
    button.click()
    table.selectRow(0)
    table.clearSelection()  # Qt retains a current row without a selection.
    assert table.currentRow() == 0
    button.click()
    open_row.assert_not_called()
    table.selectRow(1)
    button.click()
    open_row.assert_called_once_with(1)


def test_recording_file_refresh_recovers_from_partial_update(window, monkeypatch):
    from lda.ui.panels.recording_files import FileSummary

    tab = window.recording_tab
    folder = window.ws.experiment.folder()
    a, b, c = [FileSummary(folder / name, "IV", "", 1., 100, 1234.) for name in ("a", "b", "c")]
    tab.display_files([a, b])
    tab.files.selectRow(1)
    with monkeypatch.context() as patch:
        patch.setattr(tab.files, "insertRow", Mock(side_effect=RuntimeError("insert failed")))
        with pytest.raises(RuntimeError, match="insert failed"):
            tab.display_files([a, c])
    assert not tab._file_rows and tab.files.rowCount() == 0
    tab.display_files([a, c])
    for i, row in enumerate((a, c)):
        assert tab.files.item(i, 0).data(Qt.UserRole) == str(row.path)
        assert tab.files.item(i, tab.NOTE_COLUMN).data(Qt.UserRole).path == row.path


def test_monitoring_start_error_logged_with_driver_traceback(window, monkeypatch, caplog):
    from lda.hardware.base import HardwareError
    from lda.hardware.simulated_daq import SimulatedDAQ

    def fail_start(self, initial_ao):
        raise HardwareError("test driver startup failure")

    monkeypatch.setattr(SimulatedDAQ, "start", fail_start)
    popup = Mock()
    monkeypatch.setattr(window, "_error", popup)
    window.toggle_monitoring(True)
    popup.assert_called_once_with("Monitoring", "test driver startup failure")
    assert not window.ws.monitoring
    assert any(record.exc_info and "test driver startup failure" in record.getMessage()
               for record in caplog.records)
    assert "in fail_start" in caplog.text
