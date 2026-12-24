"""Voltage Cycling options window: level reordering, saved-protocol management and the
cycle-order.txt file (4.2.0-alpha.20). Simulation and temporary folders only."""
import json
import time
from types import SimpleNamespace

import pytest

from lda.protocols.library import CYCLE_ORDER_FILE, ProtocolLibrary
from lda.protocols.models import Protocol, Segment, cycle_sequence, cycling


def cycle(name, levels, cycles=1):
    protocol = cycling("ao_cmd", list(levels), cycles)
    protocol.name = name
    return protocol


@pytest.fixture
def library(tmp_path):
    lib = ProtocolLibrary(tmp_path / "lib")
    for name in ("Charlie", "alpha", "Bravo"):
        lib.save(cycle(name, [(10, 1), (20, 1)]))
    lib.save(Protocol(name="An IV", kind="iv", segments=[Segment("hold", {"level": 0, "duration": 1})]))
    return lib


def names(lib):
    return [n for n, _data in lib.cycle_order()]


# ---- cycle-order.txt ---------------------------------------------------------
def test_order_without_file_matches_names(library):
    assert not (library.folder / CYCLE_ORDER_FILE).exists()
    assert names(library) == library.names(kind="cycle") == ["alpha", "Bravo", "Charlie"]


def test_order_survives_restart_and_ignores_unknown_ids(library):
    library.save_cycle_order(["Charlie", "alpha", "Bravo"])
    path = library.folder / CYCLE_ORDER_FILE
    assert path.read_text(encoding="utf-8").splitlines() == [
        library.load(n).id for n in ("Charlie", "alpha", "Bravo")]
    assert not list(library.folder.glob("*.tmp"))
    path.write_text("gone-id\n" + path.read_text(encoding="utf-8") + "\n  \n", encoding="utf-8")
    library.delete("alpha")
    library.save(cycle("Delta", [(1, 1)]))
    library.save(cycle("Able", [(1, 1)]))
    reopened = ProtocolLibrary(library.folder)
    # Listed ids first, in file order; the rest in names() order; unknown ids ignored.
    assert names(reopened) == ["Charlie", "Bravo", "Able", "Delta"]
    reopened.rename("Charlie", "Zulu")  # the id stays, so the position stays
    assert names(ProtocolLibrary(library.folder)) == ["Zulu", "Bravo", "Able", "Delta"]


@pytest.mark.parametrize("content", [b"\xff\xfe\x00broken", b"", b"not-an-id\n\n"])
def test_unreadable_order_file_falls_back(library, content):
    (library.folder / CYCLE_ORDER_FILE).write_bytes(content)
    assert names(library) == ["alpha", "Bravo", "Charlie"]


def test_order_path_that_is_a_folder_falls_back(library):
    (library.folder / CYCLE_ORDER_FILE).mkdir()
    assert names(library) == ["alpha", "Bravo", "Charlie"]


def test_duplicate_ids_are_placed_in_names_order(library, tmp_path):
    exported = tmp_path / "bravo.json"
    library.export_file("Bravo", exported)
    copy = library.import_file(exported)  # an imported copy keeps the same id
    assert copy == "Bravo (2)" and library.load(copy).id == library.load("Bravo").id
    shared = library.load("Bravo").id
    # Only one line with the shared id: it places the first of the two in names() order.
    (library.folder / CYCLE_ORDER_FILE).write_text(f"{library.load('Charlie').id}\n{shared}\n", encoding="utf-8")
    assert names(library) == ["Charlie", "Bravo", "alpha", "Bravo (2)"]
    # Saving any order writes the id once per protocol; the k-th line places the k-th protocol.
    library.save_cycle_order(["Bravo (2)", "Charlie", "Bravo", "alpha"])
    lines = (library.folder / CYCLE_ORDER_FILE).read_text(encoding="utf-8").splitlines()
    assert lines.count(shared) == 2
    assert names(ProtocolLibrary(library.folder)) == ["Bravo", "Charlie", "Bravo (2)", "alpha"]


def test_order_file_is_invisible_to_existing_library_api(tmp_path):
    lib = ProtocolLibrary(tmp_path / "lib")
    (lib.folder / CYCLE_ORDER_FILE).write_text("some-id\n", encoding="utf-8")
    examples = tmp_path / "examples"
    examples.mkdir()
    (examples / "ex.json").write_text(json.dumps(cycle("Example", [(1, 1)]).to_dict()), encoding="utf-8")
    assert lib.names() == [] and lib.list() == []
    assert lib.install_examples(examples) == 1  # the order file does not make the library "not empty"
    lib.save(cycle("Mine", [(2, 1)]))
    lib.save_cycle_order(["Mine", "Example"])
    assert lib.names() == ["Example", "Mine"]  # names() keeps its own order
    assert [p.name for p in lib.list()] == ["Example", "Mine"]
    assert sorted(p.name for p in lib.folder.glob("*.json")) == ["Mine.json", "ex.json"]


