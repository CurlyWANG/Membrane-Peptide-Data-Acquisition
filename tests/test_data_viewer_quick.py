"""Data page viewer: quick file changes, layout, vertical range, cursor values, details and broken files."""
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("PySide6")
import pyqtgraph as pg
from nptdms import ChannelObject, TdmsWriter
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from lda.storage.tdms_reader import RecordingFile
from lda.ui.dialogs import data_viewer, recording_view
from lda.ui.dialogs.data_viewer import DataViewer
from lda.ui.theme import Theme
from tools.dev.data_page_samples import detection, staircase, write_recording

RATE = 50_000
IV_MARK = [dict(kind="protocol_start", run_id="1", sample=0, file_sample=0)]


def wait(check, seconds=10):
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(.002)
    assert check()


@pytest.fixture
def viewer():
    app = QApplication.instance() or QApplication([])
    v = DataViewer(Theme("light"), embedded=True)
    v.show()
    v.resize(1200, 700)
    app.processEvents()
    yield v
    v.close()
    app.processEvents()


@pytest.fixture
def show(viewer):
    def show(path, **kw):
        viewer.open(path, **kw)
        wait(lambda: not viewer.busy)
        wait(lambda: not viewer.busy)       # drawing sets the range, which may start one more read
        return viewer
    return show


def flat(path, seconds=2., level=100., amps=50., **kw):
    n = int(RATE * seconds)
    return write_recording(path, np.full(n, level), np.full(n, amps), **kw)


@pytest.fixture
def iv(tmp_path):
    return write_recording(tmp_path / "0000-IV-000.tdms", *staircase(), trial="IV", markers=IV_MARK, pipette=2)


def external(path, *names, rate=1000., unit="pA"):
    with TdmsWriter(str(path)) as writer:
        writer.write_segment([ChannelObject("Data", name, np.arange(200.) + 1000 * i,
                                            dict(wf_increment=1 / rate, unit_string=unit))
                              for i, name in enumerate(names)])
    return path


def item(viewer, text):
    return next(viewer.channels.item(i) for i in range(viewer.channels.count())
                if text in viewer.channels.item(i).text())


def left(plot):
    return plot.getAxis("left").labelText


# ---------------------------------------------------------------- opening

def test_rapid_changes_draw_only_last(viewer, tmp_path, monkeypatch):
    files = [flat(tmp_path / f"{i}.tdms", .2, amps=10. * i) for i in range(6)]
    drawn, read = [], []
    real = data_viewer.load_recording
    monkeypatch.setattr(data_viewer, "load_recording", lambda path, *a, **kw: read.append(path) or real(path, *a, **kw))
    layout = viewer.charts.show_view
    monkeypatch.setattr(viewer.charts, "show_view", lambda view, *a: drawn.append(view.file.path) or layout(view, *a))
    for path in files:
        viewer.open(path)
        QTest.qWait(10)
        assert viewer.title.toolTip() == str(path)      # the header does not wait for the file
    wait(lambda: not viewer.busy)
    assert drawn == read == [files[-1]]


def test_change_during_a_read_cancels_it(viewer, tmp_path, monkeypatch):
    slow, last = flat(tmp_path / "slow.tdms", .2), flat(tmp_path / "last.tdms", .2)
    started, stopped = threading.Event(), []
    real = data_viewer.load_recording

    def load(path, *a, should_stop, progress):
        if path == slow:
            started.set()
            while not should_stop():
                time.sleep(.001)
            stopped.append(path)
            raise data_viewer.ReadCancelled
        return real(path, *a, should_stop=should_stop, progress=progress)
    monkeypatch.setattr(data_viewer, "load_recording", load)
    viewer.open(slow)
    wait(started.is_set)
    viewer.open(last)
    wait(lambda: not viewer.busy)
    assert stopped == [slow] and viewer.file.path == last


def test_old_traces_are_dimmed_until_the_new_file_is_drawn(viewer, show, tmp_path):
    show(flat(tmp_path / "a.tdms", .2))
    viewer.open(flat(tmp_path / "b.tdms", .2))
    assert viewer.charts.main_curve.opacity() < 1 and not viewer.plots and not viewer.export_b.isEnabled()
    wait(lambda: not viewer.busy)
    assert viewer.charts.main_curve.opacity() == 1 and viewer.export_b.isEnabled()


