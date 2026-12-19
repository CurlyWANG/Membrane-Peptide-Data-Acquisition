"""End-to-end tests of Monitoring / Recording / Protocol independence (Simulation backend)."""
import json
import time

import numpy as np
import pytest

from lda.core.models import ProtocolState
from lda.core.workstation import Workstation, WorkstationError
from lda.hardware.config import default_profile
from lda.protocols.models import Protocol, Segment, iv_sweep, step_trial
from lda.protocols.waveform_generator import render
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


@pytest.fixture
def ws(tmp_path):
    p = default_profile()
    p.sample_rate = RATE
    p.ao_lead_ms = 100
    w = Workstation(p, data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    w.experiment.metadata["experiment"]["id"] = "TestExp"
    w.start_monitoring()
    yield w
    w.shutdown()


def tdms_files(ws):
    return sorted(ws.experiment.folder().glob("*.tdms")) if ws.experiment.folder().exists() else []


def finished(ws):
    s = ws.recording.last_session
    return s is not None and s.status in ("completed", "error")


def test_monitoring_only_creates_no_file(ws):
    wait(lambda: ws.sample_index > RATE * 0.3)
    assert tdms_files(ws) == []
    assert ws.acquisition.running


def test_manual_record_start_stop_keeps_monitoring(ws):
    wait(lambda: ws.sample_index > 2000)
    ws.start_recording("IV")
    wait(lambda: ws.recording.active and ws.recording.active.queued_samples > RATE * 0.3)
    before = ws.sample_index
    ws.stop_recording()
    wait(lambda: finished(ws))
    wait(lambda: ws.sample_index > before + RATE * 0.2)       # acquisition did not restart
    assert ws.acquisition.running
    s = ws.recording.last_session
    with RecordingFile(s.path) as f:
        assert f.status == "completed"
        assert f.simulated is True
        assert f.rate == RATE
        amp = ws.profile.to_dict()["amplifier"]
        assert json.loads(f.props["metadata_json"])["amplifier"] == amp
        assert json.loads((s.path.parent.parent / "experiment.json").read_text(encoding="utf-8"))["amplifier"] == amp
        n = f.channels[0].length
        assert n == s.end_sample - s.start_sample
        assert f.props["sample_count"] == n
        assert {c.group for c in f.channels} == {"Raw", "Command"}
    assert s.path.name == "0000-IV-000-SIM.tdms"


def test_protocol_with_record_is_sample_exact(ws):
    ws.arm_output(True)
    proto = Protocol(name="ramp", output_channel="ao_cmd", record=True, trial_type="EP",
                     segments=[Segment("hold", {"level": 0, "duration": 0.05}),
                               Segment("ramp", {"start": -100, "end": 100, "duration": 0.2})])
    ws.run_protocol(proto)
    run = ws.protocols.run
    wait(lambda: run.state in (ProtocolState.COMPLETED, ProtocolState.ABORTED), ws=ws)
    wait(lambda: finished(ws))
    assert run.state == ProtocolState.COMPLETED
    s = ws.recording.last_session
    assert s.owner == "protocol"
    assert s.start_sample == run.start_sample and s.end_sample == run.end_sample
    expected = render(proto, RATE)
    with RecordingFile(s.path) as f:
        cmd = f.read(f.channel("Command/Voltage Command"))
        vm = f.read(f.channel("Raw/Voltage"))
        assert cmd.size == expected.size == 5000
        np.testing.assert_allclose(cmd, expected, atol=1e-9)
        # simulated voltage monitor follows the command sample-for-sample (+ noise)
        assert np.max(np.abs(vm - expected)) < 0.5
        kinds = [m["kind"] for m in f.markers]
        assert "protocol_start" in kinds and "protocol_end" in kinds
    assert ws.acquisition.running and not ws.recording.active
    # end behavior: return to zero
    wait(lambda: ws.output_value("ao_cmd") == 0.0)


def test_protocol_without_record_outputs_same_waveform(ws):
    ws.arm_output(True)
    proto = step_trial("ao_cmd", 150, 0.1, 0, record=False)
    ws.run_protocol(proto)
    run = ws.protocols.run
    wait(lambda: run.state == ProtocolState.COMPLETED, ws=ws)
    assert tdms_files(ws) == []
    _, data = ws.output.history.get(run.start_sample, run.end_sample)
    cmd = ws.profile.channel("ao_cmd")
    np.testing.assert_allclose(cmd.to_physical(data[0]), render(proto, RATE))


def test_manual_recording_continues_through_protocol(ws):
    ws.arm_output(True)
    ws.start_recording("AP")
    manual = ws.recording.active
    ws.run_protocol(step_trial("ao_cmd", 100, 0.1, 0, record=True))
    run = ws.protocols.run
    wait(lambda: run.state == ProtocolState.COMPLETED, ws=ws)
    assert ws.recording.active is manual            # not stopped, no second file
    assert len(tdms_files(ws)) == 1
    ws.stop_recording()
    wait(lambda: finished(ws))
    with RecordingFile(manual.path) as f:
        starts = [m for m in f.markers if m["kind"] == "protocol_start"]
        assert starts and starts[0]["sample"] == run.start_sample


def test_stop_recording_during_protocol_lets_protocol_finish(ws):
    ws.arm_output(True)
    ws.run_protocol(step_trial("ao_cmd", 80, 0.6, 0, record=True))
    run = ws.protocols.run
    wait(lambda: run.state == ProtocolState.RUNNING, ws=ws)
    ws.stop_recording()
    wait(lambda: finished(ws))
    wait(lambda: run.state == ProtocolState.COMPLETED, ws=ws)
    assert len(tdms_files(ws)) == 1                  # not reopened
    assert ws.recording.active is None


def test_stop_protocol_aborts_to_safe_and_keeps_data(ws):
    ws.arm_output(True)
    ws.run_protocol(step_trial("ao_cmd", 200, 2.0, 0, record=True))
    run = ws.protocols.run
    wait(lambda: run.state == ProtocolState.RUNNING, ws=ws)
    time.sleep(0.2)
    ws.stop_protocol()
    wait(lambda: run.state == ProtocolState.ABORTED, ws=ws)
    wait(lambda: finished(ws))
    assert run.end_sample - run.start_sample < 2.0 * RATE
    with RecordingFile(ws.recording.last_session.path) as f:
        assert f.channels[0].length == run.end_sample - run.start_sample
        assert any(m["kind"] == "protocol_aborted" for m in f.markers)
    wait(lambda: ws.output_value("ao_cmd") == 0.0)


def test_invalid_output_range_is_rejected(ws):
    ws.arm_output(True)
    with pytest.raises(WorkstationError):
        ws.set_output("ao_cmd", 5000)
    with pytest.raises(WorkstationError):
        ws.run_protocol(step_trial("ao_cmd", 5000, 0.1, 0))
    assert tdms_files(ws) == []


def test_output_requires_arming(ws):
    with pytest.raises(WorkstationError):
        ws.set_output("ao_cmd", 10)
    with pytest.raises(WorkstationError):
        ws.run_protocol(step_trial("ao_cmd", 10, 0.1, 0))


def test_existing_files_are_never_overwritten(ws):
    folder = ws.experiment.folder()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "IV-001-SIM.tdms").write_bytes(b"keep")
    ws.start_recording("IV")
    s = ws.recording.active
    assert s.path.name == "0001-IV-000-SIM.tdms"
    ws.stop_recording()
    wait(lambda: finished(ws))
    assert (folder / "IV-001-SIM.tdms").read_bytes() == b"keep"


