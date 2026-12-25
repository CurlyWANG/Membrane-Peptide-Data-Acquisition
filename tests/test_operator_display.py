"""What the operator reads on screen: names, live and last values, faults and unapplied settings."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from lda.ui.widgets.common import file_label


def settle():
    for _ in range(8):
        QApplication.processEvents()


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
    settle()
    yield w
    ws.shutdown()
    ws.poll()
    w.close()
    settle()


# ---------------------------------------------------------------- names and wording

@pytest.mark.parametrize(("name", "shown"), [
    ("0000-IV-000.tdms", "0000-IV-000"), ("0000-IV-000-SIM.tdms", "0000-IV-000-SIM"), ("A.TDMS", "A"),
    ("0000-IV-000", "0000-IV-000"), ("a.tdms-copy", "a.tdms-copy"), ("a.tdms.tdms", "a.tdms"), ("", "")])
def test_file_label_drops_only_the_last_extension(name, shown):
    assert file_label(name) == shown


def test_recording_names_have_no_extension_on_screen_only(window):
    w, ws = window, window.ws
    w._update_ui()
    assert w.record_b.toolTip() == "0000-IV-000-SIM" == w.record_tile.toolTip()
    assert w.quick.iv.next_file.toolTip() == "0000-IV-000-SIM"
    assert w.recording_tab.status.text().endswith("Next file: 0000-IV-000-SIM")

    w.toggle_monitoring(True)
    w.toggle_recording(True)
    w._update_ui()
    w.session.sync_note()
    assert w.record_b.toolTip() == "0000-IV-000-SIM"
    assert "Recording 0000-IV-000-SIM\n" in w.recording_tab.status.text()
    assert w.session.file_note.placeholderText() == "Recording · 0000-IV-000-SIM"
    path = ws.recording.active.path
    assert path.name == "0000-IV-000-SIM.tdms", "the file keeps its extension"
    w.toggle_recording(False)
    w._update_ui()
    assert "Last file: 0000-IV-000-SIM (" in w.recording_tab.status.text()
    assert path.is_file()


def test_file_lists_drop_the_extension_but_keep_the_path(window):
    from types import SimpleNamespace
    folder = window.ws.experiment.folder()
    row = SimpleNamespace(path=folder / "0001-IV-001.tdms", trial=1, label="", duration=1.0, size=1e6, clock="10:00",
                          note="")
    window.navigate("data")
    root = window.ws.experiment.report_root()
    window._show_recording_files((folder, root, {root: "Exp"}, {folder: [row]}))
    cell = window.recording_tab.files.item(0, 0)
    assert cell.text() == "0001-IV-001" and cell.data(Qt.UserRole) == str(row.path)
    row = SimpleNamespace(**{**vars(row), "size": 2e6})      # a refreshed row keeps its tooltips
    window._show_recording_files((folder, root, {root: "Exp"}, {folder: [row]}))
    tips = [window.recording_tab.files.item(0, column).toolTip() for column in (0, 4)]
    assert tips == [str(row.path), "2.0 MB"]
    item = window.data_files.item(1)
    assert item.text().startswith("0001-IV-001\n") and item.toolTip().splitlines() == [str(row.path), "2.0 MB"]
    window.data_filter.setText("0001-IV-001.tdms")     # pasted from the file manager
    assert not item.isHidden()
    window.data_filter.setText("0002")
    assert item.isHidden()


@pytest.mark.parametrize(("text", "found"), [
    ("", True), ("0001-IV-001.tdms", True), ("0001-IV-001.TDMS", True), (".tdms", False), (".TDMS", False)])
def test_data_filter_ignores_the_extension_only_after_a_name(window, text, found):
    from types import SimpleNamespace
    folder = window.ws.experiment.folder()
    row = SimpleNamespace(path=folder / "0001-IV-001.tdms", trial=1, label="", duration=1.0, size=1e6, clock="10:00",
                          note="")
    window.navigate("data")
    root = window.ws.experiment.report_root()
    window._show_recording_files((folder, root, {root: "Exp"}, {folder: [row]}))
    window.data_filter.setText(text)
    assert [window.data_files.item(i).isHidden() for i in range(2)] == [not found] * 2   # group header and file


def test_viewer_title_drops_the_extension_but_keeps_the_path(window, tmp_path):
    from nptdms import ChannelObject, TdmsWriter
    path = tmp_path / "0001-IV-001.tdms"
    with TdmsWriter(str(path)) as writer:
        writer.write_segment([ChannelObject("Raw", "Current", [0.0, 1.0, 2.0], {"wf_increment": .001})])
    window.viewer.open(path)
    assert window.viewer.title.text() == "0001-IV-001"
    assert window.viewer.title.toolTip() == str(path)


def test_step_panel_counts_trials(window):
    step = window.quick.step
    assert step.run_b.text() == "Run Trial"
    n = len(window.ws.sweep.values)
    value = window.ws.sweep.current_value
    assert step.status.text() == f"Trial 1 / {n} · {value:g} mV"
    window.ws.sweep.completed.add(0)
    step.update_trial()
    assert step.status.text() == f"Trial 1 / {n} · {value:g} mV · done"
    step.mode.setCurrentIndex(1)
    assert step.run_b.text() == "Run All"


# ---------------------------------------------------------------- live and last readings

READINGS = ("v", "i", "g", "r", "n")


def monitor(w, seconds=0.5):
    """Run the simulated DAQ until the readings are filled."""
    import time
    w.toggle_monitoring(True)
    end = time.monotonic() + 10
    while time.monotonic() < end:
        QApplication.processEvents()
        w.ws.poll()
        w._update_ui()
        if w.ws.acquisition.ring.end > seconds * w.ws.profile.sample_rate and w.measure.rows["i"].text() != "—":
            return
        time.sleep(0.01)
    raise AssertionError("no simulated readings")


def fail_acquisition(w, monkeypatch):
    """Stop the simulated DAQ with a device error and deliver the event to the window."""
    import time
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: None)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: None)
    w.ws.acquisition.backend.inject_error()
    end = time.monotonic() + 10
    while w.ws.monitoring and time.monotonic() < end:
        w.ws.poll()
        QApplication.processEvents()
        time.sleep(0.01)
    assert not w.ws.monitoring
    w._update_ui()
    settle()


def ink(label):
    return label.palette().color(label.foregroundRole()).name()


def colors(w):
    return {key: ink(row) for key, row in w.measure.rows.items()}


def shown(w):
    return {key: w.measure.rows[key].text() for key in READINGS}


def test_readings_before_any_monitoring_are_not_marked_as_old(window):
    window._update_ui()
    assert window.measure.panel.title.text() == "Measured Values"
    assert window.theme["muted"] not in colors(window).values()


def test_stopped_readings_are_grey_last_values_until_monitoring_restarts(window):
    w = window
    monitor(w)
    live, text = colors(w), shown(w)
    assert w.measure.panel.title.text() == "Measured Values"
    assert live["v"] == w.measure.vm.color.lower() and live["i"] == w.measure.cur.color.lower()
    w.toggle_monitoring(False)
    w._update_ui()
    assert w.measure.panel.title.text() == "Last values"
    assert text["i"] != "—" and shown(w)["i"] != "—"
    stopped = colors(w)
    assert {stopped[key] for key in READINGS} == {w.theme["muted"].lower()}
    assert all(stopped[key] == live[key] for key in ("Motor Z", "Piezo Z")), "stage readings stay live"
    w.toggle_monitoring(True)
    w._update_ui()
    assert w.measure.panel.title.text() == "Measured Values" and colors(w) == live


def test_fault_is_named_beside_the_last_values(window, monkeypatch):
    monitor(window)
    title, width = window.measure.panel.title, window.measure.width()
    fail_acquisition(window, monkeypatch)
    assert window.measure.width() == width
    assert title.text() == "Last values · DAQ fault"
    assert title.sizeHint().width() <= title.width()
    assert ink(window.measure.rows["i"]) == window.theme["muted"].lower()


def test_new_hardware_profile_starts_without_last_values(window):
    monitor(window)
    window.toggle_monitoring(False)
    window._update_ui()
    window.measure.configure(window.ws.profile)
    window._update_ui()
    assert window.measure.panel.title.text() == "Measured Values"
    assert ink(window.measure.rows["v"]) == window.measure.vm.color.lower()
    assert ink(window.measure.rows["n"]) != window.theme["muted"].lower()


# ---------------------------------------------------------------- saturated input (set by the tests, not real)

def set_saturated(w, *names):
    w.ws.acquisition.stats["saturated"] = set(names)
    w._update_ui()


def test_simulated_saturation_hides_the_values_derived_from_current(window):
    w = window
    monitor(w)
    tip = "Not available while the current input is saturated"
    before = {key: w.measure.rows[key].toolTip() for key in "gn"}
    set_saturated(w, w.measure.cur.name)
    now = shown(w)
    assert now["i"] == "Saturated" and ink(w.measure.rows["i"]) == w.theme["rec"].lower()
    assert [now[key] for key in "grn"] == ["—"] * 3
    assert all(w.measure.rows[key].toolTip() == tip for key in "grn")
    assert now["v"].endswith(" mV")

    set_saturated(w)
    now = shown(w)
    assert now["i"].endswith(" pA") and ink(w.measure.rows["i"]) == w.measure.cur.color.lower()
    assert now["n"] != "—" and now["g"] != "—"
    assert {key: w.measure.rows[key].toolTip() for key in "gn"} == before
    assert w.measure.rows["r"].toolTip() != tip


def test_simulated_voltage_saturation_leaves_the_readings(window):
    monitor(window)
    set_saturated(window, window.measure.vm.name)
    assert "—" not in (shown(window)["i"], shown(window)["n"], shown(window)["g"])
    assert window.saturation_label.text() == f"● Input saturated: {window.measure.vm.name}"


def test_saturation_notice_does_not_cover_the_status_bar(window):
    w = window
    monitor(w)
    assert w.saturation_label.isHidden()
    w.ws.bus.publish("acquisition.saturation", [w.measure.cur.name])
    set_saturated(w, w.measure.cur.name, w.measure.vm.name)
    settle()
    assert w.saturation_label.isVisible()
    names = ", ".join(sorted((w.measure.cur.name, w.measure.vm.name)))
    assert w.saturation_label.text() == f"● Input saturated: {names}"
    assert w.statusBar().currentMessage() == ""
    assert w.st["hw"].isVisible()
    set_saturated(w)
    assert w.saturation_label.isHidden()


def test_stopping_while_saturated_keeps_the_word_in_grey(window):
    w = window
    monitor(w)
    set_saturated(w, w.measure.cur.name)
    w.toggle_monitoring(False)
    w._update_ui()
    assert shown(w)["i"] == "Saturated" and ink(w.measure.rows["i"]) == w.theme["muted"].lower()
    assert w.saturation_label.isHidden()


# ---------------------------------------------------------------- DAQ fault

SAFE_WRITTEN = "The static safe output write was accepted by the driver."
SAFE_UNKNOWN = "Could not confirm that outputs returned to safe values. Check the hardware."


@pytest.fixture
def fault_boxes(monkeypatch):
    """Record the fault dialogs instead of waiting for a click."""
    from PySide6.QtWidgets import QMessageBox
    boxes, titles = [], []
    # macOS drops message box titles, so read the title the program asked for.
    monkeypatch.setattr(QMessageBox, "setWindowTitle", lambda box, title: titles.append(title))

    def record(box):
        boxes.append({"title": titles[-1], "text": box.text(), "icon": box.icon(),
                      "buttons": [b.text().replace("&", "") for b in box.buttons()],
                      "default": box.defaultButton().text().replace("&", ""),
                      "escape": box.escapeButton().text().replace("&", "")})
        return QMessageBox.Ok
    monkeypatch.setattr(QMessageBox, "exec", record)
    return boxes


def inject_fault(w):
    import time
    w.ws.acquisition.backend.inject_error("Device not responding")
    end = time.monotonic() + 10
    while (w.ws.monitoring or w.ws.acquisition.worker_alive) and time.monotonic() < end:
        w.ws.poll()
        QApplication.processEvents()
        time.sleep(0.01)
    w.ws.poll()
    settle()
    w._update_ui()


def test_fault_dialog_names_the_file_being_recorded(window, fault_boxes):
    from PySide6.QtWidgets import QMessageBox
    w = window
    monitor(w)
    w.toggle_recording(True)
    name = w.ws.recording.active.path.name
    inject_fault(w)
    box, = fault_boxes
    assert box["title"] == "DAQ fault" and box["icon"] == QMessageBox.Critical
    assert box["text"] == f"Acquisition stopped: Device not responding\n\nAffected file: {name}\n{SAFE_WRITTEN}"
    assert name.endswith(".tdms")
    assert sorted(box["buttons"]) == ["OK", "Open log"] and box["default"] == box["escape"] == "OK"
    assert any(e["type"] == "Hardware error" for e in w.ws.experiment.events), "the logged event type is shared data format"


def test_fault_without_a_recording_names_no_file(window, fault_boxes):
    w = window
    monitor(w)
    w.toggle_recording(True)
    w.toggle_recording(False)
    assert w.ws.recording.last_session is not None
    inject_fault(w)
    assert fault_boxes[0]["text"] == f"Acquisition stopped: Device not responding\n\n{SAFE_WRITTEN}"


def test_restarted_monitoring_forgets_the_affected_file(window, fault_boxes):
    w = window
    monitor(w)
    w.toggle_recording(True)
    inject_fault(w)
    monitor(w)
    inject_fault(w)
    assert ["Affected file" in box["text"] for box in fault_boxes] == [True, False]


def test_fault_dialog_warns_when_safe_output_is_not_confirmed(window, fault_boxes):
    window._on_event("acquisition.error", {"message": "Cable <b>", "safe_output": False})
    assert fault_boxes[0]["text"].endswith("\n" + SAFE_UNKNOWN)


@pytest.mark.real_message_prompts
def test_open_log_opens_the_folder_and_leaves_the_dialog_open(window, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox
    from lda import paths
    opened, seen = [], []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))

    def click():
        box = QApplication.activeModalWidget()
        button = {b.text().replace("&", ""): b for b in box.buttons()}
        QTest.mouseClick(button["Open log"], Qt.LeftButton)
        QTest.mouseClick(button["Open log"], Qt.LeftButton)
        seen.append(box.isVisible())
        seen.append(box.textFormat() == Qt.PlainText)
        QTest.keyClick(box, Qt.Key_Escape)
    QTimer.singleShot(50, click)
    window._on_event("acquisition.error", {"message": "Cable <b>x</b>", "safe_output": True})
    assert opened == [str(paths.logs_dir())] * 2 and seen == [True, True]
    assert not [b for b in window.findChildren(QMessageBox) if b.isVisible()]


def test_top_bar_names_the_daq_fault_in_full(window, fault_boxes):
    w = window
    monitor(w)
    inject_fault(w)
    assert "DAQ fault" in w.pill_mon.text() and w.pill_mon.toolTip() == "Device not responding"
    assert w.pill_mon.sizeHint().width() <= w.pill_mon.width()
    monitor(w)
    assert w.pill_mon.text() == "Inputs"


# ---------------------------------------------------------------- Data and Devices page header

def plain(label):
    from PySide6.QtGui import QTextDocumentFragment
    return QTextDocumentFragment.fromHtml(label.text()).toPlainText().replace("\u00a0", " ")


def test_page_status_shows_output_and_next_file(window):
    w = window
    w.navigate("data")
    w._update_ui()
    assert plain(w.page_status) == "Inputs off  ·  Output · AO0  ·  — mV  ·  Next file 0000-IV-000-SIM"
    monitor(w)
    assert plain(w.page_status) == "Monitoring  ·  Output · AO0  ·  0.0 mV  ·  Next file 0000-IV-000-SIM"
    assert w.theme["armed"] not in w.page_status.text()

    w.arm_b.click()
    w.quick.by_key["bias"].set_output(200.0)
    import time
    end = time.monotonic() + 10
    while "200.0" not in w.ao_value.text() and time.monotonic() < end:
        QApplication.processEvents()
        w.ws.poll()
        w._update_ui()
    assert plain(w.page_status) == "Monitoring  ·  AO0 ARMED 200.0 mV  ·  Next file 0000-IV-000-SIM"
    assert f"<span style='color:{w.theme['armed']}; font-weight:600'>AO0 ARMED 200.0 mV</span>" in w.page_status.text()
    assert w.page_status.toolTip() == plain(w.page_status)

    stop = w.page_stop.geometry()
    w.toggle_recording(True)
    w._update_ui()
    settle()
    text = plain(w.page_status)
    assert "  ·  ● Recording 00:0" in text and text.endswith(" 0000-IV-000-SIM")
    assert w.theme["rec"] in w.page_status.text() and ".tdms" not in text
    assert w.page_stop.geometry() == stop


def test_page_status_names_a_fault_and_escapes_the_file_name(window, fault_boxes):
    w = window
    monitor(w)
    inject_fault(w)
    w.navigate("hw")
    w.recording_tab._next_name = "0000-<b>x</b>-000.tdms"
    stop = w.page_stop.geometry()
    w.recording_tab.update_state = lambda: None
    w._update_ui()
    settle()
    assert plain(w.page_status).startswith("● DAQ fault  ·  Output · AO0")
    assert plain(w.page_status).endswith("Next file 0000-<b>x</b>-000")
    assert w.theme["rec"] in w.page_status.text()
    assert w.page_stop.geometry() == stop


# ---------------------------------------------------------------- Manual Bias

def wait_output(w, value):
    import time
    end = time.monotonic() + 10
    while w.ws.output_value("ao_cmd") != value and time.monotonic() < end:
        QApplication.processEvents()
        w.ws.poll()
        time.sleep(0.005)
    w._update_ui()


@pytest.fixture
def bias(window):
    window.navigate("exp")
    monitor(window)
    window.arm_b.click()
    window._update_ui()
    return window.quick.by_key["bias"]


def test_changed_target_is_marked_until_it_is_applied(window, bias):
    hold = window.ws.output.hold_value
    assert not bias.target.property("pending") and bias.output_now.text() == "Output now 0.0 mV"
    bias.target.setValue(50)
    window._update_ui()
    assert bias.target.property("pending") and hold(bias.channel_id) == 0
    assert bias.output_now.text() == "Output now 0.0 mV"
    assert ink_of_field(bias.target) == window.theme["armed"].lower()
    assert bias.target.toolTip().startswith("Not applied. Press Apply or Enter.\nLimits ")
    bias.apply_b.click()
    wait_output(window, 50)
    assert not bias.target.property("pending") and bias.output_now.text() == "Output now 50.0 mV"
    assert ink_of_field(bias.target) != window.theme["armed"].lower()
    assert bias.target.toolTip().startswith("Limits ")


def ink_of_field(field):
    field.ensurePolished()
    return field.lineEdit().palette().color(field.lineEdit().foregroundRole()).name()


def test_preset_marks_the_target_without_changing_the_output(window, bias):
    from PySide6.QtWidgets import QToolButton
    chip = next(b for b in bias.findChildren(QToolButton) if b.text() == "20")
    chip.click()
    assert bias.target.value() == 20 and bias.target.property("pending")
    assert window.ws.output.hold_value(bias.channel_id) == 0


def test_stop_all_leaves_an_unapplied_target(window, bias):
    bias.set_output(50)
    wait_output(window, 50)
    window.stop_all()
    wait_output(window, 0)
    assert bias.target.value() == 50 and bias.target.property("pending")
    assert bias.output_now.text() == "Output now 0.0 mV"


def test_step_starts_from_the_real_output_and_says_so(window, bias):
    bias.set_output(50)
    wait_output(window, 50)
    bias.step.setValue(10)
    bias.target.setValue(100)
    window._update_ui()
    assert bias.inc.toolTip() == "+ Step: 50.0 → 60.0 mV" and bias.dec.toolTip() == "− Step: 50.0 → 40.0 mV"
    bias.inc.click()
    assert bias.target.value() == 60 and window.ws.output.hold_value(bias.channel_id) == 60
    assert not bias.target.property("pending")
    bias.step.setValue(5000)
    assert bias.inc.toolTip() == "+ Step: 60.0 → 5060.0 mV (outside limits)"


def test_disarmed_target_is_marked_too(window):
    panel = window.quick.by_key["bias"]
    panel.target.setValue(20)
    window._update_ui()
    assert panel.target.property("pending") and not panel.apply_b.isEnabled()
    panel.target.setValue(0)
    assert not panel.target.property("pending")


def test_limits_are_in_the_tooltip_and_apply_stays_in_place(window, bias):
    from PySide6.QtWidgets import QLabel
    assert "Limits" in bias.target.toolTip() and "Limits" in bias.output_now.toolTip()
    assert not [x.text() for x in bias.findChildren(QLabel) if "Limits" in x.text()]
    settle()
    apply_b = bias.apply_b
    before = apply_b.geometry()
    assert apply_b.width() >= apply_b.sizeHint().width()
    for value in (-1000, 0, 1000):
        bias.set_output(value)
        wait_output(window, value)
        settle()
        assert bias.output_now.text() == f"Output now {value:.1f} mV"
        assert apply_b.geometry() == before
        assert bias.output_now.sizeHint().width() <= bias.output_now.width()


def test_unapplied_target_does_not_move_the_panel(window, bias):
    settle()
    before = [x.geometry() for x in (bias, bias.target, bias.step, bias.apply_b, bias.dec, bias.inc)]
    bias.target.setValue(50)
    window._update_ui()
    settle()
    assert [x.geometry() for x in (bias, bias.target, bias.step, bias.apply_b, bias.dec, bias.inc)] == before


# ---------------------------------------------------------------- protocol name above Run Protocol

LONG_NAME = "Alamethicin recovery after a long depolarising step, series 12"


def name_protocol(w, name):
    w.builder.protocol.name = name
    w._update_ui()
    settle()


def bar_geometry(w):
    from PySide6.QtCore import QPoint
    parts = (w.input_tile, w.output_tile, w.zero_tile, w.protocol_tile, w.record_tile, w.pill_proto, w.run_b,
             w.record_b, w.stop_b)
    return [(x.mapTo(w, QPoint()), x.size()) for x in parts]


def test_idle_protocol_caption_shows_the_builder_protocol(window):
    w = window
    name_protocol(w, "I-V −200 to +200")
    assert plain(w.pill_proto) == "● I-V −200 to +200" and w.theme["faint"] in w.pill_proto.text()
    assert w.theme["armed"] not in w.pill_proto.text()
    assert w.protocol_tile.toolTip() == f"I-V −200 to +200\n{w.run_b.toolTip()}"
    assert w.run_b.toolTip() == "Run the protocol in the Protocol Builder; the arrow lists saved protocols"

    name_protocol(w, LONG_NAME)
    assert plain(w.pill_proto).startswith("● Alamethicin") and plain(w.pill_proto).endswith("…")
    assert w.pill_proto.sizeHint().width() <= w.pill_proto.width()
    assert w.pill_proto.toolTip() == LONG_NAME and w.protocol_tile.toolTip().startswith(LONG_NAME)

    w.builder.new()
    w._update_ui()
    assert plain(w.pill_proto) == "● Untitled protocol"
    assert w.pill_proto.text().count(w.theme["armed"]) == 2, "dot and name are both amber"
    assert w.run_b.toolTip() == ("Name and save the protocol in the Protocol Builder, "
                                 "or pick a saved protocol from the list")


def test_protocol_name_is_literal_text(window):
    name_protocol(window, "<b>x</b> & y")
    assert plain(window.pill_proto) == "● <b>x</b> & y"


@pytest.mark.parametrize("pixels", [None, 18, 22])
def test_protocol_name_never_moves_the_bar(window, pixels):
    w = window
    if pixels:
        for button in (w.run_b, w.stopp_b):
            button.setStyleSheet(f"font-size: {pixels}px")
    for width in (1024, 1536, 1920):
        w.resize(width, 900)
        name_protocol(w, "IV")
        expected = bar_geometry(w)
        for name in (LONG_NAME, "Untitled protocol"):
            name_protocol(w, name)
            assert bar_geometry(w) == expected
            assert w.pill_proto.sizeHint().width() <= w.pill_proto.width()


def test_unnamed_protocol_opens_the_saved_list_instead_of_running(window, monkeypatch):
    w = window
    opened = []
    monkeypatch.setattr(w.run_b, "showMenu", lambda: opened.append(True))
    w.builder.new()
    monitor(w)
    w.arm_b.click()
    w._update_ui()
    w.run_b.click()
    assert opened == [True] and w.ws.protocols.run is None
    w.builder.run()
    assert w.ws.protocols.run is not None, "the Builder's own run buttons still run it"
    w.ws.stop_protocol()


def test_named_protocol_runs_from_the_bar(window):
    w = window
    monitor(w)
    w.arm_b.click()
    name_protocol(w, "Named")
    w.run_b.click()
    w._update_ui()
    assert w.ws.protocols.run.protocol.name == "Named"
    assert "Protocol: 0." in plain(w.pill_proto) and w.pill_proto.toolTip().endswith(": Named")
    w.ws.stop_protocol()
    import time
    end = time.monotonic() + 10
    while w.ws.protocols.active and time.monotonic() < end:
        w.ws.poll()
        QApplication.processEvents()
    w._update_ui()
    assert plain(w.pill_proto) == "● Named" and w.pill_proto.toolTip() == "Named"


def test_large_window_keeps_the_protocol_state(window):
    w = window
    w._update_ui()
    assert "Protocol: Idle" in w.protocol_status and "Protocol: Idle" not in w.pill_proto.text()
