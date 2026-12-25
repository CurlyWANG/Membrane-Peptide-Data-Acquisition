"""Scrolling past a field must not change it. """
import re
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox, QDialog, QLineEdit, QScrollArea, QVBoxLayout,
                               QWidget)

from lda.ui.camera_controls import Selector
from lda.ui.widgets.common import ComboBox, ispin, spin

UI = Path(__file__).resolve().parents[1] / "lda" / "ui"


def wheel(widget, delta=-120):
    """One wheel notch with the pointer over the widget; return False if something covers it.

    QTest enters through the window, so Qt picks the target, may move the focus and hands an
    ignored event to the parents, exactly as with a real wheel. QApplication.sendEvent does not.
    """
    window = widget.window()
    pos = widget.mapTo(window, widget.rect().center())
    hit = window.childAt(pos)
    if widget is not window and (hit is None or not (hit is widget or widget.isAncestorOf(hit))):
        return False
    QTest.wheelEvent(window.windowHandle(), QPointF(pos), QPoint(0, delta))
    QApplication.processEvents()
    return True


def value(field):
    return field.currentIndex() if isinstance(field, QComboBox) else field.value()


def fields(root):
    return [f for kind in (QComboBox, QAbstractSpinBox) for f in root.findChildren(kind)
            if not isinstance(f, Selector)]


def focus(widget):
    """Give the widget the real keyboard focus, or fail: the checks after it must not be skipped."""
    window = widget.window()
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window, 5000)
    widget.setFocus(Qt.OtherFocusReason)
    QApplication.processEvents()
    assert widget.hasFocus()


def assert_wheel_changes_nothing(root):
    """Try every field that can be reached with the pointer; return those."""
    checked, focused = [], QApplication.focusWidget()
    for field in fields(root):
        before = value(field)
        for delta in (120, -120):
            if field.isVisible() and wheel(field, delta):
                checked.append(field)
                assert value(field) == before, field.accessibleName() or field.objectName() or field
                assert QApplication.focusWidget() is focused, "the wheel must not move the focus"
    return checked