def test_each_file_starts_full_length(viewer, show, tmp_path):
    a, b = flat(tmp_path / "a.tdms", 2.), flat(tmp_path / "b.tdms", 5.)
    show(a)
    viewer.charts.main.setXRange(.5, .6, padding=0)
    show(b)
    x0, x1 = viewer.charts.visible()
    assert x0 <= 0 and 5 <= x1 < 5.2


def test_open_runs_off_gui_thread(viewer, show, iv, monkeypatch):
    threads = []
    init = RecordingFile.__init__
    monkeypatch.setattr(RecordingFile, "__init__",
                        lambda self, *a, **kw: threads.append(threading.get_ident()) or init(self, *a, **kw))
    show(iv)
    viewer.charts.main.setXRange(.5, .6, padding=0)
    wait(lambda: not viewer.busy)
    assert len(threads) >= 2 and threading.get_ident() not in threads


def test_same_file_is_read_again_only_when_it_changed(viewer, show, tmp_path, monkeypatch):
    path = flat(tmp_path / "a.tdms", 1.)
    show(path)
    reads = []
    real = data_viewer.load_recording
    monkeypatch.setattr(data_viewer, "load_recording", lambda *a, **kw: reads.append(1) or real(*a, **kw))
    show(path)
    assert not reads
    flat(path, 3.)
    show(path)
    assert reads == [1] and viewer.view.seconds == 3


def test_recording_state_is_shown_and_kept_after_it_finished(viewer, show, tmp_path):
    path = flat(tmp_path / "a.tdms", .2)
    viewer.recording = path
    show(path)
    assert viewer.status.text() == "● still recording"
    viewer.refresh_summary(None, None, False)
    assert "opened while recording" in viewer.status.text() and "again" in viewer.status.toolTip()


# ---------------------------------------------------------------- layout

def test_layout_current_main_command_strip(viewer, show, iv):
    show(iv)
    (main, current, _), (strip, command, _) = viewer.plots
    assert (current.unit, command.unit) == ("pA", "mV") and command.group == "Command"
    assert left(main) == "Current (pA)" and left(strip) == "mV"
    assert strip.getAxis("bottom").labelText == "Time in file (s)"
    assert main.geometry().bottom() <= strip.geometry().top() + 1
    assert main.geometry().height() > 3 * strip.geometry().height()


def test_x_axes_linked(viewer, show, iv):
    show(iv)
    viewer.plots[0][0].setXRange(.5, 1, padding=0)
    QApplication.processEvents()
    np.testing.assert_allclose(viewer.plots[1][0].viewRange()[0], (.5, 1), atol=.01)


def test_file_without_command_hides_strip(viewer, show, tmp_path, iv):
    show(iv)
    path = write_recording(tmp_path / "nocommand.tdms", None, np.full(5000, 7.), voltage=False)
    show(path)
    assert [ref.unit for _, ref, _ in viewer.plots] == ["pA"]
    assert viewer.charts.strip not in viewer.gw.ci.items
    show(iv)
    assert viewer.charts.strip in viewer.gw.ci.items and len(viewer.plots) == 2


def test_measured_v_hidden_by_default_and_sticky(viewer, show, iv, tmp_path):
    show(iv)
    assert not viewer.measured.isChecked() and len(viewer.plots) == 2
    viewer.measured.setChecked(True)
    wait(lambda: not viewer.busy)
    assert viewer.plots[2][0] is viewer.charts.strip and viewer.plots[2][2].xData.size > 1
    assert item(viewer, "Raw / Voltage").checkState() == Qt.Checked
    show(flat(tmp_path / "next.tdms"))
    assert len(viewer.plots) == 3 and viewer.plots[2][2].xData.size > 1
    item(viewer, "Raw / Voltage").setCheckState(Qt.Unchecked)
    assert not viewer.measured.isChecked() and len(viewer.plots) == 2


@pytest.mark.parametrize("ticked", [False, True])
def test_measured_v_is_off_without_a_command_channel(viewer, show, iv, tmp_path, ticked):
    show(iv)
    usual = viewer.measured.toolTip()
    viewer.measured.setChecked(ticked)
    wait(lambda: not viewer.busy)
    show(cut(flat(tmp_path / "half.tdms"), .5))
    assert viewer.view.command is None and viewer.view.measured is not None
    assert not viewer.measured.isEnabled() and viewer.measured.toolTip() == "No command channel to draw on"
    voltage = item(viewer, "Raw / Voltage")                 # the same switch in Details
    assert not voltage.flags() & Qt.ItemIsUserCheckable and voltage.checkState() == Qt.Unchecked
    show(iv)
    assert viewer.measured.isEnabled() and viewer.measured.toolTip() == usual
    assert viewer.measured.isChecked() == ticked and len(viewer.plots) == 2 + ticked
    assert item(viewer, "Raw / Voltage").flags() & Qt.ItemIsUserCheckable