def test_order_ignores_unreadable_and_odd_files(library):
    (library.folder / "broken.json").write_text("{not json", encoding="utf-8")
    (library.folder / "number.json").write_text(json.dumps({"name": 5, "kind": "cycle"}), encoding="utf-8")
    (library.folder / "list.json").write_text("[1, 2]", encoding="utf-8")
    assert names(library) == ["alpha", "Bravo", "Charlie"]


# ---- names -------------------------------------------------------------------
def test_name_problems(library):
    problem = library.name_problem
    assert problem("Echo") == ""
    assert problem("  ") == "Enter a name."
    assert problem(" Echo") and problem("Echo ")
    assert problem("x" * 61) and problem("x" * 60) == ""
    assert "already exists" in problem("ALPHA")                   # case-insensitive
    assert "already exists" in problem("an iv")                   # other kinds count
    assert problem("alpha", current="alpha") == ""                # unchanged name
    assert "already exists" in problem("bravo", current="alpha")
    assert problem("CON") and problem("nul.txt")                  # Windows device names
    library.save(cycle("a/b", [(1, 1)]))
    assert "cannot be used" in problem("a:b")                     # same file name a_b.json
    assert "letter case" in problem("Alpha", current="alpha")  # case-only rename: same file


# ---- Qt ----------------------------------------------------------------------
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def options(tmp_path, monkeypatch, qapp):
    """Open the real options dialog of a CyclePanel and hand the editor to a callback."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog
    from lda.core.workstation import Workstation
    from lda.ui.panels.quick_control import CyclePanel
    from lda.ui.theme import Theme
    from lda.ui.widgets.cycle_levels import CycleLevelsEditor

    ws = Workstation(data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    panel = CyclePanel(SimpleNamespace(ws=ws, theme=Theme(),
                                       settings=QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)))
    panel.configure(ws.profile)
    stored = []
    panel.stored.connect(stored.append)

    def open_(interact, settle=True):
        # settle=False returns straight after the dialog closes, as QDialog.exec does: events
        # queued while closing are not processed before the panel applies the result.
        def run(dialog):
            dialog.show()
            qapp.processEvents()
            interact(dialog, dialog.findChild(CycleLevelsEditor))
            if settle:
                qapp.processEvents()
            return dialog.result()
        monkeypatch.setattr(QDialog, "exec", run)
        panel.options()

    yield SimpleNamespace(ws=ws, panel=panel, open=open_, stored=stored)
    panel.close()
    ws.shutdown()


def answer(monkeypatch, text):
    """Make the next QMessageBox click the button with this text."""
    from PySide6.QtWidgets import QMessageBox
    asked = []

    def run(box):
        asked.append(box.text())
        assert box.defaultButton().text() == "Cancel"
        next(b for b in box.buttons() if b.text() == text).click()
    monkeypatch.setattr(QMessageBox, "exec", run)
    return asked


ROWS = [["1", "10"], ["2", "20"], ["3e1", "30"], ["", "40"], ["five", "50"]]


@pytest.mark.parametrize("src, dst, expected", [
    (0, 4, [1, 2, 3, 4, 0]),   # first to last
    (4, 0, [4, 0, 1, 2, 3]),   # last to first
    (1, 3, [0, 2, 3, 1, 4]),   # middle down
    (3, 1, [0, 3, 1, 2, 4]),   # middle up
])
def test_move_level_moves_whole_rows_as_typed(qapp, src, dst, expected):
    from lda.ui.theme import Theme
    from lda.ui.widgets.cycle_levels import CycleLevelsTable
    table = CycleLevelsTable("mV")
    table.enable_reordering(Theme())
    table.set_levels(ROWS)
    table.setCurrentCell(src, 1)
    emitted = []
    table.levelsChanged.connect(lambda: emitted.append(1))
    assert table.move_level(src, dst)
    assert table.levels() == [ROWS[i] for i in expected]
    assert emitted == [1] and (table.currentRow(), table.currentColumn()) == (dst, 1)


def test_move_level_in_place_or_single_row_does_nothing(qapp):
    from lda.ui.widgets.cycle_levels import CycleLevelsTable
    table = CycleLevelsTable()
    table.set_levels(ROWS)
    emitted = []
    table.levelsChanged.connect(lambda: emitted.append(1))
    assert not table.move_level(2, 2) and not table.move_level(0, 5) and not table.move_level(-1, 0)
    table.setCurrentCell(0, 0)
    assert not table.move_current(-1)
    table.setCurrentCell(4, 0)
    assert not table.move_current(1)
    assert table.levels() == ROWS and emitted == []
    table.set_levels([["7", "1"]])
    emitted.clear()
    table.setCurrentCell(0, 0)
    assert not table.move_current(1) and not table.move_current(-1) and emitted == []


def header_point(header, row, frac=0.5):
    from PySide6.QtCore import QPoint
    return QPoint(10, int(header.sectionViewportPosition(row) + header.sectionSize(row) * frac))


def drag(header, row, to_point, release=True):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    view = header.viewport()

    def send(kind, point, buttons):
        event = QMouseEvent(kind, QPointF(point), view.mapToGlobal(QPointF(point)), Qt.LeftButton, buttons,
                            Qt.NoModifier)
        QApplication.sendEvent(view, event)

    start = header_point(header, row)
    send(QMouseEvent.MouseButtonPress, start, Qt.LeftButton)
    middle = start + (to_point - start) / 2
    send(QMouseEvent.MouseMove, middle, Qt.LeftButton)
    send(QMouseEvent.MouseMove, to_point, Qt.LeftButton)
    if release:
        send(QMouseEvent.MouseButtonRelease, to_point, Qt.NoButton)


def release(header, point):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    view = header.viewport()
    QApplication.sendEvent(view, QMouseEvent(QMouseEvent.MouseButtonRelease, QPointF(point),
                                             view.mapToGlobal(QPointF(point)), Qt.LeftButton, Qt.NoButton,
                                             Qt.NoModifier))


def test_drag_levels_in_options_window(options, monkeypatch, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractItemView, QLineEdit
    seen = {}

    def interact(dialog, editor):
        table = editor.table
        table.set_levels(ROWS)
        header = table.verticalHeader()
        changes = []
        table.levelsChanged.connect(lambda: changes.append(table.levels()))
        # Drop on the lower half of row 3 = after row 3: row 1 becomes row 3.
        drag(header, 1, header_point(header, 3, 0.75))
        assert table.levels() == [ROWS[i] for i in (0, 2, 3, 1, 4)] and len(changes) == 1
        assert header.drag_row is None and not header.overlay.isVisible()
        # Back up: above row 1.
        drag(header, 3, header_point(header, 1, 0.2))
        assert table.levels() == ROWS
        # Below the last row's middle: to the end.
        drag(header, 0, header_point(header, 4, 0.9))
        assert table.levels() == [ROWS[i] for i in (1, 2, 3, 4, 0)]
        drag(header, 4, header_point(header, 0, 0.1))
        changes.clear()
        # Dropping where it started changes nothing and sends nothing.
        drag(header, 2, header_point(header, 2, 0.7))
        drag(header, 2, header_point(header, 3, 0.3))
        assert table.levels() == ROWS and changes == []
        # Esc cancels a drag in progress.
        drag(header, 0, header_point(header, 4, 0.9), release=False)
        assert header.drag_row == 0 and header.overlay.isVisible()
        QTest.keyClick(table, Qt.Key_Escape)
        assert header.drag_row is None and table.levels() == ROWS and changes == []
        release(header, header_point(header, 4, 0.9))
        assert table.levels() == ROWS and changes == []  # the release after Esc moves nothing
        # Dragging while a cell is being edited commits the typed value first, then moves it.
        table.setCurrentCell(2, 0)
        table.editItem(table.currentItem())
        entry = table.findChild(QLineEdit)
        entry.setText("-42.5")
        assert table.levels()[2][0] == "3e1"
        drag(header, 2, header_point(header, 0, 0.2))
        assert table.levels() == [["-42.5", "30"], ROWS[0], ROWS[1], ROWS[3], ROWS[4]]
        assert table.state() != QAbstractItemView.State.EditingState
        # Buttons and Alt+arrows move the current row and the current cell follows.
        up, down = editor.move_buttons
        table.setCurrentCell(0, 1)
        assert not up.isEnabled() and down.isEnabled()
        down.click()
        assert table.levels()[1] == ["-42.5", "30"] and (table.currentRow(), table.currentColumn()) == (1, 1)
        table.setFocus()
        QTest.keyClick(table, Qt.Key_Down, Qt.AltModifier)
        QTest.keyClick(table, Qt.Key_Down, Qt.AltModifier)
        assert table.currentRow() == 3 and table.levels()[3] == ["-42.5", "30"]
        QTest.keyClick(table, Qt.Key_Up, Qt.AltModifier)
        assert table.currentRow() == 2 and table.levels()[2] == ["-42.5", "30"]
        table.setCurrentCell(4, 0)
        assert up.isEnabled() and not down.isEnabled()
        seen["levels"] = table.levels()
        # The preview follows the table at once.
        table.set_levels([["5", "1"], ["-5", "1"]])
        drag(header, 1, header_point(header, 0, 0.2))
        assert list(editor.plot.curve.yData[:1]) == [-5] and "2 s per cycle" in editor.summary.text()
        table.set_levels(seen["levels"])
        dialog.reject()

    options.open(interact)
    assert options.panel.table.levels() != seen["levels"]  # Cancel keeps the panel unchanged


def test_card_table_does_not_reorder(options, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    table = options.panel.table
    before = table.levels()
    table.setCurrentCell(1, 0)
    QTest.keyClick(table, Qt.Key_Down, Qt.AltModifier)
    assert table.levels() == before and not table.reorderable


def test_saved_list_manage_and_reorder(options, monkeypatch, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit
    lib = options.ws.library
    for name, level in (("Pos-neg", 150), ("Stepwise", 50), ("Long hold", 100)):
        lib.save(cycle(name, [(0, 1), (level, 2)], 3))
    lib.save(Protocol(name="IV sweep", kind="iv", segments=[Segment("hold", {"level": 0, "duration": 1})]))
    lib.save(Protocol(name="Builder cycle", kind="cycle", segments=[Segment("ramp")]))
    (lib.folder / "garbage.json").write_text("{", encoding="utf-8")

    def settle():
        for _ in range(5):
            qapp.processEvents()

    def interact(dialog, editor):
        saved = editor.saved
        listed = ["Builder cycle", "Long hold", "Pos-neg", "Stepwise"]
        assert saved.names() == listed and saved.count.text() == "4"  # cycles only, broken one listed
        saved.list.setCurrentRow(0)
        assert not saved.load_b.isEnabled() and saved.tools["delete"].isEnabled()
        saved.load_selected()
        assert editor.source_protocol is None  # a broken protocol cannot be loaded
        # Loading over an unsaved draft asks first; Cancel is the default and keeps the draft.
        draft = editor.table.levels()
        saved.list.setCurrentRow(2)
        asked = answer(monkeypatch, "Cancel")
        QTest.keyClick(saved.list, Qt.Key_Return)
        assert asked and "unsaved changes" in asked[0] and editor.table.levels() == draft
        answer(monkeypatch, "Load and discard changes")
        saved.list.itemDoubleClicked.emit(saved.list.currentItem())
        assert editor.source_protocol.name == "Pos-neg" and editor.table.numeric_levels() == [(0, 1), (150, 2)]
        assert editor.source_chip.text() == "Pos-neg" and editor.source_chip.isVisible()
        # A single click only selects; loading another unedited protocol does not ask.
        saved.list.setCurrentRow(3)
        assert editor.source_protocol.name == "Pos-neg"
        asked = answer(monkeypatch, "Cancel")
        saved.load_b.click()
        assert asked == [] and editor.source_protocol.name == "Stepwise"
        editor.table.item(1, 0).setText("55")
        assert "edited" in editor.source_chip.text()
        editor.table.item(1, 0).setText("50")
        assert "edited" not in editor.source_chip.text()

        # Rename in place (F2); refused names keep the editor open with a message.
        saved.list.setCurrentRow(3)
        options.stored.clear()
        QTest.keyClick(saved.list, Qt.Key_F2)
        entry = saved.list.findChild(QLineEdit)
        entry.setText("pos-NEG")
        QTest.keyClick(entry, Qt.Key_Return)
        settle()
        assert "already exists" in saved.error.text() and saved.names() == listed
        settle()
        entry = saved.list.indexWidget(saved.list.currentIndex())
        assert isinstance(entry, QLineEdit) and entry.text() == "pos-NEG"
        entry.setText("Steps 50 mV")
        QTest.keyClick(entry, Qt.Key_Return)
        settle()
        listed[3] = "Steps 50 mV"
        assert saved.names() == listed and not saved.error.isVisible()
        assert editor.source_protocol.name == "Steps 50 mV" and editor.source_chip.text() == "Steps 50 mV"
        assert lib.exists("Steps 50 mV") and not lib.exists("Stepwise") and options.stored == ["Steps 50 mV"]
        # A failing file write is reported in the window, not raised.
        with monkeypatch.context() as patch:
            patch.setattr(type(lib), "rename", lambda *_: (_ for _ in ()).throw(PermissionError(13, "Denied")))
            saved.rename_to("Long hold", "Hold")
        assert "cannot be used" in saved.error.text() and "Denied" in saved.error.text()
        settle()
        entry = saved.list.indexWidget(saved.list.currentIndex())
        assert saved.current_name() == "Long hold" and entry.text() == "Hold"
        QTest.keyClick(entry, Qt.Key_Escape)
        settle()
        assert saved.list.indexWidget(saved.list.currentIndex()) is None and lib.exists("Long hold")

        # Duplicate goes right below the original.
        saved.list.setCurrentRow(1)
        QTest.keyClick(saved.list, Qt.Key_D, Qt.ControlModifier)
        listed.insert(2, "Long hold copy")
        assert saved.names() == listed and saved.current_name() == "Long hold copy"

        # Reorder with Alt+arrows, buttons and drops; each is written and survives a re-read.
        QTest.keyClick(saved.list, Qt.Key_Up, Qt.AltModifier)
        listed[1], listed[2] = listed[2], listed[1]
        assert saved.names() == listed and saved.current_name() == "Long hold copy"
        saved.tools["down"].click()
        listed[1], listed[2] = listed[2], listed[1]
        assert saved.names() == listed
        saved.drop_at(0, len(listed))          # first to last
        listed.append(listed.pop(0))
        assert saved.names() == listed
        saved.drop_at(2, 2)                    # in place: nothing written
        saved.drop_at(2, 3)
        assert saved.names() == listed
        assert [n for n, _ in ProtocolLibrary(lib.folder).cycle_order()] == listed

        # Delete asks first (Cancel default); deleting the loaded protocol keeps its levels.
        current = editor.table.levels()
        saved.list.setCurrentRow(listed.index("Steps 50 mV"))
        answer(monkeypatch, "Cancel")
        QTest.keyClick(saved.list, Qt.Key_Delete)
        assert lib.exists("Steps 50 mV")
        asked = answer(monkeypatch, "Delete")
        saved.tools["delete"].click()
        listed.remove("Steps 50 mV")
        assert asked and not lib.exists("Steps 50 mV") and saved.names() == listed
        assert editor.source_protocol is None and not editor.source_chip.isVisible()
        assert editor.table.levels() == current and options.stored[-1] == ""
        # The broken protocol can be deleted too.
        saved.list.setCurrentRow(listed.index("Builder cycle"))
        answer(monkeypatch, "Delete")
        saved.run_action("delete")
        listed.remove("Builder cycle")
        assert saved.names() == listed and not lib.exists("Builder cycle")
        # Save protocol… adds a new name at the end of the list.
        from PySide6.QtWidgets import QInputDialog
        monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("New one", True))
        editor.save_protocol()
        assert saved.names() == [*listed, "New one"] and editor.source_chip.text() == "New one"
        dialog.reject()

    options.open(interact)
    assert options.panel.source_protocol is None  # Cancel keeps the panel's own state
    reopened = ProtocolLibrary(lib.folder)
    assert reopened.names(kind="cycle") == sorted(reopened.names(kind="cycle"), key=str.lower)


def test_empty_list_shows_hint(options):
    def interact(dialog, editor):
        assert editor.saved.names() == [] and editor.saved.empty.isVisible()
        assert not editor.saved.list.isVisible() and not editor.saved.load_b.isEnabled()
        dialog.reject()
    options.open(interact)


def test_save_refuses_clashing_new_names(options, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    lib = options.ws.library
    lib.save(Protocol(name="My IV", kind="iv", segments=[Segment("hold", {"level": 0, "duration": 1})]))
    lib.save(cycle("a/b", [(1, 1)]))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: warnings.append(text))

    def interact(dialog, editor):
        for name in ("my iv", "a:b", "x" * 61):
            monkeypatch.setattr(QInputDialog, "getText", lambda *a, n=name, **k: (n, True))
            editor.save_protocol()
        dialog.reject()

    options.open(interact)
    assert len(warnings) == 3 and "already exists" in warnings[0] and "cannot be used" in warnings[1]
    assert sorted(lib.names()) == ["My IV", "a/b"]


def test_saved_order_matches_table_after_drag(options, monkeypatch):
    from PySide6.QtWidgets import QDialogButtonBox, QInputDialog
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Ordered", True))
    pairs = [["0", "1"], ["150", "2"], ["-150", "3"], ["75", "4"]]

    def interact(dialog, editor):
        table = editor.table
        table.set_levels(pairs)
        editor.cycles.setValue(4)
        header = table.verticalHeader()
        drag(header, 3, header_point(header, 0, 0.2))   # 75 first
        table.setCurrentCell(3, 0)
        table.move_current(-1)                           # -150 above 150
        editor.save_protocol()
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()

    options.open(interact)
    expected = [(75.0, 4.0), (0.0, 1.0), (-150.0, 3.0), (150.0, 2.0)]
    saved = options.ws.library.load("Ordered")
    assert cycle_sequence(saved) == (expected, 4)
    built = options.panel.build()
    assert [(s.p("level"), s.duration) for s in built.segments[:-1]] == expected
    assert built.segments[-1].p("count") == 4 and built == saved
    reloaded = ProtocolLibrary(options.ws.library.folder).load("Ordered")
    assert [(s.p("level"), s.duration) for s in reloaded.segments[:-1]] == expected


def test_running_cycle_is_a_snapshot(options, monkeypatch, ui_sim_clock, qapp):
    """Changing the panel, the options window and the library after Run does not change the run."""
    import numpy as np
    from lda.core.models import ProtocolState
    from lda.protocols.waveform_generator import render
    ws, panel = options.ws, options.panel
    lib = ws.library
    lib.save(cycle("Snap", [(10, 0.5), (-20, 0.4), (30, 0.5)], 2))

    def wait(cond, timeout=8):
        t0 = time.time()
        while time.time() - t0 < timeout:
            qapp.processEvents()
            ws.poll()
            if cond():
                return
            time.sleep(0.005)
        raise AssertionError("timed out")

    def load(dialog, editor):
        answer(monkeypatch, "Load and discard changes")
        editor.request_load("Snap")
        dialog.accept()
    options.open(load)
    panel.record.setChecked(False)
    channel = panel.channel_id
    ws.start_monitoring()
    ws.arm_output(True)
    panel.run()
    run = ws.protocols.run
    assert run is not None and run.state.active
    before = run.protocol.to_dict()
    expected = render(run.protocol, ws.protocols.rate)
    stream_levels = [s.p("level") for s, _n in run.program.stream.items]

    def meddle(dialog, editor):
        header = editor.table.verticalHeader()
        drag(header, 2, header_point(header, 0, 0.2))
        editor.table.item(0, 0).setText("99")
        editor.saved.list.setCurrentRow(0)
        editor.saved.rename_to("Snap", "Snap renamed")
        answer(monkeypatch, "Delete")
        editor.saved.delete_selected()
        dialog.accept()
    options.open(meddle)
    panel.table.item(0, 0).setText("-77")
    panel.cycles.setValue(9)
    assert run.state.active and ws.protocols.run is run  # still running while everything changed
    assert not lib.exists("Snap") and not lib.exists("Snap renamed")
    assert run.protocol.to_dict() == before
    assert [s.p("level") for s, _n in run.program.stream.items] == stream_levels
    wait(lambda: run.state == ProtocolState.COMPLETED)
    _start, data = ws.output.history.get(run.start_sample, run.end_sample)
    index = ws.output.index[channel]
    out = ws.output.outputs[index]
    written = np.array([out.to_physical(v) for v in data[index]])
    assert len(written) == len(expected)
    assert np.allclose(written, expected, atol=1e-6)
    ws.arm_output(False)


# ---- review round (alpha.20 fixes) -----------------------------------------
def settle(qapp, rounds=5):
    for _ in range(rounds):
        qapp.processEvents()


def load_into_panel(options, monkeypatch, name):
    """Load a saved protocol in the options window and press OK, so the card refers to it."""
    from PySide6.QtWidgets import QDialogButtonBox

    def interact(dialog, editor):
        answer(monkeypatch, "Load and discard changes")
        editor.request_load(name)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
    options.open(interact)
    assert options.panel.source_protocol.name == name


@pytest.mark.parametrize("focus", ["list", "cycles"])
def test_escape_during_header_drag_only_cancels_drag(options, qapp, focus):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    options.ws.library.save(cycle("Kept", [(1, 1)]))
    seen = {}

    def interact(dialog, editor):
        table = editor.table
        table.set_levels(ROWS)
        dialog.activateWindow()
        (editor.saved.list if focus == "list" else editor.cycles).setFocus()
        settle(qapp)
        header = table.verticalHeader()
        drag(header, 0, header_point(header, 4, 0.9), release=False)
        assert header.drag_row == 0
        QTest.keyClick(dialog.focusWidget() or dialog, Qt.Key_Escape)
        seen["visible"] = dialog.isVisible()
        seen["drag"] = header.drag_row
        release(header, header_point(header, 4, 0.9))
        seen["levels"] = table.levels()
        dialog.reject()

    options.open(interact)
    assert seen == {"visible": True, "drag": None, "levels": ROWS}


def test_open_rename_is_applied_by_ok(options, monkeypatch, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialogButtonBox
    lib = options.ws.library
    lib.save(cycle("Old", [(5, 1)]))
    load_into_panel(options, monkeypatch, "Old")

    def interact(dialog, editor):
        saved = editor.saved
        saved.list.setCurrentRow(0)
        QTest.keyClick(saved.list, Qt.Key_F2)
        saved.list.indexWidget(saved.list.currentIndex()).setText("New")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()  # no Enter

    options.open(interact, settle=False)
    assert lib.names() == ["New"] and options.panel.source_protocol.name == "New"


def test_refused_open_rename_keeps_window_open(options, monkeypatch, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialogButtonBox
    lib = options.ws.library
    lib.save(cycle("Old", [(5, 1)]))
    lib.save(cycle("Other", [(6, 1)]))
    seen = {}

    def interact(dialog, editor):
        saved = editor.saved
        saved.list.setCurrentRow(0)
        QTest.keyClick(saved.list, Qt.Key_F2)
        saved.list.indexWidget(saved.list.currentIndex()).setText("other")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
        settle(qapp)
        seen["visible"] = dialog.isVisible()
        seen["error"] = saved.error.text()
        seen["editor"] = saved.list.indexWidget(saved.list.currentIndex()).text()
        dialog.reject()

    options.open(interact)
    assert seen["visible"] and "already exists" in seen["error"] and seen["editor"] == "other"
    assert sorted(lib.names()) == ["Old", "Other"]


def test_rename_commits_when_focus_leaves(options, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    lib = options.ws.library
    lib.save(cycle("Old", [(5, 1)]))
    seen = {}

    def interact(dialog, editor):
        saved = editor.saved
        dialog.activateWindow()
        QTest.qWaitForWindowActive(dialog)
        saved.list.setCurrentRow(0)
        saved.list.setFocus()
        QTest.keyClick(saved.list, Qt.Key_F2)
        entry = saved.list.indexWidget(saved.list.currentIndex())
        entry.setFocus()
        entry.setText("Moved focus")
        editor.cycles.setFocus()
        settle(qapp)
        seen["names"] = saved.names()
        dialog.reject()

    options.open(interact)
    assert seen["names"] == ["Moved focus"] and lib.names() == ["Moved focus"]


@pytest.mark.parametrize("action", ["rename", "delete"])
def test_library_change_then_cancel_updates_card_source(options, monkeypatch, qapp, action):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    lib = options.ws.library
    lib.save(cycle("Source", [(5, 1), (7, 2)], 3))
    load_into_panel(options, monkeypatch, "Source")
    panel = options.panel

    def interact(dialog, editor):
        saved = editor.saved
        saved.list.setCurrentRow(0)
        if action == "rename":
            QTest.keyClick(saved.list, Qt.Key_F2)
            entry = saved.list.indexWidget(saved.list.currentIndex())
            entry.setText("Renamed")
            QTest.keyClick(entry, Qt.Key_Return)
            settle(qapp)
        else:
            answer(monkeypatch, "Delete")
            saved.delete_selected()
        dialog.reject()

    options.open(interact)
    if action == "rename":
        assert panel.source_protocol.name == "Renamed" and panel.build().name == "Renamed"
    else:
        assert panel.source_protocol is None and panel.table.numeric_levels() == [(5, 1), (7, 2)]

    def reopen(dialog, editor):
        assert (editor.source_protocol.name if editor.source_protocol else None) == \
            ("Renamed" if action == "rename" else None)
        dialog.reject()
    options.open(reopen)


def test_delete_finishes_when_order_write_fails(options, monkeypatch, qapp):
    lib = options.ws.library
    lib.save(cycle("Gone", [(5, 1)]))
    lib.save(cycle("Stay", [(6, 1)]))
    load_into_panel(options, monkeypatch, "Gone")
    deleted = []

    def interact(dialog, editor):
        saved = editor.saved
        saved.deleted.connect(deleted.append)
        saved.list.setCurrentRow(0)
        answer(monkeypatch, "Delete")
        with monkeypatch.context() as patch:
            patch.setattr(type(lib), "save_cycle_order",
                          lambda *_: (_ for _ in ()).throw(PermissionError(13, "Permission denied", "/x/y.tmp")))
            saved.delete_selected()
        assert saved.error.text() == "Could not update the protocol library: Permission denied"
        assert saved.names() == ["Stay"] and saved.loaded_name == ""
        assert editor.source_protocol is None and not editor.source_chip.isVisible()
        dialog.reject()

    options.open(interact)
    assert deleted == ["Gone"] and options.stored[-1] == "" and options.panel.source_protocol is None
    assert lib.names() == ["Stay"]


def test_list_drop_event_end_to_end(options, monkeypatch, qapp):
    """A QDropEvent sent to the list view goes through dropEvent, drop_gap and drop_at."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QDropEvent
    lib = options.ws.library
    for name in ("A", "B", "C", "D"):
        lib.save(cycle(name, [(1, 1)]))

    def interact(dialog, editor):
        view = editor.saved.list
        monkeypatch.setattr(QDropEvent, "source", lambda event: view)

        def drop(row, target_row, frac):
            view.setCurrentRow(row)
            rect = view.visualItemRect(view.item(target_row))
            point = QPointF(rect.center().x(), rect.top() + rect.height() * frac)
            mime = view.mimeData([view.item(row)])
            event = QDropEvent(point, Qt.CopyAction | Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
            # QApplication only delivers Drop to the target of a live drag, so call the handler directly.
            view.dropEvent(event)
            settle(qapp)
            return event

        drop(3, 0, 0.2)                                 # last to first
        assert editor.saved.names() == ["D", "A", "B", "C"] and editor.saved.current_name() == "D"
        event = drop(0, 3, 0.8)                         # first to last
        assert editor.saved.names() == ["A", "B", "C", "D"] and event.dropAction() == Qt.CopyAction
        drop(1, 1, 0.8)                                 # in place
        drop(1, 2, 0.2)                                 # just below itself: in place
        assert editor.saved.names() == ["A", "B", "C", "D"] and view.count() == 4
        dialog.reject()

    options.open(interact)
    assert [n for n, _ in ProtocolLibrary(lib.folder).cycle_order()] == ["A", "B", "C", "D"]


def test_moves_that_cannot_be_kept_are_explained(options, tmp_path, qapp):
    lib = options.ws.library
    lib.save(cycle("Mine", [(1, 1)]))
    lib.save(cycle("Zed", [(2, 1)]))
    lib.export_file("Mine", tmp_path / "mine.json")
    twin = lib.import_file(tmp_path / "mine.json")
    no_id = cycle("Hand made", [(3, 1)]).to_dict()
    no_id.pop("id")
    (lib.folder / "hand.json").write_text(json.dumps(no_id), encoding="utf-8")

    def interact(dialog, editor):
        saved = editor.saved
        assert saved.names() == ["Hand made", "Mine", twin, "Zed"]   # no order file yet: by name
        saved.list.setCurrentRow(2)
        assert saved.tools["up"].isEnabled()
        saved.run_action("up")
        # Once an order file exists the file without an ID goes last; the twins keep their relative order.
        assert saved.names() == ["Mine", twin, "Zed", "Hand made"]
        assert saved.error.text() == (
            "This protocol shares its ID with “Mine” (likely an imported copy), so their "
            "order cannot be changed. Duplicate it to get a separate copy.")
        saved.list.setCurrentRow(2)
        saved.run_action("up")                          # an ordinary move still works and clears the note
        assert saved.names() == ["Mine", "Zed", twin, "Hand made"] and not saved.error.isVisible()
        saved.list.setCurrentRow(3)
        assert saved.tools["up"].isEnabled()
        saved.run_action("up")
        assert saved.names()[-1] == "Hand made"
        assert saved.error.text() == ("This protocol file has no ID, so its position cannot be saved. "
                                      "Duplicate it to get a copy that can be moved.")
        saved.list.setCurrentRow(2)
        saved.run_action("down")                        # past the file without an ID: blocked by that file
        assert saved.names() == ["Mine", "Zed", twin, "Hand made"]
        assert saved.error.text() == ("“Hand made” has no ID, so its position cannot be saved. "
                                      "Duplicate it to get a copy that can be moved.")
        dialog.reject()

    options.open(interact)
    assert lib.load(twin).id == lib.load("Mine").id and "id" not in json.loads(
        (lib.folder / "hand.json").read_text(encoding="utf-8"))


def test_escape_after_refused_rename_clears_message(options, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    lib = options.ws.library
    lib.save(cycle("One", [(1, 1)]))
    lib.save(cycle("Two", [(2, 1)]))
    seen = {}

    def interact(dialog, editor):
        saved = editor.saved
        saved.list.setCurrentRow(0)
        QTest.keyClick(saved.list, Qt.Key_F2)
        entry = saved.list.indexWidget(saved.list.currentIndex())
        entry.setText("TWO")
        QTest.keyClick(entry, Qt.Key_Return)
        settle(qapp)
        assert saved.error.isVisible()
        QTest.keyClick(saved.list.indexWidget(saved.list.currentIndex()), Qt.Key_Escape)
        settle(qapp)
        seen["error"] = (saved.error.isVisible(), saved.error.text())
        seen["editing"] = saved.list.indexWidget(saved.list.currentIndex())
        dialog.reject()

    options.open(interact)
    assert seen == {"error": (False, ""), "editing": None} and lib.names() == ["One", "Two"]


def test_case_only_rename_says_why(library):
    assert library.name_problem("ALPHA", current="alpha") == (
        "Changing only the letter case is not supported. Choose a different name.")
    assert "already exists" in library.name_problem("ALPHA", current="Bravo")


def test_save_failure_message_matches_list_format(options, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: warnings.append(text))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Fresh", True))
    monkeypatch.setattr(type(options.ws.library), "save", lambda *a, **k: (_ for _ in ()).throw(
        PermissionError(13, "Permission denied", "/private/lib/Fresh.json.tmp")))

    def interact(dialog, editor):
        editor.save_protocol()
        dialog.reject()

    options.open(interact)
    assert warnings == ["Could not update the protocol library: Permission denied"]
