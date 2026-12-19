"""Regression tests for the issues found in the alpha.3 code review (one test per issue)."""
import json
import time

import numpy as np
import pytest

from lda.core.models import DataBlock, ProtocolState
from lda.core.recording import RecordingEngine
from lda.core.event_bus import EventBus
from lda.core.ring_buffer import RingBuffer
from lda.core.workstation import Workstation, WorkstationError
from lda.hardware.cameras.folder_watch import FolderWatcher, import_image
from lda.hardware.config import ChannelConfig, default_profile
from lda.protocols.models import Protocol, Segment, step_trial
from lda.storage.file_manager import ExperimentManager, validate_patterns
from lda.storage.tdms_reader import RecordingFile

RATE = 20_000


def wait(cond, timeout=10.0, ws=None):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if ws is not None:
            ws.poll()
        if cond():
            return True
        time.sleep(0.01)
    raise AssertionError("condition not met in time")


def profile(two_ao=False):
    p = default_profile()
    p.sample_rate = RATE
    p.ao_lead_ms = 100
    if two_ao:
        p.channels.append(ChannelConfig(id="ao_aux", name="Piezo Command", direction="output", physical="ao1",
                                        role="Custom", unit="V", scale=1.0, out_min=-1, out_max=1, display=False))
    return p


