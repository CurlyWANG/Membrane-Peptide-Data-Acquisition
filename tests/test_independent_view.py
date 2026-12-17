"""Top-level microscope, application shortcuts and shutdown in Simulation."""
import logging
import os
import subprocess
import sys
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import shiboken6
from PySide6.QtCore import QEvent, QSettings, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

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
        main.close()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    main.deleteLater()
    app.sendPostedEvents(main, QEvent.DeferredDelete)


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
    assert not ws.protocols.run.state.active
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
    monkeypatch.setattr(QMessageBox, "critical", lambda parent, title, text: alerts.append(title))
    ws = window.ws
    ws.start_monitoring()
    ws.backend.inject_error()
    wait_for(lambda: alerts and not ws.acquisition.worker_alive)
    assert alerts == ["Hardware error"] and not ws.monitoring and not ws.backend._running
    assert window.close()
    assert_disposed(window, view)


def test_diagnostics_and_screens(window, caplog, monkeypatch):
    def resources():
        return [r.message for phase in ("setup", "call") for r in caplog.get_records(phase)
                if r.message.startswith("Resource usage:")]
    assert window.diagnostic_timer.interval() == 1000 and window.diagnostic_timer.isActive()
    assert len(resources()) == 1 and "table_rows=" in resources()[0]
    start = window.next_resource_log - 600
    with monkeypatch.context() as patch:
        patch.setattr("lda.ui.main_window.time", SimpleNamespace(monotonic=lambda: start + elapsed))
        for elapsed, expected in ((1, 1), (599, 1), (600, 2)):
            window._diagnostics()
            assert len(resources()) == expected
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