@pytest.fixture
def window(tmp_path, ui_sim_clock):
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    w = MainWindow(ws, QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    w.show()
    w.ui_timer.stop()
    app.processEvents()
    w.resize(1536, 824)     # showing fits the window to the small offscreen screen
    app.processEvents()
    yield w
    ws.shutdown()
    ws.poll()
    w.close()
    app.processEvents()


@pytest.fixture
def form():
    """A scrolling form with one field of each kind near the top."""
    QApplication.instance() or QApplication([])
    area = QScrollArea()
    body = QWidget()
    lay = QVBoxLayout(body)
    plain, editable = ComboBox(), ComboBox()
    editable.setEditable(True)
    for combo in (plain, editable):
        combo.addItems(["a", "b", "c"])
        combo.setCurrentIndex(1)
    body.fields = [plain, editable, spin(5.0), ispin(5)]
    for field in body.fields:
        lay.addWidget(field)
    body.setMinimumHeight(3000)
    lay.addStretch(1)
    area.setWidget(body)
    area.setWidgetResizable(True)
    area.resize(300, 300)
    area.show()
    yield area, body.fields
    area.close()


def test_main_window_fields_ignore_the_wheel(window):
    window.setFocus()
    checked = assert_wheel_changes_nothing(window)
    for field in (window.quick_amp["alpha"], window.quick.by_key["bias"].target, window.quick.by_key["bias"].channel, window.session.pip,
                  window.session.exp):
        assert field in checked
    window.tabs.setCurrentWidget(window.protocol_page)
    QApplication.processEvents()
    assert window.builder.channel in assert_wheel_changes_nothing(window)


@pytest.mark.parametrize("index", range(4), ids=["combo", "editable combo", "decimal", "integer"])
def test_wheel_over_an_unfocused_field_scrolls_the_page(form, index):
    area, fields_ = form
    field, before = fields_[index], value(fields_[index])
    area.setFocus()
    assert wheel(field)
    assert area.verticalScrollBar().value() > 0
    assert value(field) == before and not field.hasFocus()


@pytest.mark.parametrize("index", [0, 1], ids=["combo", "editable combo"])
def test_focused_combo_ignores_the_wheel_but_not_the_keyboard(form, index):
    area, fields_ = form
    combo = fields_[index]
    focus(combo)
    assert wheel(combo)
    assert combo.currentIndex() == 1 and area.verticalScrollBar().value() > 0
    QTest.keyClick(combo, Qt.Key_Down)
    assert combo.currentIndex() == 2


@pytest.mark.parametrize("index", [2, 3], ids=["decimal", "integer"])
def test_focused_number_field_follows_the_wheel(form, index):
    area, fields_ = form
    field = fields_[index]
    focus(field)
    assert wheel(field)
    assert field.value() == 4 and area.verticalScrollBar().value() == 0


def test_focused_session_number_follows_the_wheel(window):
    pip = window.session.pip
    before = pip.value()
    focus(pip)
    assert wheel(pip, 120)
    assert pip.value() == before + 1


def test_open_list_still_scrolls(form):
    combo = form[1][0]
    combo.addItems([f"item {i}" for i in range(80)])
    combo.setMaxVisibleItems(5)
    combo.setStyleSheet("combobox-popup: 0;")
    combo.showPopup()
    QApplication.processEvents()
    try:
        bar = combo.view().verticalScrollBar()
        assert bar.maximum() > 0
        start = bar.value()
        assert wheel(combo.view().viewport())
        assert bar.value() > start and combo.currentIndex() == 1
    finally:
        combo.hidePopup()


def test_camera_selector_keeps_its_own_wheel(form):
    calls = []

    class Panel:
        def _configure(self, method, chosen):
            calls.append((method, chosen))

    selector = Selector(Panel(), "set_gain")
    selector.populate([("1×", 1), ("2×", 2), ("4×", 4)], 1)
    selector.show()
    QApplication.processEvents()
    assert wheel(selector)
    assert selector.currentData() == 2 and calls == [("set_gain", 2)]
    selector.close()


def test_large_camera_window_uses_the_camera_selector(window):
    assert type(window.microscope.gain) is Selector and type(window.microscope.exposure) is Selector


def open_dialog(name, window, monkeypatch):
    if name == "hardware":
        from lda.ui.dialogs.hardware_dialog import HardwareDialog
        return HardwareDialog(window.ws, window)
    if name == "settings":
        from lda.ui.dialogs.settings_dialog import SettingsDialog
        return SettingsDialog(window.ws, "light", window)
    opened = []
    monkeypatch.setattr(QDialog, "exec", lambda dialog: opened.append(dialog) or QDialog.Rejected)
    window.quick.by_key["step"].options()
    return opened[0]


@pytest.mark.parametrize("name", ["hardware", "settings", "panel options"])
def test_dialog_fields_ignore_the_wheel(window, monkeypatch, name):
    dialog = open_dialog(name, window, monkeypatch)
    dialog.show()
    # Keep the focus on a widget that is not a number field, or that field would rightly follow.
    holder = QLineEdit(dialog)
    holder.show()
    focus(holder)
    # Each page of a tabbed dialog must be visible to receive the wheel.
    from PySide6.QtWidgets import QStackedWidget, QTabWidget
    pages = [(s, i) for kind in (QTabWidget, QStackedWidget) for s in dialog.findChildren(kind)
             if not isinstance(s.parent(), QTabWidget) for i in range(s.count())] or [(None, 0)]
    checked = []
    for stack, i in pages:
        if stack is not None:
            stack.setCurrentIndex(i)
            QApplication.processEvents()
            focus(holder)
        checked += assert_wheel_changes_nothing(dialog)
    assert any(isinstance(f, QComboBox) for f in checked)
    if name != "settings":      # it has no number field
        assert any(isinstance(f, QAbstractSpinBox) for f in checked)
    dialog.close()


def test_fields_are_created_through_the_guarded_classes():
    """A plain Qt field would follow the wheel again, so new code must use the shared ones."""
    plain = re.compile(r"(?<![\w.])Q(?:ComboBox|SpinBox|DoubleSpinBox)\(\)|class \w+\([^)]*Q(?:ComboBox|SpinBox|DoubleSpinBox)\)")
    found = [f"{path.relative_to(UI)}: {match}" for path in UI.rglob("*.py")
             for match in plain.findall(path.read_text(encoding="utf-8"))]
    assert sorted(found) == ["camera_controls.py: class Selector(QComboBox)", "widgets/common.py: class ComboBox(QComboBox)",
                             "widgets/common.py: class DoubleSpinBox(_FocusedWheel, QDoubleSpinBox)", "widgets/common.py: class SpinBox(_FocusedWheel, QSpinBox)"]