@pytest.fixture
def ws(tmp_path):
    w = Workstation(profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    w.start_monitoring()
    yield w
    w.shutdown()


# ---- engine-level helpers -------------------------------------------------------
class FakeAcq:
    def __init__(self, rows, cap=200_000):
        self.ring = RingBuffer(rows, cap)
        self.next_index = 0


def engine(tmp_path, p=None):
    p = p or profile()
    acq = FakeAcq(len(p.inputs()) + len(p.outputs()))
    eng = RecordingEngine(EventBus())
    eng.flush_seconds = 0.1
    eng.configure(p, acq, {})
    return eng, acq, p


def feed(eng, acq, start, n, ai_value=1.0):
    ai = np.full((2, n), ai_value)
    ao = np.zeros((1, n))
    acq.ring.append(start, np.vstack((ai, ao)))
    acq.next_index = start + n
    eng.consume(DataBlock(start, ai, ao, RATE, time.time()))


# 1 -------------------------------------------------------------------------------------
def test_builder_uses_one_channel_for_load_run_and_save(tmp_path):
    from PySide6.QtWidgets import QApplication
    from lda.ui.panels.tabs import BuilderTab
    from lda.ui.theme import Theme
    QApplication.instance() or QApplication([])
    w = Workstation(profile(two_ao=True), data_root=tmp_path / "d", library_dir=tmp_path / "lib")
    b = BuilderTab(w, Theme("light"))
    b.configure(w.profile)
    b.load(Protocol(name="aux", output_channel="ao_aux", segments=[Segment("hold", {"level": 0.5, "duration": 0.1})]))
    assert b.current().output_channel == "ao_aux"            # what Run uses
    b.channel.setCurrentIndex(b.channel.findData("ao_cmd"))
    b.protocol.name = "aux"
    b._store()
    assert json.loads((tmp_path / "lib" / "aux.json").read_text())["output_channel"] == "ao_cmd"
    # a channel that does not exist is shown as such and refused, never replaced by AO0
    w2 = Workstation(profile(), data_root=tmp_path / "d2", library_dir=tmp_path / "lib2")
    b2 = BuilderTab(w2, Theme("light"))
    b2.configure(w2.profile)
    b2.load(Protocol(name="x", output_channel="ao_aux", segments=[Segment("hold")]))
    assert b2.current().output_channel == "ao_aux"
    b2.run()
    assert "not configured" in b2.msg.text() and w2.protocols.run is None


# 2 -------------------------------------------------------------------------------------
def test_disarm_forces_safe_value_even_with_defined_end_value(ws):
    ws.arm_output(True)
    ws.run_protocol(step_trial("ao_cmd", 200, 1.0, 50, record=False))     # end behaviour: 50 mV
    wait(lambda: ws.protocols.run.state == ProtocolState.RUNNING, ws=ws)
    ws.arm_output(False)
    wait(lambda: ws.output_value("ao_cmd") == 0.0)
    time.sleep(0.3)
    assert ws.output_value("ao_cmd") == 0.0 and not ws.output.armed
    # protocol that finished normally, then disarm
    ws.arm_output(True)
    ws.run_protocol(step_trial("ao_cmd", 100, 0.05, 50, record=False))
    wait(lambda: ws.output_value("ao_cmd") == 50.0, ws=ws)
    ws.arm_output(False)
    wait(lambda: ws.output_value("ao_cmd") == 0.0)


# 3 -------------------------------------------------------------------------------------
def test_write_error_on_idle_flush_marks_session_and_keeps_writer_alive(tmp_path):
    eng, acq, p = engine(tmp_path)
    s = eng.create(tmp_path / "a.tdms", "manual", "continuous", {}, {})
    eng.begin(s, 0)

    def boom(*a, **k):
        raise OSError("disk full (simulated)")
    s.writer.write = boom
    feed(eng, acq, 0, 100)                       # below the flush size -> written by the idle flush
    wait(lambda: s.status == "error")
    assert eng.writer_alive and eng.active is None
    s2 = eng.create(tmp_path / "b.tdms", "manual", "continuous", {}, {})   # recorder still usable
    eng.begin(s2, 100, 200)
    feed(eng, acq, 100, 100)
    wait(lambda: s2.status == "completed")


# 4 -------------------------------------------------------------------------------------
def test_scale_change_never_rescales_earlier_samples(tmp_path):
    eng, acq, p = engine(tmp_path)
    im = p.channel("ai_im")
    assert im.scale == 1000.0
    s = eng.create(tmp_path / "c.tdms", "manual", "continuous", {}, {})
    eng.begin(s, 0)
    feed(eng, acq, 0, 100, ai_value=1.0)
    im.scale = 100.0                             # live gain change before anything was written
    eng.add_calibration(100, {"ai_im": (100.0, 0.0)})
    feed(eng, acq, 100, 100, ai_value=1.0)
    eng.stop()
    wait(lambda: s.status == "completed")
    with RecordingFile(s.path) as f:
        x = f.read(f.channel("Raw/Current"))
        assert np.allclose(x[:100], 1000.0) and np.allclose(x[100:], 100.0)
        assert f.channel("Raw/Current").props["scale"] == 1000.0


# 5 -------------------------------------------------------------------------------------
def test_file_pattern_without_counter_is_rejected_and_never_hangs(tmp_path):
    assert validate_patterns("{experiment}", "recording")
    assert not validate_patterns("{experiment}/Pipette-{pipette:02d}", "{trial}-{n:03d}")
    em = ExperimentManager(tmp_path, simulated=False)
    with pytest.raises(ValueError):
        em.set_patterns(em.folder_pattern, "recording")
    em.file_pattern = "recording"                # forced past validation (e.g. edited settings file)
    t0 = time.time()
    with pytest.raises(ValueError):
        em.next_file("IV")
    assert time.time() - t0 < 1
    em2 = ExperimentManager(tmp_path, simulated=False)
    em2.restore({"file_pattern": "recording"})
    assert em2.file_pattern == "{trial}-{n:03d}"


# 6 -------------------------------------------------------------------------------------
def test_auto_sweep_runs_frozen_sequence_even_if_selection_changes(ws):
    s = ws.sweep.settings
    s.start, s.end, s.increment, s.duration, s.interval, s.record = 50, 150, 50, 0.1, 0.05, False
    ws.sweep.reset()
    ws.arm_output(True)
    ws.start_sweep_auto("ao_cmd")
    ws.sweep.next()                              # user clicks Next during trial 1
    with pytest.raises(WorkstationError):
        ws.run_sweep_current("ao_cmd")           # manual run refused while automatic sweep runs
    wait(lambda: not ws.sweep_auto_running and not ws.protocols.active, timeout=15, ws=ws)
    levels = [r.protocol.segments[0].p("level") for r in ws._run_history]
    assert levels == [50, 100, 150]
    assert ws.sweep.completed == {0, 1, 2}


# 7 -------------------------------------------------------------------------------------
def test_folder_watch_waits_for_stable_file_and_reimports_changes(tmp_path):
    src, dest = tmp_path / "nis", tmp_path / "images"
    src.mkdir()
    w = FolderWatcher(src, stable_s=0.5)
    f = src / "img.tif"
    f.write_bytes(b"x" * 10)
    assert w.poll(now=0.0) == []
    assert w.poll(now=0.3) == []                  # not stable long enough yet
    ready = w.poll(now=0.6)
    assert ready == [f]
    out, info = import_image(f, dest)
    w.mark_done(f, tuple(info["signature"]))
    assert out.stat().st_size == 10
    with open(f, "ab") as fh:                     # the camera program keeps writing
        fh.write(b"y" * 10)
    assert w.poll(now=1.0) == []
    ready = w.poll(now=1.6)
    assert ready == [f] and w.is_update(f)
    out2, info2 = import_image(f, dest)
    assert out2.stat().st_size == 20
    assert w.mark_failed(f) == 1                 # failures are retried, not marked done


# earlier review items ---------------------------------------------------------------------
def test_backfill_never_goes_past_session_end(tmp_path):
    eng, acq, p = engine(tmp_path)
    feed(eng, acq, 0, 500)                         # data already in memory, no session yet
    s = eng.create(tmp_path / "d.tdms", "protocol", "protocol", {}, {})
    eng.begin(s, 100, 200)                         # range entirely in the past
    feed(eng, acq, 500, 100)
    wait(lambda: s.status == "completed")
    with RecordingFile(s.path) as f:
        assert f.channels[0].length == 100


def test_protocol_end_does_not_override_manual_takeover(tmp_path):
    eng, acq, p = engine(tmp_path)
    s = eng.create(tmp_path / "e.tdms", "protocol", "protocol", {}, {})
    eng.begin(s, 0, 1000)
    eng.transfer_to_manual()
    eng.protocol_end(s, 200)
    assert s.end_sample is None and s.owner == "manual"
    eng.stop()


def test_incomplete_file_already_has_start_sample(tmp_path):
    eng, acq, p = engine(tmp_path)
    s = eng.create(tmp_path / "f.tdms", "manual", "continuous", {}, {})
    eng.begin(s, 1234)
    feed(eng, acq, 1234, 100)
    wait(lambda: s.writer.samples > 0)
    with RecordingFile(s.path) as f:              # still incomplete, as after a crash
        assert f.status == "incomplete" and f.start_sample == 1234
    eng.stop()
    wait(lambda: eng.idle)


def test_ni_simulated_device_marks_files_simulated(tmp_path):
    p = default_profile("nidaqmx", "Dev1")
    w = Workstation(p, data_root=tmp_path, library_dir=tmp_path / "lib")
    w.device_simulated = True
    props = w._root_props()
    assert props["simulated"] is True and props["sync_status"] == "simulated"


def test_failed_safe_output_after_stop_is_reported(tmp_path):
    w = Workstation(profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    w.start_monitoring()
    seen = []
    w.bus.subscribe("safety.unconfirmed", lambda t, m: seen.append(m))
    w.backend.emergency_safe = lambda values: False
    w.stop_monitoring("test")
    assert seen and "Could not confirm" in w.last_error
    assert any(e["type"] == "Safe output not confirmed" for e in w.experiment.events)


def test_recorder_reports_idle_only_after_everything_is_written(tmp_path):
    eng, acq, p = engine(tmp_path)
    s = eng.create(tmp_path / "g.tdms", "manual", "continuous", {}, {})
    eng.begin(s, 0)
    feed(eng, acq, 0, 50_000)
    eng.stop()
    wait(lambda: eng.idle)
    assert s.status == "completed"


def test_nis_photo_saved_before_switch_is_archived_with_previous_pipette(ws, tmp_path):
    import os
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from lda.storage.report_files import journal_dir
    from lda.ui.panels.microscope import MicroscopePanel
    from lda.ui.theme import Theme

    app = QApplication.instance() or QApplication([])
    panel = MicroscopePanel(ws, Theme("light"), QSettings(str(tmp_path / "test.ini"), QSettings.IniFormat))
    panel.timer.stop()
    source = tmp_path / "NIS"
    source.mkdir()
    panel.watcher.set_folder(source)
    original_folder = ws.experiment.claim_file("IV").parent
    photo = source / "auto.tif"
    photo.write_bytes(b"original camera file")
    stamp = time.time() - 1
    os.utime(photo, (stamp, stamp))
    ws.experiment.new_pipette()
    panel.remember_context()
    panel.watcher.stable_s = 0
    panel._poll()
    panel._poll()
    media = ws.experiment.media_index().parent
    assert (media / "Cell1/Pipette-01/Cell1.tif").read_bytes() == photo.read_bytes()
    assert not (ws.experiment.folder() / "images" / "Cell1.tif").exists()
    event = json.loads((journal_dir(original_folder) / "events.jsonl").read_text().splitlines()[-1])
    assert event["cell"] == "Cell1"
    assert event["pipette"] == 1
    assert event["recording"] is None
    panel._import(photo)
    assert (media / "Cell1/Pipette-02/Cell1.tif").read_bytes() == photo.read_bytes()
    panel._import(photo)
    assert (media / "Cell1/Pipette-02/Cell1_2.tif").is_file()
    panel.cell = 2
    ws.experiment.metadata["lipid"]["type"] = "E.coli"
    panel.note.setText("in air")
    assert panel.contexts[-1][4] == "Cell2_E.coli_in air"
    panel.pipette_button.click()
    panel.note.clear()
    assert panel.contexts[-1][4] == "Cell2_E.coli_Pipette2"
    panel.note.setText("Approached")
    panel.remember_context()
    panel._import(photo)
    ws.experiment.claim_file("IV")
    event = json.loads((journal_dir(ws.experiment.folder()) / "events.jsonl").read_text().splitlines()[-1])
    assert event["cell"] == "Cell2" and event["pipette"] == 2
    assert (media / "Cell2/Pipette-02/Cell2_E.coli_Pipette2_Approached.tif").is_file()
    import sqlite3
    with sqlite3.connect(ws.experiment.media_index()) as db:
        pairs = set(db.execute("SELECT cell, pipette FROM files WHERE kind='photo'"))
    assert pairs == {("Cell1", 1), ("Cell1", 2), ("Cell2", 2)}
    panel.close()


def test_nis_preview_reconnect_and_first_frame_timeout(ws, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication
    from lda.hardware.cameras.nis_window import NisPreview
    from lda.ui.panels.microscope import MicroscopePanel
    from lda.ui.theme import Theme

    app = QApplication.instance() or QApplication([])
    source = tmp_path / "WZ"
    source.mkdir()
    settings = QSettings(str(tmp_path / "nis.ini"), QSettings.IniFormat)
    settings.setValue("camera/folder", str(source))
    panel = MicroscopePanel(ws, Theme("light"), settings)
    panel.select_source(False)
    assert panel.watcher.folder == source and panel.status.text() == "Idle"
    frame = QImage(64, 48, QImage.Format_RGB32)
    frame.fill(Qt.white)
    monkeypatch.setattr(NisPreview, "start", lambda self: None)
    monkeypatch.setattr(NisPreview, "frame", lambda self: frame)
    for _ in range(3):
        panel.toggle_live(True)
        assert panel.status.text() == "Starting…"
        panel._preview_frame()
        assert panel.status.text() == "Live"
        assert not panel.view.pixmap().isNull()
        panel.detach_live()
        assert panel.preview is None and not panel.preview_timer.isActive()
        assert panel.status.text() == "Idle"
        app.processEvents()

    from PySide6.QtTest import QTest
    panel.resize(300, 320)
    panel.show()
    app.processEvents()
    original_size = panel.size()
    photo = tmp_path / "snapshot.png"
    assert frame.save(str(photo))
    panel.toggle_live(True)
    panel._preview_frame()
    panel._import(photo)
    assert panel.preview is not None and panel.status.text() == "Live"
    item = panel.recent_photos.item(0)
    panel.photos_button.click()
    QTest.mouseClick(panel.recent_photos.viewport(), Qt.LeftButton,
                     pos=panel.recent_photos.visualItemRect(item).center())
    assert panel.preview is None and item.text().endswith(panel.current.name)
    assert panel.status.text() == "Idle"
    assert not panel.view.pixmap().isNull()
    panel._import(photo)
    assert item.text().endswith(panel.current.name)
    assert panel.recent_photos.count() == 2
    panel.toggle_live(True)
    assert panel.preview is not None and not panel.recent_photos.selectedItems()
    assert panel.size() == original_size
    panel.detach_live()

    from PySide6.QtCore import QRect
    panel.toggle_live(True)
    panel.region = QRect(0, 0, 8, 32)
    panel.region_size = frame.size()
    panel._preview_frame()
    cropped = panel.view.pixmap()
    assert abs(cropped.width() / cropped.height() - 0.25) < 0.05
    monkeypatch.setattr(NisPreview, "minimized_and_stalled", lambda self: True)
    panel._preview_frame()
    assert "minimized" in panel.view.text()
    assert panel.status.text() == "Paused"
    monkeypatch.setattr(NisPreview, "minimized_and_stalled", lambda self: False)
    panel._preview_frame()
    assert not panel.view.pixmap().isNull()
    assert panel.status.text() == "Live"
    panel.detach_live()

    monkeypatch.setattr(NisPreview, "frame", lambda self: QImage())
    panel.toggle_live(True)
    panel.waiting_since = time.monotonic() - 6
    panel._preview_frame()
    assert panel.preview is None and panel.status.text() == "Preview error"
    assert "No NIS frames" in panel.status.toolTip()
    panel.close()


def test_nis_cursor_free_capture_owns_frame_and_requests_no_cursor():
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication
    from lda.hardware.cameras.nis_window import NisPreview

    app = QApplication.instance() or QApplication([])
    callbacks = {}

    class Capture:
        def __init__(self, **options):
            assert options == {"cursor_capture": False, "window_name": "NIS-Elements F"}

        def event(self, handler):
            callbacks[handler.__name__] = handler
            return handler

        def start_free_threaded(self):
            return SimpleNamespace(stop=lambda: None)

    preview = NisPreview(None)
    preview._start_cursor_free(Capture, "NIS-Elements F")
    pixels = np.full((10, 20, 4), 255, dtype=np.uint8)
    callbacks["on_frame_arrived"](SimpleNamespace(frame_buffer=pixels), None)
    pixels.fill(0)
    assert preview.frame().pixelColor(2, 2).red() == 255
    callbacks["on_closed"]()
    with pytest.raises(RuntimeError, match="NIS closed"):
        preview.frame()
    preview.stop()


def test_media_index_links_tdms_and_movie_to_same_cell(ws, tmp_path):
    import sqlite3
    from pathlib import Path
    from nptdms import TdmsFile

    exp = ws.experiment
    default_index = exp.media_index()
    archive = tmp_path / "Selected media"
    exp.set_media_root(str(archive))
    saved = exp.state()
    exp.set_media_root("")
    assert exp.media_index() == default_index
    exp.restore(saved)
    assert exp.media_index().parent.parent == archive
    ws.cell = "Cell2"
    ws.start_recording()
    session = ws.recording.active
    wait(lambda: session.queued_samples > 0)
    ws.stop_recording()
    wait(lambda: session.status == "completed", ws=ws)
    ws.poll()
    exp = ws.experiment
    index = exp.media_index()
    group = json.loads(TdmsFile.read_metadata(session.path).properties["metadata_json"])["media"]
    assert group["cell"] == "Cell2"
    assert (session.path.parent / group["index"]).resolve() == index.resolve()
    video = index.parent / "Cell2/Pipette-01/Approach.mp4"
    video.parent.mkdir(parents=True)
    video.touch()
    ws.media_event("video", video, (exp.folder(), exp.experiment_id, 1), "Cell2", index,
                   time.time(), time.time(), {"video_file": str(video)})
    with sqlite3.connect(index) as db:
        rows = db.execute("SELECT kind,path FROM files WHERE cell='Cell2' AND pipette=1")
        paths = {kind: (index.parent / Path(path)).resolve() for kind, path in rows}
    assert paths == {"video": video.resolve(), "tdms": session.path.resolve()}


def test_continuous_monitor_detects_stalled_clock(ws, monkeypatch):
    wait(lambda: ws.sample_index > 0)
    ws.arm_output(True)
    # A stopped shared sample clock advances neither AI nor the AO queue.
    def empty_read(timeout):
        time.sleep(timeout)
        return np.empty((len(ws.profile.inputs()), 0))

    monkeypatch.setattr(ws.backend, "read", empty_read)
    monkeypatch.setattr(ws.backend, "ao_backlog", lambda: ws.output.lead)
    wait(lambda: not ws.monitoring, timeout=8)
    assert "No input samples" in ws.last_error
    assert not ws.output.armed
    assert ws.recording.active is None and not ws.protocols.active
    ws.start_monitoring()
    wait(lambda: ws.sample_index > 0)
    assert ws.output_value(ws.profile.amplifier.command_channel) is not None


def test_calibrated_group_is_not_scaled_twice_on_read(tmp_path):
    # Calibrated holds physical units; calibration_json applies only to DAQ volts (Raw/Command).
    from lda.storage.tdms_writer import TdmsSessionWriter
    p = default_profile()
    ai, ao = p.inputs(), p.outputs()
    cur = next(c for c in ai if c.role == "Current")
    first = {c.id: [c.scale, c.offset] for c in ai + ao}
    later = dict(first, **{cur.id: [cur.scale / 10, cur.offset]})   # alpha 1 -> 10 at sample 50
    calib = [[None, first], [50, later]]
    w = TdmsSessionWriter(tmp_path / "a.tdms", {"sample_rate": 1000.0, "start_sample": 0,
                                                "calibration_json": json.dumps(calib)},
                          ai, ao, 1000.0, store_calibrated=True)
    w.open()
    w.write(np.full((len(ai) + len(ao), 100), 0.02), None, [(0, first), (50, later)])
    w.finalize({"file_status": "completed"})
    with RecordingFile(tmp_path / "a.tdms") as r:
        raw, cal = r.channel(f"Raw/{cur.name}"), r.channel(f"Calibrated/{cur.name}")
        expected = np.r_[np.full(50, 0.02 * cur.scale), np.full(50, 0.02 * cur.scale / 10)]
        assert np.allclose(r.read(raw), expected)
        assert np.allclose(r.read(cal), expected)
        assert np.allclose(r.read(cal, 40, 60), expected[40:60])
        _, values = r.envelope(cal, 0, 100, 1000)
        assert np.allclose(values, expected)
        r.export_csv(tmp_path / "a.csv", [raw, cal], 0, 100)
    rows = np.loadtxt(tmp_path / "a.csv", delimiter=",", skiprows=1)
    assert np.allclose(rows[:, 1], rows[:, 2])