def test_event_markers_drawn_with_label(viewer, show, tmp_path):
    marks = [dict(kind="event", label="Peptide added", description="0.5 µM", file_sample=RATE),
             dict(kind="event", label="Hidden", description="too close", file_sample=RATE + 100),
             dict(kind="event", label="Last", file_sample=2 * RATE - 100),
             dict(kind="protocol_start", file_sample=500), dict(kind="amplifier_change", file_sample=700)]
    show(flat(tmp_path / "a.tdms", 2., markers=marks))
    lines = [line for line in viewer.charts.main.items if isinstance(line, pg.InfiniteLine)]
    assert sorted(line.value() for line in lines) == [.01, 1., 1.002, 1.998]
    labels = {line.value(): line.label for line in viewer.charts.events}
    assert labels[1.].toPlainText() == "Peptide added 0.5 µM" and labels[1.].isVisible()
    assert not labels[1.002].isVisible()                    # would cover the previous name
    box = viewer.charts.main.getViewBox().sceneBoundingRect()
    assert labels[1.998].isVisible() and labels[1.998].sceneBoundingRect().right() <= box.right() + 1
    viewer.charts.main.setXRange(1., 1.004, padding=.1)
    assert labels[1.].isVisible() and labels[1.002].isVisible()


def test_iv_plot_only_for_iv_files(viewer, show, iv, tmp_path):
    show(iv)
    assert viewer.charts.iv.isVisible()
    volts, amps = viewer.charts.iv_curve.xData, viewer.charts.iv_curve.yData
    np.testing.assert_allclose(volts, np.arange(-100, 101, 20.), atol=.01)
    np.testing.assert_allclose(amps, volts / 2.05, atol=.2)
    show(flat(tmp_path / "a.tdms"))
    assert not viewer.charts.iv.isVisible()


# ---------------------------------------------------------------- vertical range

def test_offscale_label_text(viewer, show, tmp_path):
    current = np.full(2 * RATE, 50.)
    current[0], current[RATE + 3] = -2055., 1980.
    path = write_recording(tmp_path / "a.tdms", np.r_[np.full(RATE, -100.), np.full(RATE, 100.)], current,
                           markers=IV_MARK)
    show(path)
    charts = viewer.charts
    assert charts.off_scale_text().splitlines() == ["Step transient off scale ▲ +1,980 pA at 1.000 s",
                                                    "Step transient off scale ▼ −2,055 pA at 0.000 s"]
    assert "off scale" in charts.off_scale.item.toPlainText()
    charts.main.setYRange(-3000, 60)
    assert charts.off_scale_text() == "Step transient off scale ▲ +1,980 pA at 1.000 s"
    charts.main.setYRange(-3000, 3000)
    assert charts.off_scale_text() == "" == charts.off_scale.item.toPlainText().strip()


def test_curve_data_not_clipped(viewer, show, iv):
    show(iv)
    with RecordingFile(iv) as rec:
        raw = rec.read(viewer.view.current, 0, viewer.view.current.length)
    drawn, (low, high) = viewer.charts.main_curve.yData, viewer.charts.main.viewRange()[1]
    assert (drawn.min(), drawn.max()) == (raw.min(), raw.max())
    assert raw.min() < low and high < raw.max()


def test_no_finite_samples_notice(viewer, show, tmp_path):
    show(write_recording(tmp_path / "a.tdms", np.zeros(5000), np.full(5000, np.nan)))
    assert viewer.charts.notice.text == "No finite samples"


# ---------------------------------------------------------------- cursor and view

def ramp(path):
    n = 4 * RATE
    return write_recording(path, np.full(n, 100.), np.arange(n) * .01)


def test_cursor_readout_exact_when_zoomed(viewer, show, tmp_path):
    show(ramp(tmp_path / "a.tdms"))
    viewer.charts.main.setXRange(1, 1.01, padding=0)
    wait(lambda: not viewer.busy)
    viewer.charts.show_cursor(1.005)
    row = int(1.005 * RATE)
    assert viewer.readout.text() == f"1.0050 s&nbsp;&nbsp;<b>{row * .01:.1f} pA</b>&nbsp;&nbsp;100 mV"
    viewer.charts.show_cursor(None)
    assert viewer.readout.text() == "—" and not viewer.charts.cursors[0].isVisible()