def test_timed_recording_has_exact_length(ws):
    ws.record_options.mode = "timed"
    ws.record_options.duration_s = 0.25
    ws.start_recording("LT")
    wait(lambda: finished(ws), ws=ws)
    with RecordingFile(ws.recording.last_session.path) as f:
        assert f.channels[0].length == int(0.25 * RATE)


def test_hardware_error_finalizes_recording_and_reports(ws):
    ws.arm_output(True)
    ws.start_recording("DT")
    wait(lambda: ws.recording.active.queued_samples > 1000)
    ws.backend.inject_error()
    wait(lambda: not ws.acquisition.running)
    wait(lambda: finished(ws))
    assert ws.last_error
    assert not ws.monitoring and not ws.output.armed
    with RecordingFile(ws.recording.last_session.path) as f:
        assert f.channels[0].length > 0
        assert "hardware error" in f.props.get("stop_reason", "")
        assert f.status == "completed_with_issues"


def test_pipette_recording_names(tmp_path):
    from lda.storage.file_manager import ExperimentManager
    em = ExperimentManager(tmp_path)
    md = em.snapshot()
    md["pipette"]["program"] = "38"
    md["electrolyte"].update(composition="KCl", concentration="150 mM")
    md["lipid"]["type"] = "DPhPC"
    md["peptide"].update(type="Alamethicin", concentration="0.5")
    em.update(md)
    folder = em.folder()
    assert folder.name == "Pipette-01__Program 38__150 mM KCl__DPhPC__Alamethicin 0.5 µM"
    for trial, label, name in [
            ("IV", "bare", "0000-IV bare-000"),
            ("AP", "1st site", "0001-Approach 1st site-000"),
            ("LT", "", "0002-Lift-000"),
            ("DT", "Inside Pipette", "0003-Detection 0.5 uM Alamethicin Inside Pipette-000"),
            ("IV", "sealed", "0004-IV sealed-001")]:
        em.trial_label = label
        assert em.next_file(trial) == em.claim_file(trial) == folder / (name + ".tdms")
        (folder / (name + ".tdms")).touch()
    names = {p.name: p.read_bytes() for p in folder.iterdir()}
    md["peptide"]["concentration"] = "0.1"
    em.update(md)
    assert not folder.exists()
    folder = em.folder()
    assert folder.name.endswith("Alamethicin 0.1 µM")
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == names
    other = ExperimentManager(tmp_path)
    other.restore(em.state())
    assert other.claim_file("DT") == folder / "0005-Detection 0.1 uM Alamethicin-001.tdms"
    em.new_pipette()
    assert em.next_file("IV").parent != folder
    assert em.next_file("IV").name == "0000-IV-000.tdms"


