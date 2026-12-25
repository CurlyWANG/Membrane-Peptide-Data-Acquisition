"""Samples on screen keep the gain they were acquired with.

The simulated membrane current does not depend on the amplifier gain. With a constant command the
current on screen must therefore stay level across a gain change. Converting the earlier samples
with the new gain moves them by the ratio of the two gains, here a factor of 10 or more.
"""
import re
import time

import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

RATE = 20_000
LEVEL = 50.0            # mV, about 47.6 pA through the simulated membrane
SPREAD = 10.0           # pA, more than the peaks of 1.2 pA RMS noise


class Rig:
    def __init__(self, window, hold):
        self.w, self.ws, self.hold = window, window.ws, hold

    def run(self, seconds):
        target = self.ws.sample_index + round(seconds * RATE)
        end = time.time() + 20
        while self.ws.acquisition.ring.end < target:
            QApplication.processEvents()
            self.ws.poll()
            assert not self.ws.last_error and time.time() < end
            time.sleep(.005)

    def start(self, level=LEVEL):
        self.w.toggle_monitoring(True)
        self.run(.1)
        self.ws.arm_output(True)
        end = time.time() + 10
        while self.ws.output.safety_pending:
            self.run(.02)
            assert time.time() < end
        self.command(level)

    def command(self, level):
        self.ws.set_output("ao_cmd", level)
        end = time.time() + 10
        while self.ws.output_value("ao_cmd") != pytest.approx(level):
            self.run(.02)
            assert time.time() < end
        self.run(.05)

    def choose(self, name, value):
        """Pick a value in the amplifier strip, as the operator does."""
        box = self.w.quick_amp[name]
        index = box.findData(value)
        assert index >= 0
        box.setCurrentIndex(index)
        box.activated.emit(index)

    def gain(self, alpha):
        """Change the gain between two samples. Returns the first sample at the new gain."""
        with self.hold(self.ws.acquisition) as sample:
            self.choose("alpha", alpha)
        return sample

    def curve(self):
        return next(curve for _, _, c, curve in self.w.plots.curves if c.role == "Current")

    def view(self, first, last):
        """Show samples [first, last) in History and return the current trace on screen."""
        plots = self.w.plots
        plots.hist_b.setChecked(True)
        plots.plots[0].setXRange((first - .5) / RATE, (last - .5) / RATE, padding=0)
        plots.auto_scale()          # Fit Y also reloads the view
        QTest.qWait(150)
        x, y = self.curve().getData()
        return x, y

    def raw(self, first, last):
        start, data = self.ws.acquisition.ring.get(first, last)
        assert start == first and data.shape[1] == last - first
        return data[[c.id for c in self.ws.profile.inputs()].index("ai_im")]

    def exact(self, first, last):
        """The trace over [first, last), checked to show every sample and nothing decimated."""
        x, y = self.view(first, last)
        rows = np.round(x * RATE).astype(int)
        keep = (rows >= first) & (rows < last)
        np.testing.assert_array_equal(rows[keep], np.arange(first, last))
        return y[keep]

    def cursors(self, a, b):
        plots = self.w.plots
        if not plots.cursors_on:
            plots.cursor_b.setChecked(True)
        for _, line in plots.cursor_lines[:]:
            line.setValue((a if line.cursor_index == 0 else b) / RATE)
        return plots.cursor_label.text()