def test_cursor_readout_range_when_binned(viewer, show, tmp_path):
    show(ramp(tmp_path / "a.tdms"))
    viewer.charts.show_cursor(2.)
    text = viewer.readout.text()
    low, high = (float(v) for v in text.split("<b>")[1].split(" pA")[0].split("…"))
    assert low <= 1000 <= high and high - low < 5


def test_mouse_moves_the_cursor_and_leaving_hides_it(viewer, show, iv):
    show(iv)
    charts = viewer.charts
    charts._mouse_moved(charts.main.getViewBox().mapViewToScene(QPointF(1.1, 0)))
    wait(lambda: viewer.readout.text() != "—")
    assert viewer.readout.text().startswith("1.1")
    assert [round(line.value(), 1) for line in charts.cursors] == [1.1, 1.1]
    QApplication.sendEvent(charts.gw.viewport(), QEvent(QEvent.Leave))
    assert viewer.readout.text() == "—"


def test_fit_restores_the_command_strip(viewer, show, iv):
    """The strip was fitted to the zoomed part that was still drawn, so other steps were cut off."""
    show(iv)
    full = viewer.charts.strip.viewRange()
    viewer.charts.main.setXRange(.45, .55, padding=0)
    wait(lambda: not viewer.busy and len(viewer.charts.command_curve.xData) and viewer.charts.command_curve.xData[0] > .4)
    viewer.fit_b.click()
    np.testing.assert_allclose(viewer.charts.strip.viewRange(), full)


def test_fit_and_double_click_restore_full_view(viewer, show, iv):
    show(iv)
    full = viewer.charts.main.viewRange()

    def zoom():
        viewer.charts.main.setRange(xRange=(.5, .6), yRange=(-1, 1), padding=0)
    zoom()
    viewer.fit_b.click()
    np.testing.assert_allclose(viewer.charts.main.viewRange(), full)
    zoom()
    where = viewer.charts.main.getViewBox().sceneBoundingRect().center()
    click = SimpleNamespace(double=lambda: True, button=lambda: Qt.LeftButton, scenePos=lambda: where, accept=lambda: None)
    viewer.charts.gw.scene().sigMouseClicked.emit(click)
    np.testing.assert_allclose(viewer.charts.main.viewRange(), full)


def test_full_view_after_zoom_comes_from_memory(viewer, show, iv, monkeypatch):
    show(iv)
    whole = viewer.charts.main_curve.xData.copy()
    viewer.charts.main.setXRange(.5, .6, padding=0)
    wait(lambda: not viewer.busy)
    assert len(viewer.charts.main_curve.xData) != len(whole)
    monkeypatch.setattr(data_viewer, "read_range", lambda *a, **kw: pytest.fail("read again"))
    monkeypatch.setattr(data_viewer, "read_whole", lambda *a, **kw: pytest.fail("read again"))
    viewer.fit()
    wait(lambda: not viewer.busy)
    np.testing.assert_array_equal(viewer.charts.main_curve.xData, whole)


@pytest.mark.parametrize("values, x, expected", [
    ([[0., 1.], [2., 3.]], .4, (2., 2.)), ([[0., 1.], [2., 3.]], .6, (3., 3.)),
    ([[0., 0., 5., 5.], [1., 2., 3., 4.]], 4.9, (1., 2.)), ([[0., 0., 5., 5.], [1., 2., 3., 4.]], 5., (3., 4.)),
    ([[0., 1.], [2., np.nan]], 1., None), ([[], []], 0., None), ([[0., 1.], [2., 3.]], 9., None)])
def test_value_at(values, x, expected):
    assert recording_view.value_at(tuple(map(np.array, values)), x, 1.) == expected


# ---------------------------------------------------------------- details and export

def test_details_closed_by_default(viewer, show, iv):
    show(iv)
    assert not viewer.details.isVisible() and viewer.meta.topLevelItemCount() == 0
    viewer.details_b.click()
    viewer.details.setCurrentWidget(viewer.meta)
    assert viewer.details.isVisible()
    keys = {viewer.meta.topLevelItem(i).text(0) for i in range(viewer.meta.topLevelItemCount())}
    assert {"trial_type", "metadata_json"} <= keys


