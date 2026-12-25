"""The Event Log stays quick with a long history and still shows every entry in full."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

LONG_KIND = "Unusually long event type written by hand"
LONG_TEXT = "pipette resealed after a slow pull, " * 12


def event(k, kind="Note", description="short", source="system"):
    return {"type": kind, "source": source, "sample_index": k * 1000, "wall_time": "12:00:00",
            "description": description}


@pytest.fixture
def window(tmp_path):
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    w = MainWindow(ws, QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    w.events.append(event(1, "Added before the window was shown"))
    w.show()
    w.ui_timer.stop()
    w.resize(1536, 824)
    app.processEvents()
    yield w
    ws.shutdown()
    ws.poll()
    w.close()
    w.deleteLater()
    app.processEvents()


def needed(table, column):
    """Width Qt itself gives the column when it measures every row."""
    header, width = table.horizontalHeader(), table.columnWidth(column)
    precision = header.resizeContentsPrecision()
    header.setResizeContentsPrecision(-1)
    table.resizeColumnToContents(column)
    result = table.columnWidth(column)
    header.setResizeContentsPrecision(precision)
    table.setColumnWidth(column, width)
    return result


def assert_nothing_is_cut(table):
    QApplication.processEvents()
    for column in (0, 1):
        assert table.columnWidth(column) == needed(table, column)


def test_columns_fit_every_entry_including_old_long_ones(window):
    table = window.events.table
    assert_nothing_is_cut(table)
    window.events.append(event(2, LONG_KIND))
    for k in range(3, 1300):
        window.events.append(event(k))
    assert_nothing_is_cut(table)
    window.events.append(event(10 ** 8))                    # a wider time
    assert_nothing_is_cut(table)


def test_long_description_is_complete_in_the_tooltip(window):
    window.events.append(event(1, description=LONG_TEXT))
    for k in range(50):
        window.events.append(event(k))
    item = window.events.table.item(1, 2)
    assert item.text() == item.toolTip() == LONG_TEXT


def test_columns_follow_the_filter_and_the_theme(window):
    window.ws.add_event("User note", "kept")
    window.ws.add_event(LONG_KIND, "system entry", internal=True)
    window.ws.poll()
    table = window.events.table
    window.events._toggle_system(False)
    assert LONG_KIND not in [table.item(r, 1).text() for r in range(table.rowCount())]
    assert_nothing_is_cut(table)
    window.events._toggle_system(True)
    assert_nothing_is_cut(table)
    font = table.font()
    font.setPointSizeF(font.pointSizeF() * 1.6)
    table.setStyleSheet(f"font-size: {round(font.pointSizeF())}pt")
    assert_nothing_is_cut(table)


def test_adding_an_entry_does_not_measure_the_whole_history(window):
    """Count the cells Qt asks about; a time limit would depend on the machine."""
    table = window.events.table
    for k in range(1200):
        window.events.append(event(k))
    QApplication.processEvents()
    asked = []
    plain = table.itemDelegate()

    class Counting(type(plain)):
        def sizeHint(self, option, index):
            asked.append(index.row())
            return super().sizeHint(option, index)

    counting = Counting(table)
    table.setItemDelegate(counting)
    QApplication.processEvents()
    asked.clear()
    window.events.append(event(1201))
    QApplication.processEvents()
    assert len(asked) < 100
