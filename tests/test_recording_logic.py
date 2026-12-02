"""End-to-end tests of Monitoring / Recording / Protocol independence (Simulation backend)."""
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
        n = f.channels[0].length
        assert n == s.end_sample - s.start_sample
        assert f.props["sample_count"] == n
        assert {c.group for c in f.channels} == {"Raw", "Command"}
    assert s.path.name == "IV-001-SIM.tdms"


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
        vm = f.read(f.channel("Raw/Membrane Voltage"))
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
    assert s.path.name == "IV-002-SIM.tdms"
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