def test_stage_channels_unchecked_by_default_and_plot_when_checked(viewer, show, tmp_path):
    path = flat(tmp_path / "a.tdms", 2., stage=(np.arange(3.) * .5, [10., 11., 12.]))
    show(path)
    assert not viewer.charts.extras and item(viewer, "Motor Z").checkState() == Qt.Unchecked
    item(viewer, "Motor Z").setCheckState(Qt.Checked)
    (plot,) = viewer.charts.extras
    assert left(plot) == "Motor Z (µm)" and plot.getAxis("bottom").labelText == "Time in file (s)"
    np.testing.assert_array_equal(plot.curves[0].yData, [10., 11., 12.])
    show(flat(tmp_path / "b.tdms", 2.))
    assert not viewer.charts.extras
    show(path)
    assert viewer.charts.extras                 # the tick is remembered


def test_current_and_command_ticks_are_fixed(viewer, show, iv):
    show(iv)
    for name in ("Raw / Current", "Command / "):
        assert item(viewer, name).checkState() == Qt.Checked
        assert not item(viewer, name).flags() & Qt.ItemIsUserCheckable


def test_marker_double_click_centers_view(viewer, show, tmp_path):
    show(flat(tmp_path / "a.tdms", 2., markers=[dict(kind="event", label="X", file_sample=RATE)]))
    viewer.charts.main.setXRange(0, .2, padding=0)
    viewer.markers.itemDoubleClicked.emit(viewer.markers.item(0))
    np.testing.assert_allclose(viewer.charts.visible(), (.9, 1.1))


def test_export_menu_has_two_actions(viewer):
    assert [a.text() for a in viewer.export_b.menu().actions()] == ["Visible range to CSV…", "Whole file to CSV…"]


def test_no_range_selection_widgets(viewer, show, iv):
    show(iv)
    assert not [i for plot in viewer.gw.ci.items for i in plot.items if isinstance(i, pg.LinearRegionItem)]
    assert not hasattr(viewer, "sel_b") and not hasattr(viewer, "overview")


def test_export_disabled_without_file(viewer, show, iv):
    assert not viewer.export_b.isEnabled() and not viewer.fit_b.isEnabled()
    show(iv)
    assert viewer.export_b.isEnabled() and viewer.fit_b.isEnabled()
    viewer.release()
    assert not viewer.export_b.isEnabled() and viewer.file is None


# ---------------------------------------------------------------- other files

def test_open_other_external_tdms(viewer, show, tmp_path):
    show(external(tmp_path / "other-file.tdms", "a", "b"))
    assert viewer.title.text() == "other-file" and viewer.status.text() == "External TDMS file"
    assert "1,000 S/s" in viewer.info.text()
    assert [ref.name for _, ref, _ in viewer.plots] == ["a"] and viewer.charts.strip not in viewer.gw.ci.items
    item(viewer, "/ b").setCheckState(Qt.Checked)
    wait(lambda: not viewer.busy)
    assert [ref.name for _, ref, _ in viewer.plots] == ["a", "b"] and viewer.plots[1][2].yData.min() == 1000
    item(viewer, "/ a").setCheckState(Qt.Unchecked)
    wait(lambda: not viewer.busy)
    assert [ref.name for _, ref, _ in viewer.plots] == ["b"] and left(viewer.charts.main).startswith("b")
    item(viewer, "/ b").setCheckState(Qt.Unchecked)         # something stays in the main plot
    assert item(viewer, "/ b").checkState() == Qt.Checked and len(viewer.plots) == 1


def test_simulated_badge(viewer, show, tmp_path):
    show(flat(tmp_path / "a.tdms", .2))
    assert viewer.simulated.isVisible()
    show(flat(tmp_path / "b.tdms", .2, simulated=False))
    assert not viewer.simulated.isVisible()


def test_title_uses_files_own_conditions(viewer, show, tmp_path):
    folder = tmp_path / "Pipette-09__Other"
    conditions = dict(peptide=dict(type="Melittin", concentration="2", unit="µM"), lipid=dict(type="DOPC"),
                      electrolyte=dict(concentration="1 M", composition="KCl"), amplifier=dict(alpha="0.1"))
    show(flat(folder / "0001-Detection-001.tdms", 8., label="+100 mV", pipette=3, conditions=conditions))
    assert viewer.title.text() == "P03 · Detection · +100 mV"
    assert viewer.info.text().startswith("Melittin 2 µM · DOPC · 1 M KCl · α 0.1 · 8.0 s · ")