@pytest.fixture
def rig(tmp_path, pausable_sim_clock):
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.hardware.simulated_daq import SimModel
    from lda.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    profile = default_profile()
    profile.sample_rate = RATE
    ws = Workstation(profile, data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    ws.sim_model = SimModel(pores=False)
    w = MainWindow(ws, QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    w.show()
    w.ui_timer.stop()
    app.processEvents()
    w.resize(1536, 824)
    app.processEvents()
    yield Rig(w, pausable_sim_clock)
    ws.shutdown()
    ws.poll()
    w.close()
    w.deleteLater()             # leftover windows slow down every later one
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()


def number(text):
    return float(re.search(r"[-−]?\d+(\.\d+)?", text)[0].replace("−", "-"))


def ohms(text):
    return number(text) * {"MΩ": 1e6, "GΩ": 1e9}[text[-2:]]


def assert_level(y, spread=SPREAD):
    assert len(y) and np.abs(np.asarray(y) - LEVEL / 1.05).max() < spread


# ---------------------------------------------------------------- every reading of live samples

def test_main_trace_stays_level_across_a_gain_change(rig):
    rig.start()
    rig.run(.1)
    at = rig.gain(10.0)
    rig.run(.1)
    assert_level(rig.exact(at - 500, at + 500))


def test_cursors_on_both_sides_agree_and_earlier_readings_do_not_change(rig):
    rig.start()
    rig.run(.2)
    a = rig.ws.sample_index - 1500
    rig.view(a - 200, a + 800)
    before = rig.cursors(a, a + 501)
    assert "ΔI" in before
    at = rig.gain(10.0)
    rig.run(.1)
    rig.view(a - 200, a + 800)
    assert rig.cursors(a, a + 501) == before
    rig.view(at - 500, at + 500)
    text = rig.cursors(at - 300, at + 300)
    assert abs(number(text.split("ΔI")[1])) < SPREAD


def test_measured_values_do_not_jump_after_a_gain_change(rig):
    rig.start()
    rig.run(.3)
    rows = rig.w.measure.rows
    rig.w.measure.update_values()
    noise = number(rows["n"].text())
    rig.gain(10.0)                                  # the averaging window is all at the old gain
    assert number(rows["i"].text()) == pytest.approx(LEVEL / 1.05, abs=1)
    assert number(rows["n"].text()) < 2 * noise
    rig.run(.08)                                    # part old gain, part new
    rig.w.measure.update_values()
    assert number(rows["i"].text()) == pytest.approx(LEVEL / 1.05, abs=1)
    assert number(rows["n"].text()) < 2 * noise


def test_resistance_does_not_change_with_the_gain(rig):
    rig.start(level=10.0)
    rig.run(.2)
    rig.command(LEVEL)
    rig.run(.15)
    r = rig.w.measure.rows["r"]
    rig.w.measure.update_values()
    before = r.text()
    assert ohms(before) == pytest.approx(1.05e9, rel=.05)
    rig.gain(10.0)                                  # baseline before the step is at the old gain
    rig.run(.25)
    rig.w.measure.update_values()
    assert ohms(r.text()) == pytest.approx(ohms(before), rel=.05)


def test_statistics_table_does_not_mix_gains(rig):
    rig.start()
    rig.run(1.1)
    table = rig.w.measure.table
    row = [c.id for c in rig.ws.profile.inputs()].index("ai_im")

    def stats():
        rig.w.measure.update_values()
        return [number(table.item(row, k).text()) for k in (1, 2, 3)]

    mean, std, peak = stats()
    rig.gain(10.0)
    rig.run(.3)
    after = stats()
    assert after[0] == pytest.approx(mean, abs=1)
    assert after[1] < 2 * std
    assert after[2] < 2 * peak


def test_spectrum_has_no_step_from_a_gain_change(rig):
    rig.start()
    rig.run(2.1)
    psd = rig.w.psd_tab
    psd.channel.setCurrentIndex([c.id for c in rig.ws.profile.inputs()].index("ai_im"))

    def low():
        psd.refresh()
        freq, power = psd.curve.getData()           # log10 of both
        return np.median(power[freq < 2])

    before = low()
    rig.gain(10.0)
    rig.run(.6)
    assert abs(low() - before) < 1                  # within one decade


def test_microscope_trace_stays_level_across_a_gain_change(rig):
    rig.start()
    first = rig.ws.sample_index
    rig.run(.3)
    rig.gain(10.0)
    rig.run(.3)
    rig.w.open_microscope()
    QApplication.processEvents()
    view = rig.w.large_view
    end = rig.ws.acquisition.ring.end
    view.plot()
    x, y = view.curve.getData()
    keep = x > (first - end) / RATE + .02
    assert keep.sum() > 20
    assert_level(y[keep])


# ---------------------------------------------------------------- edges

def test_three_gain_changes_in_one_view(rig):
    rig.start()
    alphas, cuts = [1.0, 10.0, 1.0, 100.0], []
    rig.run(.05)
    for alpha in alphas[1:]:
        cuts.append(rig.gain(alpha))
        rig.run(.02)
    assert_level(rig.view(cuts[0] - 300, cuts[-1] + 300)[1])
    for at, old, new in zip(cuts, alphas, alphas[1:]):
        raw = rig.raw(at - 200, at + 200)
        expected = np.r_[raw[:200] * (1000 / old), raw[200:] * (1000 / new)]
        np.testing.assert_array_equal(rig.exact(at - 200, at + 200), expected)


def test_view_after_the_change_uses_the_current_gain_exactly(rig):
    rig.start()
    at = rig.gain(10.0)
    rig.run(.1)
    np.testing.assert_array_equal(rig.exact(at, at + 1000), rig.raw(at, at + 1000) * 100)


def test_many_changes_that_have_left_the_buffer(rig):
    rig.ws.profile.ring_seconds = 1.0
    rig.start()
    for k in range(6):
        rig.gain((10.0, 1.0)[k % 2])
        rig.run(.02)
    rig.run(1.1)                                    # the buffer now holds one gain only
    at = rig.gain(10.0)
    rig.run(.05)
    assert rig.ws.acquisition.ring.start > RATE // 4
    first = at - 500
    raw = rig.raw(first, at + 500)
    np.testing.assert_array_equal(rig.exact(first, at + 500), np.r_[raw[:500] * 1000, raw[500:] * 100])


def test_gain_change_after_stop_leaves_the_screen_unchanged(rig):
    rig.start()
    rig.run(.3)
    rig.w.measure.update_values()
    rig.w.toggle_monitoring(False)
    rig.w._update_ui()
    last = rig.ws.acquisition.ring.end - 200
    rows = rig.w.measure.rows

    def screen():
        x, y = rig.view(last - 1000, last)
        cursors = rig.cursors(last - 900, last - 100)
        rig.w.psd_tab.refresh()                     # shows nothing while stopped, today as before
        return x, y, cursors, rig.w.psd_tab.curve.getData(), {k: v.text() for k, v in rows.items()}

    x, y, cursors, spectrum, values = screen()
    rig.choose("alpha", 10.0)
    x2, y2, cursors2, spectrum2, values2 = screen()
    np.testing.assert_array_equal(x2, x)
    np.testing.assert_array_equal(y2, y)
    assert cursors2 == cursors and values2 == values
    assert spectrum == spectrum2 == (None, None)


def test_restart_begins_with_the_current_gain_only(rig):
    rig.start()
    rig.gain(10.0)
    rig.run(.05)
    rig.w.toggle_monitoring(False)
    rig.choose("alpha", 100.0)
    rig.start()
    y = rig.exact(0, 1000)
    np.testing.assert_array_equal(y, rig.raw(0, 1000) * 10)
    last = rig.ws.acquisition.ring.end
    assert_level(rig.exact(last - 500, last))


def test_filter_changes_do_not_touch_the_values(rig):
    rig.start()
    first = rig.ws.sample_index
    rig.run(.05)
    y = rig.exact(first, first + 500)
    for k in range(100):
        rig.choose("filter_khz", (2.0, 5.0)[k % 2])
    np.testing.assert_array_equal(rig.exact(first, first + 500), y)
    np.testing.assert_array_equal(y, rig.raw(first, first + 500) * 1000)


def test_screen_and_exported_file_agree_across_a_gain_change(rig, tmp_path):
    from lda.storage.tdms_reader import RecordingFile
    rig.start()
    rig.w.toggle_recording(True)
    rig.run(.1)
    at = rig.gain(10.0)
    rig.run(.1)
    rig.w.toggle_recording(False)
    end = time.time() + 10
    while not rig.ws.recording.idle:
        rig.run(.02)
        assert time.time() < end
    with RecordingFile(rig.ws.recording.last_session.path) as rec:
        ref = next(r for r in rec.channels if r.props.get("channel_id") == "ai_im")
        rec.export_csv(tmp_path / "out.csv", [ref], 0, ref.length)
    seconds, current = np.loadtxt(tmp_path / "out.csv", delimiter=",", skiprows=1).T
    first = round(seconds[0] * RATE)
    assert first < at - 500 and first + len(current) > at + 500
    y = rig.exact(at - 500, at + 500)
    np.testing.assert_allclose(y, current[at - 500 - first:at + 500 - first], rtol=1e-6, atol=1e-6)


def test_hardware_dialog_applies_its_profile_to_the_whole_trace(rig, monkeypatch):
    """Confirmed behaviour (U1): Apply redraws everything with the new profile."""
    from lda.ui.dialogs.hardware_dialog import HardwareDialog
    rig.start()
    rig.run(.05)
    at = rig.gain(10.0)
    rig.run(.05)
    rig.w.toggle_monitoring(False)

    def apply(dialog):
        next(b for b in dialog.findChildren(QPushButton) if b.text() == "Apply").click()
        return dialog.result()

    monkeypatch.setattr(HardwareDialog, "exec", apply)
    rig.w.configure_hardware()
    np.testing.assert_array_equal(rig.exact(at - 500, at + 500), rig.raw(at - 500, at + 500) * 100)
