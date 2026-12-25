"""A recording belongs to one acquisition run; samples of the next run must never enter its file."""
import json
import time

import pytest
from PySide6.QtCore import Qt

from lda.core.workstation import Workstation, WorkstationError
from lda.hardware.config import default_profile
from lda.protocols.models import Protocol, Segment
from lda.reports.experiment import generate_report
from lda.storage import tdms_writer
from lda.storage.tdms_reader import RecordingFile

RATE = 20_000
EMPTY = "Acquisition stopped before the first sample was recorded."


def wait(cond, ws, app=None, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        if app is not None:
            app.processEvents()
        ws.poll()
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met in time")


def station(tmp_path):
    profile = default_profile()
    profile.sample_rate = RATE
    return Workstation(profile, data_root=tmp_path / "data", library_dir=tmp_path / "lib")


@pytest.fixture
def ws(tmp_path, ui_sim_clock):
    w = station(tmp_path)
    yield w
    w.shutdown()


def fault_while_opening(ws, monkeypatch):
    """The DAQ fails while the disk is still creating the next recording file."""
    opened = tdms_writer.TdmsSessionWriter.open

    def slow(writer):
        opened(writer)
        monkeypatch.setattr(tdms_writer.TdmsSessionWriter, "open", opened)
        wait_for_fault(ws)

    monkeypatch.setattr(tdms_writer.TdmsSessionWriter, "open", slow)


def wait_for_fault(ws):
    """Inject the fault and return when the acquisition thread has handled it completely."""
    ws.backend.inject_error()
    end = time.time() + 10
    while ws.acquisition.worker_alive and time.time() < end:
        time.sleep(0.01)
    assert not ws.acquisition.worker_alive


def start_failing_recording(ws, monkeypatch, protocol=False):
    fault_while_opening(ws, monkeypatch)
    with pytest.raises(WorkstationError, match="Acquisition stopped while .* was being created. The file contains no"):
        if protocol:
            ws.run_protocol(Protocol(output_channel="ao_cmd",
                                     segments=[Segment("hold", {"level": 5, "duration": .1})]))
        else:
            ws.start_recording("IV")


def record_next_run(ws):
    ws.start_monitoring()
    wait(lambda: ws.sample_index > RATE // 4, ws)
    ws.start_recording("IV")
    wait(lambda: ws.recording.active.queued_samples > RATE // 2, ws)
    ws.stop_recording()
    wait(lambda: ws.recording.idle, ws)


def files(ws):
    return sorted(ws.experiment.folder().glob("*.tdms"))


def assert_empty_fault_file(path):
    with RecordingFile(path) as rec:
        props = rec.props
        assert not any(c.length for c in rec.channels)
        assert (props["file_status"], props["integrity"]) == ("completed_with_issues", "incomplete")
        assert props["sample_count"] == 0 and props["start_sample"] == props["end_sample"]
        assert props["stop_reason"] == "hardware error" and props["issues"] == EMPTY
        assert props["finalized"] and json.loads(props["gaps_json"]) == []


@pytest.mark.parametrize("protocol", [False, True])
def test_fault_while_the_file_is_created_does_not_leak_into_the_next_run(ws, monkeypatch, protocol):
    ws.start_monitoring()
    ws.arm_output(True)
    wait(lambda: ws.sample_index > RATE // 2, ws)
    start_failing_recording(ws, monkeypatch, protocol)
    assert ws.recording.active is None and not ws.monitoring
    record_next_run(ws)
    empty, good = files(ws)
    assert_empty_fault_file(empty)
    with RecordingFile(good) as rec:
        assert rec.props["integrity"] == "ok" and rec.props["sample_count"] > RATE // 4


def test_fault_before_the_range_is_known_explains_the_empty_file(ws):
    ws.start_monitoring()
    wait(lambda: ws.sample_index > RATE // 4, ws)
    session = ws.recording.create(ws.experiment.claim_file("IV"), "protocol", "protocol", {}, {})
    ws.backend.inject_error()
    wait(lambda: not ws.monitoring and ws.recording.idle, ws)
    assert not ws.recording.begin(session, 0)
    assert_empty_fault_file(session.path)


@pytest.mark.parametrize("protocol", [False, True])
def test_fault_between_the_monitoring_check_and_the_file_creation(ws, monkeypatch, protocol):
    ws.start_monitoring()
    ws.arm_output(True)
    wait(lambda: ws.sample_index > RATE // 2, ws)
    claim = ws.experiment.claim_file

    def claim_then_fault(*args, **kwargs):
        path = claim(*args, **kwargs)
        wait_for_fault(ws)
        return path

    monkeypatch.setattr(ws.experiment, "claim_file", claim_then_fault)
    with pytest.raises(WorkstationError, match="contains no samples"):
        if protocol:
            ws.run_protocol(Protocol(output_channel="ao_cmd",
                                     segments=[Segment("hold", {"level": 5, "duration": .1})]))
        else:
            ws.start_recording("IV")
    assert ws.recording.active is None and not ws.monitoring
    ws.stop_recording()                                  # the operator's Stop must not turn it into a good file
    wait(lambda: ws.recording.idle, ws)
    monkeypatch.setattr(ws.experiment, "claim_file", claim)
    record_next_run(ws)                                  # the refusal ends with the next monitoring start
    empty, good = files(ws)
    assert_empty_fault_file(empty)
    with RecordingFile(good) as rec:
        assert rec.props["integrity"] == "ok" and rec.props["sample_count"] > RATE // 4


@pytest.mark.parametrize("length", [None, RATE])
def test_fault_after_the_start_but_before_the_first_sample_explains_the_empty_file(ws, length):
    ws.start_monitoring()
    wait(lambda: ws.sample_index > RATE // 4, ws)
    session = ws.recording.create(ws.experiment.claim_file("IV"), "manual", "continuous", {}, {})
    start = ws.acquisition.next_index + 100 * RATE
    assert ws.recording.begin(session, start, None if length is None else start + length)
    ws.backend.inject_error()
    wait(lambda: not ws.monitoring and ws.recording.idle, ws)
    ws.poll()
    with RecordingFile(session.path) as rec:
        assert rec.props["sample_count"] == 0 and rec.props["integrity"] == "incomplete"
        assert rec.props["stop_reason"] == "hardware error" and EMPTY in rec.props["issues"]
    events = [e["description"] for e in ws.experiment.events if e["type"] == "Recording problem"]
    assert events == [f"{session.path.name}: {EMPTY}"]


@pytest.mark.parametrize("handler", ["output.fault", "protocols.fail"])
def test_recording_is_finished_even_if_a_fault_handler_raises(ws, monkeypatch, handler):
    ws.start_monitoring()
    wait(lambda: ws.sample_index > RATE // 4, ws)
    ws.start_recording("IV")
    wait(lambda: ws.recording.active.queued_samples > RATE // 4, ws)

    called = []

    def broken(*_args):
        called.append(handler)
        raise RuntimeError("driver handle is gone")

    owner, method = handler.split(".")
    monkeypatch.setattr(getattr(ws, owner), method, broken)
    ws.backend.inject_error()
    wait(lambda: not ws.acquisition.worker_alive, ws)
    wait(lambda: ws.recording.idle, ws)
    assert called and not ws.monitoring and ws.recording.active is None
    with RecordingFile(files(ws)[0]) as rec:
        assert rec.props["stop_reason"] == "hardware error" and rec.props["sample_count"] > 0
        assert rec.props["issues"] == ""                 # it has samples, so nothing about an empty file


def test_a_recording_left_open_is_finished_before_the_next_run(ws, monkeypatch):
    """Safeguard for an acquisition ending that forgets to finish the recorder."""
    ws.start_monitoring()
    wait(lambda: ws.sample_index > RATE // 4, ws)
    ws.start_recording("IV")
    wait(lambda: ws.recording.active.queued_samples > RATE // 4, ws)
    finish = ws.recording.force_finish
    monkeypatch.setattr(ws.recording, "force_finish", lambda _reason: None)
    ws.backend.inject_error()
    wait(lambda: not ws.monitoring and not ws.acquisition.worker_alive, ws)
    monkeypatch.setattr(ws.recording, "force_finish", finish)
    old = ws.recording.active
    assert old is not None
    saved = old.queued_samples
    record_next_run(ws)
    left, good = files(ws)
    with RecordingFile(left) as rec:
        assert rec.props["sample_count"] == saved
        assert (rec.props["integrity"], rec.props["stop_reason"]) == ("incomplete", "hardware error")
    with RecordingFile(good) as rec:
        assert rec.props["integrity"] == "ok"


def test_empty_fault_file_is_in_the_log_and_the_report(ws, monkeypatch):
    ws.start_monitoring()
    wait(lambda: ws.sample_index > RATE // 4, ws)
    start_failing_recording(ws, monkeypatch)
    wait(lambda: ws.recording.idle, ws)
    ws.poll()
    name = files(ws)[0].name
    assert [e["description"] for e in ws.experiment.events if e["type"] == "Recording problem"] == [f"{name}: {EMPTY}"]
    html = generate_report(ws.experiment.report_root()).read_text(encoding="utf-8")
    check = html.split('<section id="check"')[1].split("</section>")[0]
    assert name in check and EMPTY in check


def in_both_file_lists(window, name):
    table, data = window.recording_tab.files, window.data_files
    return (any(name in (table.item(row, 0).toolTip() + str(table.item(row, 0).data(Qt.UserRole)))
                for row in range(table.rowCount()))
            and any(name in data.item(row).toolTip() for row in range(data.count())))


def test_operator_sees_the_error_and_the_file_in_the_list(tmp_path, monkeypatch, ui_sim_clock):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    from lda.ui.main_window import MainWindow

    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, title, text, *a: shown.append(text))
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append(box.text()))
    app = QApplication.instance() or QApplication([])
    ws = station(tmp_path)
    w = MainWindow(ws, QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    try:
        w.navigate("data")
        w.toggle_monitoring(True)
        wait(lambda: ws.sample_index > RATE // 4, ws, app)
        fault_while_opening(ws, monkeypatch)
        w.toggle_recording(True)
        name = files(ws)[0].name
        wait(lambda: in_both_file_lists(w, name), ws, app)
        assert any(name in text and "contains no samples" in text for text in shown), shown
        assert ws.recording.active is None and not w.record_b.isChecked()
    finally:
        w.close()
        w.deleteLater()
        app.processEvents()