def test_incomplete_file_shows_reason_and_available_data(viewer, show, tmp_path):
    show(flat(tmp_path / "a.tdms", .5, file_status="completed_with_issues", integrity="incomplete", issues="DAQ fault"))
    assert viewer.status.text() == "▲ incomplete" and viewer.status.toolTip() == "DAQ fault" \
        and viewer.status.property("state") == "rec"
    assert viewer.plots[0][2].xData.size > 1


def test_unreadable_file_shows_inline_error_no_dialog(viewer, show, tmp_path, iv, caplog):
    bad = tmp_path / "bad.tdms"
    bad.write_bytes(b"not a tdms file" * 4)
    show(bad)                                               # the suite fails on any unexpected message box
    assert viewer.empty.isVisible() and viewer.empty.text().startswith("Cannot read this file: ")
    assert "bad.tdms" in caplog.text and not viewer.export_b.isEnabled()
    show(iv)
    assert viewer.charts.isVisible() and viewer.plots


def test_open_other_reports_an_unreadable_file(viewer, show, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: shown.append(text))
    bad = tmp_path / "bad.tdms"
    bad.write_bytes(b"not a tdms file" * 4)
    show(bad, dialog=True)
    assert len(shown) == 1 and "bad.tdms" in shown[0] and viewer.empty.isVisible()


def test_failed_zoom_read_keeps_the_traces(viewer, show, iv):
    show(iv)
    iv.rename(iv.with_name("moved.tdms"))
    viewer.charts.main.setXRange(.5, .6, padding=0)
    wait(lambda: not viewer.busy)
    assert viewer.charts.isVisible() and viewer.plots and "Cannot read this file" in viewer.charts.notice.text


def test_empty_file(viewer, show, tmp_path):
    path = tmp_path / "none.tdms"
    with TdmsWriter(str(path)) as writer:
        writer.write_segment([ChannelObject("Raw", "Current", np.empty(0))])
    show(path)
    assert viewer.empty.text() == "No samples in this file"