def test_timed_series_captures_voltage_changes_across_file_boundaries(ws):
    ws.record_options.mode = "segmented"
    ws.record_options.duration_s = 0.15
    ws.record_options.repeat_count = 10
    ws.arm_output(True)
    ws.start_recording("DT")
    session = ws.recording.active
    ws.set_output("ao_cmd", 50)
    wait(lambda: ws.output_value("ao_cmd") == 50, ws=ws)
    ws.run_protocol(step_trial("ao_cmd", 150, 0.35, 0, record=True))
    wait(lambda: ws.protocols.run.state == ProtocolState.RUNNING, ws=ws)
    ws.add_event("Note", "during step")
    wait(lambda: finished(ws), ws=ws)
    files = tdms_files(ws)
    assert len(files) == 10
    all_commands, markers = [], []
    start = session.start_sample
    for i, path in enumerate(files):
        with RecordingFile(path) as f:
            assert f.status == "completed" and f.props["series_file"] == i + 1
            assert f.props["start_sample"] == start + i * 3000
            assert f.props["end_sample"] == start + (i + 1) * 3000
            assert f.props["sample_count"] == 3000
            for marker in f.markers:
                assert marker["file_sample"] == marker["sample"] - f.props["start_sample"]
                assert 0 <= marker["file_sample"] <= 3000
                markers.append(marker)
            all_commands.extend(f.read(f.channel("Command/Voltage Command"), physical=False))
    assert {0, 0.5, 1.5} <= set(all_commands)
    assert sum(m["kind"] == "protocol_start" for m in markers) == 1
    assert sum(m["kind"] == "protocol_end" for m in markers) == 1
    assert sum(m["label"] == "Note" for m in markers) == 1
    assert ws.monitoring and ws.output.armed


def test_stop_timed_series_keeps_partial_file(ws):
    ws.record_options.mode = "segmented"
    ws.record_options.duration_s = 0.4
    ws.record_options.repeat_count = 10
    ws.start_recording()
    session = ws.recording.active
    wait(lambda: session.queued_samples >= 10_000)
    ws.stop_recording()
    wait(lambda: finished(ws))
    files = tdms_files(ws)
    assert len(files) == 2
    with RecordingFile(files[-1]) as f:
        assert 0 < f.props["sample_count"] < 8000
        assert f.props["stop_reason"] == "user"


def test_xe_trace_embedded_at_capture_time(ws, tmp_path):
    from datetime import datetime, timezone
    from nptdms import TdmsFile
    from lda.hardware.xe_stage import StageTrace

    path = tmp_path / "trace.csv"
    path.write_bytes(b'"wall_time","stage_um","status","image"\r\n')
    source = StageTrace(path)
    ws.recording.stage_trace = source
    try:
        ws.start_recording("IV")
        session = ws.recording.active
        wait(lambda: session.first_wall is not None)
        start = session.first_wall
        def row(dt, value, status):
            stamp = datetime.fromtimestamp(start + dt, timezone.utc).isoformat()
            return f'"{stamp}","{value}","{status}","frame.png"\r\n'.encode()

        data = row(-5, 12, "decoded") + row(0.010, 27116.2, "decoded") + row(0.020, "", "INVALID - LCD covered")
        with path.open("ab") as stream:
            stream.write(data[:-2])
        wait(lambda: source.status()[0] == "27116.2 µm")
        with path.open("ab") as stream:
            stream.write(data[-2:] + row(30, 25, "decoded"))
        wait(lambda: session.queued_samples > RATE * 0.15)
        ws.stop_recording()
        wait(lambda: finished(ws))
        with RecordingFile(session.path) as f:
            assert f.status == "completed"
            assert f.props["xe_stage_count"] == 2
            assert f.props["xe_stage_valid_count"] == 1
            elapsed, z = f.stage_points()
            np.testing.assert_allclose(elapsed, [0.010, 0.020], atol=2e-6)
            np.testing.assert_allclose(z, [27116.2, np.nan])
        with TdmsFile.open(session.path) as f:
            assert list(f["XE Stage"]["Status"][:]) == ["decoded", "INVALID - LCD covered"]
    finally:
        source.close()


