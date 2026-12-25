"""Data page list: what opens by itself, how the keys move, what a refresh or a search may change."""
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from lda.core.workstation import Workstation
from lda.hardware.config import default_profile
from lda.ui.main_window import MainWindow
from lda.ui.panels.data_browser import NO_FILES, NO_MATCH, DataBrowser
from lda.ui.panels.recording_files import FileSummary
from lda.ui.theme import Theme
from tools.dev.data_page_samples import build_experiment

CONDITIONS = dict(peptide="Alamethicin 0.5 µM", lipid="DPhPC", electrolyte="150 mM KCl")


def wait(check, seconds=10):
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(.005)
    assert check()


@pytest.fixture
def open_window(tmp_path, ui_sim_clock):
    made = []

    def make(experiment="SIM-A22"):
        app = QApplication.instance() or QApplication([])
        ws = Workstation(default_profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
        metadata = ws.experiment.snapshot()
        metadata["experiment"]["id"], metadata["pipette"]["number"] = experiment, 2
        ws.experiment.update(metadata)
        w = MainWindow(ws, QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
        w.show()
        w.ui_timer.stop()
        w.resize(1536, 824)
        app.processEvents()
        made.append(w)
        return w
    yield make
    for w in made:
        w.ws.shutdown()
        w.ws.poll()
        w.close()
        w.deleteLater()         # windows left behind slow down every later one
        QApplication.sendPostedEvents(w, QEvent.DeferredDelete)
    QApplication.processEvents()


def enter(w):
    w.navigate("data")
    listed(w)


def listed(w):
    wait(lambda: w.file_catalog.future is None and not w.viewer.busy)


def shown(w):
    return w.viewer.file.path if w.viewer.file else None


@pytest.fixture
def browser():
    QApplication.instance() or QApplication([])
    b = DataBrowser(Theme("light"))
    b.resize(320, 400)
    b.show()
    b.opened = []
    b.file_selected.connect(b.opened.append)
    yield b
    b.close()


def rows(folder, count, **kw):
    return [FileSummary(folder / f"{i:04d}-Detection-{i:03d}.tdms", "Detection", "", 8., 1000, 1000. + i,
                        **{"status": "completed", "conditions": CONDITIONS, **kw}) for i in reversed(range(count))]


def fill(b, tmp_path, first=3, second=3, current=None):
    groups = [(tmp_path / f"Pipette-{n:02d}", rows(tmp_path / f"Pipette-{n:02d}", count))
              for n, count in ((1, first), (2, second))]
    b.show_files(tmp_path, groups, current)
    return groups


def headers(b):
    return [b.item(i) for i in range(b.count()) if not b.item(i).data(Qt.UserRole)]


# ---------------------------------------------------------------- opening by itself

def test_auto_opens_latest_completed(open_window, tmp_path):
    paths = build_experiment(tmp_path / "data", long_seconds=3)
    w = open_window()
    enter(w)
    assert shown(w) == paths["step"]
    assert w.data_files.currentItem().data(Qt.UserRole) == str(paths["step"])


def test_skips_file_being_recorded(open_window, tmp_path, monkeypatch):
    paths = build_experiment(tmp_path / "data", long_seconds=3)
    w = open_window()
    monkeypatch.setattr(w.ws.recording, "_active", SimpleNamespace(
        active=True, path=paths["step"], name=paths["step"].name))
    result = w.file_catalog._read(w.ws.experiment.folder(), "SIM-A22", None, True)
    w.stack.setCurrentWidget(w.data_page)
    w._auto_open = True
    w._show_recording_files(result)
    monkeypatch.undo()
    listed(w)
    assert shown(w) == paths["incomplete"]      # finished, with issues: the newest finished file


def test_no_auto_open_when_viewer_has_file(open_window, tmp_path):
    paths = build_experiment(tmp_path / "data", long_seconds=3)
    w = open_window()
    w.open_in_viewer(paths["seal"])
    listed(w)
    w.navigate("exp")
    enter(w)
    assert shown(w) == paths["seal"]


def test_empty_experiment_shows_empty_state(open_window):
    w = open_window("SIM-EMPTY")
    enter(w)
    assert shown(w) is None and w.data_files.message == NO_FILES
    w.data_filter.setText("x")
    assert w.data_files.message == NO_FILES


# ---------------------------------------------------------------- keys

def test_arrow_keys_skip_headers(browser, tmp_path):
    groups = fill(browser, tmp_path)
    order = [row.path for _, files in reversed(groups) for row in files]
    for _ in range(8):
        QTest.keyClick(browser, Qt.Key_Down)
    assert browser.opened == order              # every file once, no header, no wrap at the end
    browser.opened.clear()
    for _ in range(8):
        QTest.keyClick(browser, Qt.Key_Up)
    assert browser.opened == order[-2::-1]
    QTest.keyClick(browser, Qt.Key_End)
    QTest.keyClick(browser, Qt.Key_Home)
    assert browser.opened[-2:] == [order[-1], order[0]]


def test_arrow_from_hidden_current_goes_to_nearest_visible(browser, tmp_path):
    groups = fill(browser, tmp_path, current=None)
    second = groups[1][1]
    browser.select(second[1].path)
    browser.set_filter("0000")                  # hides the current row
    QTest.keyClick(browser, Qt.Key_Down)
    assert browser.opened == [second[2].path]
    browser.set_filter("")
    for header in headers(browser):
        browser.toggle(header)
    browser.opened.clear()
    QTest.keyClick(browser, Qt.Key_Down)
    assert browser.opened == []                 # everything collapsed: nowhere to go


# ---------------------------------------------------------------- rows and headers

def test_row_shows_trial_label_note_resistance_time_duration(browser, tmp_path):
    folder = tmp_path / "Pipette-02"
    row = FileSummary(folder / "0002-IV-000.tdms", "IV", "+100 mV", 8., 2_000_000, 1000., "completed", "ok",
                      note="after wash", conditions=CONDITIONS)
    browser.set_resistance(row.path, SimpleNamespace(text="2.05 GΩ", method="Final step estimate", reason="",
                                                     estimate=True))
    browser.show_files(tmp_path, [(folder, [row])])
    text = browser.item(1).text()
    for part in ("0002-IV-000", "IV · +100 mV", "after wash", "2.05 GΩ", "8.0 s", row.clock):
        assert part in text
    tip = browser.item(1).toolTip().splitlines()
    assert tip == [str(row.path), "2.0 MB", "Note: after wash", "Resistance 2.05 GΩ · Final step estimate"]
    assert not browser.grab().isNull()


def test_incomplete_and_fault_rows_show_warning(browser, tmp_path):
    folder = tmp_path / "Pipette-02"
    base = rows(folder, 4)
    files = [replace(base[0], status="completed_with_issues", integrity="incomplete", issues="DAQ fault"),
             replace(base[1], error="truncated header", status=""), base[2],
             replace(base[3], status="incomplete")]
    browser.show_files(tmp_path, [(folder, files)], recording=base[3].path)
    texts = [browser.item(i).text() for i in range(1, 5)]
    assert "incomplete: DAQ fault" in texts[0] and "unreadable: truncated header" in texts[1]
    assert "incomplete" not in texts[2]
    assert "recording" in texts[3] and "incomplete" not in texts[3]
    assert not browser.grab().isNull()


def test_header_shows_conditions(browser, tmp_path):
    folder = tmp_path / "Pipette-02"
    browser.show_files(tmp_path, [(folder, rows(folder, 2)), (tmp_path / "Pipette-01", rows(
        tmp_path / "Pipette-01", 1, conditions=CONDITIONS | dict(peptide="")))])
    second, first = headers(browser)
    assert (second.title, second.detail, second.count) == ("P02 Alamethicin 0.5 µM", "DPhPC · 150 mM KCl", 2)
    assert first.title == "P01 No peptide"


def test_header_shows_multiple_when_conditions_differ(browser, tmp_path):
    folder = tmp_path / "Pipette-02"
    files = rows(folder, 3)
    files[0] = replace(files[0], conditions=CONDITIONS | dict(peptide="Alamethicin 1 µM"))
    files.append(replace(files[0], path=folder / "outside.tdms", conditions={}))    # says nothing about conditions
    browser.show_files(tmp_path, [(folder, files)])
    header = headers(browser)[0]
    assert header.title == "P02 Multiple (2)" and header.detail == "DPhPC · 150 mM KCl"
    assert "Alamethicin 0.5 µM (2 files)" in header.toolTip() and "Alamethicin 1 µM (1 files)" in header.toolTip()


def test_pipettes_newest_first(browser, tmp_path):
    groups = [(tmp_path / name, rows(tmp_path / name, 2)) for name in ("Pipette-02", "P10__DPhPC", "Extra", "Pipette-01")]
    browser.show_files(tmp_path, groups)
    assert [h.title.split()[0] for h in headers(browser)] == ["P10", "P02", "P01", "Extra"]
    assert browser.item(1).data(Qt.UserRole).endswith("0001-Detection-001.tdms")


def test_long_filename_and_note_elided_with_tooltip(browser, tmp_path):
    folder = tmp_path / "Pipette-01"
    name, note = "x" * 90 + ".tdms", "很长的备注 " * 40
    row = replace(rows(folder, 1)[0], path=folder / name, trial="", note=note, conditions={})
    browser.show_files(tmp_path, [(folder, [row])])
    assert not browser.grab().isNull() and not browser.horizontalScrollBar().isVisible()
    assert browser.visualItemRect(browser.item(1)).width() <= browser.viewport().width()
    assert name in browser.item(1).toolTip() and note in browser.item(1).toolTip()


# ---------------------------------------------------------------- collapse and search

def test_collapse_persists_across_refresh(browser, tmp_path):
    fill(browser, tmp_path)
    QTest.mouseClick(browser.viewport(), Qt.LeftButton, pos=browser.visualItemRect(headers(browser)[0]).center())
    assert [browser.item(i).isHidden() for i in range(1, 4)] == [True] * 3 and not headers(browser)[0].isHidden()
    fill(browser, tmp_path, second=4)
    assert all(browser.item(i).isHidden() for i in range(1, 5)) and not browser.item(6).isHidden()
    browser.set_filter("0003")
    assert not browser.item(1).isHidden()       # a match inside a collapsed group is still found
    browser.set_filter("")
    assert browser.item(1).isHidden() and browser.opened == []
    assert browser.reveal(browser.rows[browser.item(1).data(Qt.UserRole)].path)
    assert not browser.item(1).isHidden()


def test_search_matches_note_condition_resistance(browser, tmp_path):
    groups = fill(browser, tmp_path)
    a, b = groups[1][1][:2]
    browser.set_note(a.path, "After Wash")
    browser.set_resistance(b.path, SimpleNamespace(text="2.05 GΩ", method="Linear I–V fit", reason="", estimate=False))
    visible = lambda: [browser.item(i).data(Qt.UserRole) for i in range(browser.count())
                       if browser.item(i).data(Qt.UserRole) and not browser.item(i).isHidden()]
    for text, expected in (("wash", [str(a.path)]), ("2.05", [str(b.path)]), ("p02 wash", [str(a.path)]),
                           ("wash 2.05", [])):
        browser.set_filter(text)
        assert visible() == expected, text
    assert browser.message == NO_MATCH
    browser.set_filter("alamethicin KCL")
    assert len(visible()) == 6


def test_search_hiding_current_does_not_reopen(browser, tmp_path):
    groups = fill(browser, tmp_path)
    path = groups[0][1][0].path
    browser.select(path)
    browser.set_filter("nothing")
    browser.set_filter("")
    assert browser.opened == [] and browser.currentItem().data(Qt.UserRole) == str(path)


# ---------------------------------------------------------------- refresh

def test_new_file_updates_list_without_switching(open_window, tmp_path):
    paths = build_experiment(tmp_path / "data", long_seconds=3)
    w = open_window()
    enter(w)
    extra = paths["step"].with_name("0004-IV-002-SIM.tdms")
    extra.write_bytes(paths["step"].read_bytes())
    w._refresh_data_files()
    listed(w)
    assert w.data_files.item_for(extra) is not None
    assert shown(w) == paths["step"] and w.data_files.currentItem().data(Qt.UserRole) == str(paths["step"])


def test_refresh_keeps_selection_scroll_and_does_not_reopen(browser, tmp_path):
    groups = fill(browser, tmp_path, 30, 30)
    path = groups[0][1][20].path
    browser.select(path)
    QApplication.processEvents()
    browser.verticalScrollBar().setValue(900)
    top = browser.itemAt(5, 1).data(Qt.UserRole)
    offset = browser.visualItemRect(browser.itemAt(5, 1)).top()
    fill(browser, tmp_path, 30, 33, current=path)       # three new files above the visible part
    QApplication.processEvents()
    item = browser.itemAt(5, 1)
    assert (item.data(Qt.UserRole), browser.visualItemRect(item).top()) == (top, offset)
    assert browser.currentItem().data(Qt.UserRole) == str(path) and browser.opened == []


def test_filter_does_not_reopen_or_jump(open_window, tmp_path):
    paths = build_experiment(tmp_path / "data", long_seconds=3)
    w = open_window()
    enter(w)
    opened = []
    w.data_files.file_selected.connect(opened.append)
    for text in ("detection", "seal", "", "iv"):
        w.data_filter.setText(text)
        w._refresh_data_files()
        listed(w)
    assert opened == [] and shown(w) == paths["step"]


def test_current_file_removed_keeps_plot(open_window, tmp_path):
    paths = build_experiment(tmp_path / "data", long_seconds=3)
    w = open_window()
    w.open_in_viewer(paths["seal"])
    listed(w)
    wait(lambda: w.viewer.plots and w.viewer.plots[0][2].xData is not None)
    w.file_catalog.cache.clear()
    result = w.file_catalog._read(w.ws.experiment.folder(), "SIM-A22", None, True)
    for files in result[3].values():
        files[:] = [row for row in files if row.path != paths["seal"]]
    w._show_recording_files(result)
    assert shown(w) == paths["seal"] and w.viewer.plots[0][2].xData.size > 1
    assert w.data_files.currentItem() is None