def test_truncated_file_still_opens(viewer, show, tmp_path):
    """A file being written ends anywhere, also inside a segment."""
    path = write_recording(tmp_path / "a.tdms", *detection(seconds=1.), chunk=10_000)
    whole = path.read_bytes()
    for size in (len(whole) - 12_345, len(whole) * 2 // 3):
        path.write_bytes(whole[:size])
        show(path)
        assert viewer.plots and viewer.plots[0][2].xData.size > 1, viewer.empty.text()


def test_narrow_viewer_stacks_iv_and_details(viewer, show, iv):
    show(iv)
    assert viewer.charts.orientation() == viewer.split.orientation() == Qt.Horizontal
    viewer.resize(700, 700)
    QApplication.processEvents()
    assert viewer.charts.orientation() == viewer.split.orientation() == Qt.Vertical


def test_details_leave_room_for_the_traces_in_a_narrow_window(viewer, show, iv):
    """At 1024x700 the viewer is about 700x650."""
    show(iv)
    viewer.resize(700, 650)
    QApplication.processEvents()
    assert viewer.charts.iv.isVisible()
    viewer.details_b.click()
    QApplication.processEvents()
    assert viewer.details.isVisible() and not viewer.charts.iv.isVisible()
    assert viewer.charts.main.vb.height() >= 120
    show(iv)                                    # drawing a file does not bring the I–V plot back
    assert not viewer.charts.iv.isVisible()
    viewer.resize(1200, 700)                    # wide: everything fits side by side
    QApplication.processEvents()
    assert viewer.charts.iv.isVisible() and viewer.details.isVisible()
    viewer.resize(700, 650)
    viewer.details_b.click()
    QApplication.processEvents()
    assert viewer.charts.iv.isVisible()


def test_note_box_disabled_without_file(viewer):
    assert not viewer.note.isEnabled()


# ---------------------------------------------------------------- faults and late data

def cut(path, share):
    data = path.read_bytes()
    path.write_bytes(data[:int(len(data) * share)])
    return path


def recorded_apart(path, command=0., measured=-80., seconds=2.):
    """The electrode did not follow the command."""
    n = int(RATE * seconds)
    return write_recording(path, np.full(n, command), np.full(n, 50.), measured=np.full(n, measured))


@pytest.mark.parametrize("how", ["header", "details"])
def test_measured_voltage_that_arrives_late_is_in_view(viewer, show, tmp_path, how):
    show(recorded_apart(tmp_path / "a.tdms"))
    if how == "header":
        viewer.measured.setChecked(True)
    else:
        item(viewer, "Raw / Voltage").setCheckState(Qt.Checked)
    wait(lambda: not viewer.busy)
    low, high = viewer.charts.strip.viewRange()[1]
    assert low < -80 and high > 0


def test_measured_voltage_ticked_while_zoomed_is_in_view(viewer, show, tmp_path):
    show(recorded_apart(tmp_path / "a.tdms"))
    viewer.charts.main.setXRange(.5, .6, padding=0)
    wait(lambda: not viewer.busy)
    viewer.measured.setChecked(True)
    wait(lambda: not viewer.busy)
    low, high = viewer.charts.strip.viewRange()[1]
    assert low < -80 and high > 0


def test_long_issues_do_not_widen_the_header(viewer, show, tmp_path):
    issues = "Write error: the disk is full and the last block of the recording was not stored; " * 4
    viewer.resize(700, 650)
    show(flat(tmp_path / "ok.tdms", .5, label="+100 mV"))
    smallest = viewer.minimumSizeHint().width()
    show(flat(tmp_path / "a.tdms", .5, label="+100 mV", file_status="completed_with_issues", integrity="data_lost",
              issues=issues))
    assert viewer.status.text() == "▲ data lost" and issues.strip() in viewer.status.toolTip()
    assert viewer.title.width() >= viewer.title.fontMetrics().horizontalAdvance(viewer.title.text())
    assert viewer.minimumSizeHint().width() <= smallest + 100


@pytest.mark.parametrize("dialog", [False, True])
@pytest.mark.parametrize("kind", ["zero", "header"])
def test_file_without_samples_is_not_called_unreadable(viewer, show, tmp_path, kind, dialog):
    path = flat(tmp_path / "a.tdms", 0. if kind == "zero" else 1.)
    if kind == "header":                                    # cut before the first sampled segment
        path.write_bytes(path.read_bytes()[:path.read_bytes().index(b"TDSm", 4)])
    show(path, dialog=dialog)                               # any message box fails the suite
    assert viewer.empty.isVisible() and viewer.empty.text() == "No samples in this file"
    assert viewer.status.text() == "▲ no samples" and not viewer.export_b.isEnabled()


def test_truncated_file_is_marked_incomplete(viewer, show, tmp_path):
    show(cut(flat(tmp_path / "a.tdms", 1.), .5))
    assert viewer.status.text() == "▲ incomplete"
    assert "Voltage 50,000" in viewer.status.toolTip() and "Voltage Command 0" in viewer.status.toolTip()
    assert "(header 50,000)" in viewer.status.toolTip()
    seconds = viewer.view.current.length / RATE
    assert seconds < .6 and f"{seconds:.1f} s" in viewer.info.text() and "1.0 s" not in viewer.info.text()


@pytest.mark.parametrize("content", [b"not a tdms file" * 4, b"nope", b""])
def test_other_file_type_has_a_plain_reason(viewer, show, tmp_path, monkeypatch, caplog, content):
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: shown.append(text))
    bad = tmp_path / "bad.tdms"
    bad.write_bytes(content)
    show(bad, dialog=True)
    assert viewer.empty.text() == "Cannot read this file: Not a TDMS file"
    assert viewer.status.text() == "▲ unreadable"
    assert "File should either start with" in viewer.status.toolTip() and "File should either start" in caplog.text
    assert shown == ["Could not open bad.tdms: Not a TDMS file"]


def test_readout_is_not_cut_while_exporting_in_a_narrow_window(viewer, show, iv):
    show(iv)
    viewer.resize(700, 650)
    viewer.export_text.setText("Exporting 0000… 100%")
    viewer.export_b.hide()
    viewer.export_running.show()
    QApplication.processEvents()
    viewer.readout.setText("15.0000 s&nbsp;&nbsp;<b>−141.1…−159.1 pA</b>&nbsp;&nbsp;−100 mV")
    assert viewer.readout.width() >= viewer.readout.sizeHint().width()
    viewer.resize(1200, 700)
    QApplication.processEvents()
    assert abs(viewer.export_running.geometry().center().y() - viewer.details_b.geometry().center().y()) <= 2