def test_psd_group_exports_match_recorded_plateaus(ws):
    from lda.analysis.psd import export_check, noise_protocol
    groups = [(0, 0.11), (150, 0.08), (-150, 0.09)]
    ws.arm_output(True)
    ws.run_protocol(noise_protocol("ao_cmd", groups, 0.025))
    run = ws.protocols.run
    wait(lambda: finished(ws), ws=ws)
    folder = export_check(run.session.path, run, "ai_im", groups, 0.025)
    manifest = json.loads((folder / "groups.json").read_text())
    with RecordingFile(run.session.path) as rec:
        for row, (voltage, duration) in zip(manifest["groups"], groups, strict=True):
            pos = row["first_sample"] - rec.start_sample
            end = pos + row["samples"]
            assert end - pos == round(duration * RATE)
            assert np.allclose(rec.read(rec.channel("Command/Voltage Command"), pos, end), voltage)
            data = np.loadtxt(folder / row["file"], delimiter=",", skiprows=1)
            assert data.shape == (row["samples"] // 2 + 1, 2)
    assert ws.output_value("ao_cmd") == 0 or wait(lambda: ws.output_value("ao_cmd") == 0)


def test_ai_overtakes_frozen_output_keeps_last_block_and_flags_tdms(ws, monkeypatch):
    ws.arm_output(True)
    ws.start_recording("DT")
    ws.run_protocol(step_trial("ao_cmd", 180, 8, 0, record=False))
    wait(lambda: ws.output_value("ao_cmd") == 180)
    session = ws.recording.active
    backend = ws.backend
    safe_calls = []
    monkeypatch.setattr(backend, "emergency_safe", lambda values: safe_calls.append(values) or True)

    # Model a silent AO stop. AI keeps delivering new blocks from the shared clock.
    def read_ai(timeout):
        time.sleep(0.01)
        return np.full((2, 200), 1.7971)
    monkeypatch.setattr(backend, "read", read_ai)
    monkeypatch.setattr(backend, "ao_backlog", lambda: ws.output.lead)
    wait(lambda: not ws.monitoring and finished(ws), timeout=2)
    assert ws.protocols.run.state == ProtocolState.ERROR
    assert not ws.output.armed and safe_calls == [{"ao_cmd": 0.0}]
    with RecordingFile(session.path) as f:
        cmd = f.read(f.channel("Command/Voltage Command"), physical=False)
        missing = np.flatnonzero(np.isnan(cmd))
        assert missing.size and missing.size <= 200
        assert np.isnan(cmd[missing[0]:]).all()
        assert f.status == "completed_with_issues"
        assert f.props["command_missing_start_sample"] == f.start_sample + missing[0]
        assert ws.protocols.run.end_sample == f.props["command_missing_start_sample"]
        assert f.props["command_missing_end_sample"] == f.start_sample + len(cmd)
        assert f.read(f.channel("Raw/Voltage"), physical=False)[-1] == 1.7971
    ws.start_monitoring()
    wait(lambda: ws.sample_index > 0)
    assert not ws.output.armed


def test_stop_timeout_does_not_release_or_reuse_a_live_session(ws, monkeypatch):
    import threading
    backend = ws.backend
    worker = ws.acquisition._thread
    released = threading.Event()
    entered = threading.Event()
    calls = []
    real_stop = backend.stop
    def delayed_close():
        entered.set()
        released.wait(6)
        real_stop()
        calls.append("closed")
    monkeypatch.setattr(backend, "stop", delayed_close)
    monkeypatch.setattr(backend, "emergency_safe", lambda values: calls.append("safe") or True)
    try:
        ws.stop_monitoring()
        assert entered.is_set() and worker.is_alive()
        assert calls == []
        with pytest.raises(WorkstationError):
            ws.start_monitoring()
        assert ws.backend is backend
    finally:
        released.set()
        worker.join(2)
    assert calls == ["closed", "safe"]
    ws.start_monitoring()
    wait(lambda: ws.sample_index > 0)


def test_partial_ni_write_reports_error():
    from types import SimpleNamespace
    from lda.hardware.base import HardwareError
    from lda.hardware.ni_daq import NIDAQBackend
    backend = NIDAQBackend(default_profile())
    backend.ao_task = object()
    backend.writer = SimpleNamespace(write_many_sample=lambda data, timeout: 7)
    with pytest.raises(HardwareError):
        backend.write_ao(np.ones((1, 10)))
    assert backend._ao_written == 7


def test_segmented_output_fault_marks_only_overlapping_files(ws, monkeypatch):
    ws.record_options.mode = "segmented"
    ws.record_options.duration_s = .03
    ws.record_options.repeat_count = 20
    ws.start_recording("DT")
    s = ws.recording.active

    # Force the last AI block to span multiple file boundaries beyond the AO tail.
    def read_ai(timeout):
        time.sleep(.01)
        return np.ones((2, 7200))
    monkeypatch.setattr(ws.backend, "ao_backlog", lambda: ws.output.lead)
    monkeypatch.setattr(ws.backend, "read", read_ai)
    wait(lambda: not ws.monitoring and finished(ws), timeout=2)
    assert s.integrity == "command_missing"
    covered = []
    for path in s.series.paths:
        with RecordingFile(path) as f:
            cmd = f.read(f.channel("Command/Voltage Command"), physical=False)
            missing = np.flatnonzero(np.isnan(cmd))
            if missing.size:
                interval = (f.props["command_missing_start_sample"], f.props["command_missing_end_sample"])
                assert interval == (f.start_sample + missing[0], f.start_sample + len(cmd))
                covered.append(interval)
            else:
                assert f.status == "completed"
                assert "command_missing_start_sample" not in f.props
    assert len(covered) >= 2
    assert all(left[1] == right[0] for left, right in zip(covered, covered[1:]))


def test_creating_the_file_does_not_hold_the_acquisition_thread(ws, monkeypatch):
    """A slow disk while the TDMS file is created must not stall the DAQ loop past the AO lead."""
    from lda.storage.tdms_writer import TdmsSessionWriter
    slow_open = TdmsSessionWriter.open

    def open_slowly(self):
        time.sleep(0.4)                       # four times the 100 ms AO lead of this fixture
        slow_open(self)

    monkeypatch.setattr(TdmsSessionWriter, "open", open_slowly)
    wait(lambda: ws.sample_index > 2000)
    ws.acquisition.stats["max_gap_ms"] = 0.0
    ws.start_recording("IV")
    wait(lambda: ws.recording.active and ws.recording.active.queued_samples > RATE * 0.1)
    assert ws.acquisition.stats["max_gap_ms"] < 200
    assert ws.acquisition.error is None
    ws.stop_recording()
    wait(lambda: finished(ws), ws=ws)
    with RecordingFile(ws.recording.last_session.path) as r:
        assert r.status == "completed" and r.props["integrity"] == "ok"


def test_later_series_files_carry_the_gain_in_effect_at_their_start(ws, tmp_path):
    """After a gain change, every following file of a series must convert correctly: from its channel
    properties alone (external readers), and even when it was never finalized (crash, power loss)."""
    import shutil
    ws.record_options.mode = "segmented"
    ws.record_options.duration_s = 0.5
    ws.record_options.repeat_count = 3
    wait(lambda: ws.sample_index > 2000)
    ws.start_recording("IV")
    s = ws.recording.last_session
    wait(lambda: s.queued_samples > RATE * 0.15)
    ws.set_amplifier(alpha=10.0)                                   # 1000 -> 100 pA/V during file 1
    wait(lambda: s.series.writer_index == 1 and s.writer.samples > 0)
    crashed = tmp_path / "second-file-as-left-by-a-crash.tdms"
    shutil.copy(s.series.paths[1], crashed)
    wait(lambda: finished(ws), ws=ws)

    def current(r):
        return next(c for c in r.channels if c.group == "Raw" and c.props.get("role") == "Current")

    with RecordingFile(crashed) as r:
        assert r.status == "incomplete"
        cur = current(r)
        assert len(r.json_prop("calibration_json")) == 2           # the change is already in the open file
        assert r.read(cur, 0, 1)[0] == pytest.approx(100 * r.read(cur, 0, 1, physical=False)[0])
    scales, alphas = [], []
    for path in s.series.paths:
        with RecordingFile(path) as r:
            cur = current(r)
            scales.append(cur.props["scale"])
            md = r.json_prop("metadata_json")
            alphas.append((md["acquisition"]["alpha"], md["amplifier"]["alpha"]))
            channel = next(c for c in md["acquisition"]["channels"] if c["id"] == cur.props["channel_id"])
            assert channel["scale"] == cur.props["scale"]
            n = cur.length
            assert r.read(cur, n - 1, n)[0] == pytest.approx(100 * r.read(cur, n - 1, n, physical=False)[0])
    assert scales == [1000.0, 100.0, 100.0]
    assert alphas == [(1.0, 1.0), (10.0, 10.0), (10.0, 10.0)]


def test_unwritable_event_log_is_reported_kept_and_written_later(tmp_path, caplog):
    """A data folder that cannot be written must not lose events or protocol runs silently."""
    p = default_profile()
    w = Workstation(p, data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    w.experiment.metadata["experiment"]["id"] = "TestExp"
    w.experiment.journal_fallback = tmp_path / "fallback.jsonl"
    seen = []
    w.bus.subscribe("journal.unsaved", lambda _t, payload: seen.append(payload))
    w.experiment.claim_file("IV")
    (tmp_path / "data").rename(tmp_path / "offline")
    (tmp_path / "data").write_text("not a folder")                 # the data root is unavailable
    with caplog.at_level("ERROR"):
        w.add_event("Membrane formed", "first")
        w.add_event("Peptide added", "second")
        w.experiment.log_protocol_run({"run_id": "r1"})
    w.poll()
    assert w.experiment.unsaved_entries == 3
    assert any("Could not write" in rec.getMessage() for rec in caplog.records)
    assert seen[-1]["count"] == 3 and seen[-1]["message"]
    held = [json.loads(line) for line in (tmp_path / "fallback.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [json.loads(h["entry"]).get("type") for h in held] == ["Membrane formed", "Peptide added", None]

    (tmp_path / "data").unlink()                                   # the disk is back
    (tmp_path / "offline").rename(tmp_path / "data")
    assert w.experiment.retry_unsaved(force=True) == 0
    w.add_event("Note", "third")
    w.poll()
    assert seen[-1] == {"count": 0, "message": "", "recovered": 3}
    events = next((tmp_path / "data").rglob("events.jsonl"))
    assert [json.loads(line)["description"] for line in events.read_text(encoding="utf-8").splitlines()] == \
        ["first", "second", "third"]
    runs = next((tmp_path / "data").rglob("protocol_runs.jsonl"))
    assert json.loads(runs.read_text(encoding="utf-8"))["run_id"] == "r1"
    w.shutdown()


@pytest.fixture
def stepped_ws(tmp_path, monkeypatch):
    """Advance a synthetic sample clock in 1000-point reads, with two sink barriers."""
    from threading import Event
    from types import SimpleNamespace
    from lda.hardware.simulated_daq import SimulatedDAQ

    gate = SimpleNamespace(clock=0, ready=Event(), resume=Event(), held=Event(), begin=Event(),
                           entered=Event(), release=Event(), stopped=Event(), recorded=Event())
    read = SimulatedDAQ.read

    def tick(device, timeout):
        gate.clock += 1000
        return read(device, timeout)

    monkeypatch.setattr(SimulatedDAQ, "_elapsed_samples", lambda _: gate.clock)
    monkeypatch.setattr(SimulatedDAQ, "read", tick)
    p = default_profile()
    p.sample_rate = 50000
    w = Workstation(p, data_root=tmp_path / "data", library_dir=tmp_path / "lib")
    w.experiment.metadata["experiment"]["id"] = "TestExp"
    w.bus.subscribe("recording.finished", lambda *_: gate.recorded.set())
    w.bus.subscribe("acquisition.stopped", lambda _, data: (setattr(gate, "result", data), gate.stopped.set()))

    def sink(block):
        if block.end == 1000:
            gate.ready.set()
            assert gate.resume.wait(5)
        elif block.end == 30000:
            gate.held.set()
            assert gate.begin.wait(5)
        elif block.end >= 110000:
            w.acquisition._stop.set()

    w.acquisition.add_sink(sink)
    try:
        yield w, gate
    finally:
        gate.resume.set()
        gate.begin.set()
        gate.release.set()
        w.shutdown()


@pytest.mark.parametrize("case", ["manual", "protocol", "auto", "late_write"])
def test_rejected_ao_has_no_success_markers(stepped_ws, case):
    from lda.hardware.base import HardwareError

    w, gate = stepped_ws
    w.start_monitoring()
    assert gate.ready.wait(5)
    w.arm_output(True)
    if case != "auto":
        w.start_recording("DT")
    gate.resume.set()
    assert gate.held.wait(5)
    backend = w.backend
    attempts = []
    write = backend.write_ao

    def reject(data):
        attempts.append(backend.ao_backlog())
        gate.clock = backend._ao_written + 1
        if not hasattr(backend, "check_ao_backlog"):  # comparison with pre-fix simulator
            raise HardwareError("Simulated AO underflow")
        write(data)

    backend.write_ao = reject
    if case in ("protocol", "auto"):
        w.run_protocol(step_trial("ao_cmd", 100, .1, 0, record=True))
    else:
        w.set_output("ao_cmd", 100)
    if case != "late_write":
        gate.clock = backend._ao_written + 1
    gate.begin.set()
    assert gate.stopped.wait(5) and gate.recorded.wait(5)
    w.acquisition._thread.join(5)
    w.poll()
    assert not w.monitoring and not w.output.armed and gate.result["safe_output"]
    assert "Simulated AO underflow" in w.last_error
    assert any(w.last_error in e["description"] for e in w.experiment.events)
    with RecordingFile(w.recording.last_session.path) as f:
        assert f.status == "completed_with_issues" and f.props["integrity"] == "incomplete"
        assert f.props["stop_reason"] == "hardware error"
        assert (f.props["sample_count"] == 0) == (case == "auto")
        assert not [m for m in f.markers if m["kind"] in ("output_change", "protocol_start", "protocol_end", "protocol_aborted")]
    assert not any(e["type"] in ("Output changed", "Protocol started") for e in w.experiment.events)
    accepted = backend._ao_written
    assert w.output.write_index == w.acquisition.stats["ao_submitted"] == accepted
    assert np.isfinite(w.output.written(accepted-1, 1)).all()
    assert np.isnan(w.output.written(accepted, 10)).all()
    if case == "late_write":
        assert len(attempts) == 1 and attempts[0] > 0
    else:
        assert not attempts
    if case in ("auto", "protocol"):
        run = w.protocols.run
        assert run.state == ProtocolState.ERROR and run.start_sample is run.end_sample is None
        assert run.program.stream.position == 0 and not run.program.finished


def check_tdms(stepped_ws, actions, lead, duration, policy, value):
    w, gate = stepped_ws
    w.profile.ao_lead_ms = lead
    w.start_monitoring()
    assert gate.ready.wait(5)
    w.arm_output(True)
    w.start_recording("DT")
    w.set_output("ao_cmd", 60)
    gate.resume.set()
    assert gate.held.wait(5)
    assert w.output_value("ao_cmd") == pytest.approx(60)
    trial = step_trial("ao_cmd", 100, duration, value, record=False)
    trial.end_behavior = policy
    w.run_protocol(trial)
    run = w.protocols.run
    write = w.backend.write_ao
    changes = []
    w.bus.subscribe("output.changed", lambda _, data: changes.append((data["sample"], data["value"])))

    def pause(data):
        # Use the backend boundary, independent of when the engine advances its cursor.
        offset = w.backend._ao_written - start
        if offset == 0 and duration < .1:
            # Let AI reach the short protocol before requesting the second refill.
            w.output.min_chunk = 12000
        if offset < run.total <= offset + data.shape[1]:
            gate.c = w.backend._ao_written + data.shape[1]
            gate.entered.set()
            assert gate.release.wait(5)
            w.output.min_chunk = 250
        write(data)

    start = w.backend._ao_written
    w.backend.write_ao = pause
    gate.begin.set()
    try:
        assert gate.entered.wait(5) and run.state == ProtocolState.RUNNING
        for action in actions:
            {"D": lambda: w.arm_output(False), "A": lambda: w.arm_output(True),
             "T": w.stop_all, "U": w.stop_protocol}[action]()
        if "T" in actions:
            assert gate.recorded.wait(5)
        else:
            assert w.recording.active
    finally:
        gate.release.set()
    assert gate.stopped.wait(5)
    w.acquisition._thread.join(5)
    assert not gate.result["error"] and w.monitoring
    if "T" not in actions:
        w.stop_recording()
    assert gate.recorded.wait(5)
    w.poll()
    safe = bool(set(actions) & set("DT"))
    target = 0 if safe else value
    e = start + run.total
    assert run.end_sample == e and gate.c > e
    assert w.output.hold_value("ao_cmd") == target
    assert changes == ([(gate.c, 0)] if safe else [])
    np.testing.assert_allclose(w.output.written(gate.c, 5000), target/100)
    s = w.recording.last_session
    log = next(s.path.parent.parent.rglob("protocol_runs.jsonl"))
    assert json.loads(log.read_text().splitlines()[-1])["state"] == ("Aborted" if safe else "Completed")
    with RecordingFile(s.path) as f:
        ends = [m for m in f.markers if m["kind"] in ("protocol_end", "protocol_aborted")]
        assert sum(m["kind"] == "protocol_start" for m in f.markers) == 1
        if "T" in actions:
            assert f.props["stop_reason"] == "stop all" and not ends
            return
        assert len(ends) == 1 and ends[0]["sample"] == e and ends[0]["final_value"] == target
        assert ends[0]["kind"] == ("protocol_aborted" if safe else "protocol_end")
        cmd = f.read(f.channel("Command/Voltage Command"))
        i, j = e-s.start_sample, gate.c-s.start_sample
        np.testing.assert_allclose(cmd[i:j], value)
        k = j if safe else i
        assert len(cmd) >= k+5000
        np.testing.assert_allclose(cmd[k:k+5000], target)
        if safe:
            assert [(m["sample"], m["value"]) for m in f.markers if m["kind"] == "output_change"][-1] == (gate.c, 0)


@pytest.mark.parametrize("actions", ["", "U"])
@pytest.mark.parametrize("duration,policy,value", [(.557, "zero", 0), (.557, "defined", 25), (.057, "defined", 0)])
def test_workstation_late_stop_tdms(stepped_ws, actions, duration, policy, value):
    check_tdms(stepped_ws, actions, 250, duration, policy, value)


@pytest.mark.parametrize("actions", ["D", "DA", "DUA", "TUA"])
@pytest.mark.parametrize("lead,duration", [(250, .557), (500, .757)])
def test_workstation_safety_tdms(stepped_ws, actions, lead, duration):
    check_tdms(stepped_ws, actions, lead, duration, "defined", 25)


@pytest.mark.parametrize("action", ["U", "D"])
@pytest.mark.parametrize("pre", [0, 1000])
def test_zero_length_owned_run_keeps_both_markers(stepped_ws, action, pre):
    w, gate = stepped_ws
    w.record_options.pre_record_s = pre / 50000
    w.start_monitoring()
    assert gate.ready.wait(5)
    w.arm_output(True)
    w.set_output("ao_cmd", 60)
    trial = step_trial("ao_cmd", 100, .1, 25, record=True)
    trial.end_behavior = "previous"
    w.run_protocol(trial)
    if action == "U":
        w.stop_protocol()
    else:
        w.arm_output(False)
        w.arm_output(True)
        with pytest.raises(WorkstationError, match="Safe output pending"):
            w.set_output("ao_cmd", 10)
        assert "Safe output pending" in w.zero_outputs()[0]
        with pytest.raises(WorkstationError, match="Safe output pending"):
            w.run_protocol(trial)
    gate.begin.set()
    gate.resume.set()
    assert gate.recorded.wait(5) and gate.stopped.wait(5)
    w.acquisition._thread.join(5)
    w.poll()
    run = w.protocols.run
    assert run.state == ProtocolState.ABORTED and run.start_sample == run.end_sample
    with RecordingFile(run.session.path) as f:
        assert f.props["sample_count"] == pre
        kinds = ["protocol_start", "protocol_aborted"]
        if action == "D":
            kinds.insert(0, "output_change")
            assert f.markers[0]["channel"] == "ao_cmd" and f.markers[0]["value"] == 0
        assert [(m["kind"], m["sample"], m["file_sample"]) for m in f.markers] == [
            (kind, run.start_sample, pre) for kind in kinds]
        assert f.markers[-1]["final_value"] == (60 if action == "U" else 0)


@pytest.mark.parametrize("timed", [False, True], ids=["fast_owned", "timed_boundary"])
def test_protocol_snapshot_precedes_output(stepped_ws, monkeypatch, timed):
    w, gate = stepped_ws
    w.start_monitoring()
    assert gate.ready.wait(5)
    w.arm_output(True)
    if timed:
        w.record_options.mode = "timed"
        w.record_options.duration_s = .020
        w.start_recording()
    attach = w.recording.attach_protocol

    def preempt_if_live(*args, **kwargs):
        # If registration has already exposed the program, the next AI read
        # can close the timed file before the control thread gets another turn.
        if w.output.busy:
            gate.resume.set()
            assert gate.recorded.wait(5)
        return attach(*args, **kwargs)

    monkeypatch.setattr(w.recording, "attach_protocol", preempt_if_live)
    run_id = w.run_protocol(step_trial("ao_cmd", 100, .010, 25, record=True))
    gate.resume.set()
    gate.begin.set()
    assert gate.recorded.wait(5) and gate.stopped.wait(5)
    w.acquisition._thread.join(5)
    with RecordingFile(w.recording.last_session.path) as f:
        assert f.props["sample_count"] == (1000 if timed else 500)
        assert [(m["kind"], m["run_id"]) for m in f.markers] == [
            ("protocol_start", run_id), ("protocol_end", run_id)]
        assert [p["run_id"] for p in f.json_prop("protocols_json")] == [run_id]


@pytest.mark.parametrize("manual", [False, True])
def test_protocol_snapshot_registration_rollback(stepped_ws, monkeypatch, manual):
    from lda.core.output import OutputError

    w, gate = stepped_ws
    w.start_monitoring()
    assert gate.ready.wait(5)
    w.arm_output(True)
    trial = step_trial("ao_cmd", 100, .010, 25, record=True)
    previous = []
    if manual:
        w.start_recording()
        previous.append(w.run_protocol(trial))
        gate.resume.set()
        assert gate.held.wait(5)
    attached = []

    def fail(program, **kwargs):
        attached.extend(p["run_id"] for p in w.recording.active.protocols)
        assert attached == [*previous, program.run_id]
        raise OutputError("registration rejected")

    monkeypatch.setattr(w.output, "start_program", fail)
    with pytest.raises(WorkstationError, match="registration rejected"):
        w.run_protocol(trial)
    if manual:
        assert w.recording.active is not None
        w.stop_recording()
    gate.resume.set()
    gate.begin.set()
    assert gate.recorded.wait(5) and gate.stopped.wait(5)
    w.acquisition._thread.join(5)
    with RecordingFile(w.recording.last_session.path) as f:
        assert [m["run_id"] for m in f.markers if m["kind"] == "protocol_start"] == previous
        assert [p["run_id"] for p in f.json_prop("protocols_json")] == previous
