"""AO state table. B is frozen at generation, C is the next writable block."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from lda.core.acquisition import AcquisitionEngine
from lda.core.event_bus import EventBus
from lda.core.models import ProtocolState
from lda.core.output import OutputEngine, OutputError
from lda.core.protocol_engine import ProtocolEngine, ProtocolError
from lda.hardware.base import HardwareError
from lda.hardware.config import default_profile
from lda.hardware.ni_daq import NIDAQBackend
from lda.protocols.models import step_trial

CID = "ao_cmd"
N = 200
POLICY = {"zero": 0, "defined": 25, "previous": 60, "hold": 100}
PHASES = ["before", "generated", "writer", "accepted", "committed", "reject"]


class Rig:
    def __init__(self, second=False):
        profile = default_profile()
        profile.sample_rate, profile.ao_lead_ms, profile.ring_seconds = 10000, 100, 1
        profile.outputs()[0].safe_value = -5
        if second:
            profile.channels.append(replace(profile.outputs()[0], id="other"))
        bus = EventBus()
        self.changes, self.markers = [], []
        bus.subscribe("output.changed", lambda _, d: self.changes.append((d["channel"], d["sample"], d["value"])))
        self.output = OutputEngine(bus)
        self.output.configure(profile)
        self.output.arm()
        self.output.set_hold(CID, 60)
        self.write_ao = lambda data: None
        self.advance()
        self.changes.clear()
        recorder = SimpleNamespace(active=None, add_marker=lambda *args: self.markers.append(args))
        self.engine = ProtocolEngine(bus, self.output, recorder)
        self.engine.configure(profile)

    def advance(self):
        self.output.service(self, self.output.lead - N)

    def start(self, samples=5*N, policy="previous"):
        trial = step_trial(CID, 100, samples / self.output.rate, 25, record=False)
        trial.end_behavior = policy
        return self.engine.start(trial, True, None, None)

    def requests(self, actions):
        for i, action in enumerate(actions):
            if action == "A":
                self.output.arm()
            elif action == "U":
                self.engine.stop()
            elif action in "DT":
                self.output.disarm("stop all" if action == "T" else "disarm")
            elif action == "M":
                self.output.set_hold(CID, 30 + i)
            elif action == "P":
                self.start()
            else:
                raise AssertionError(action)

    def interleave(self, phase, control):
        if phase == "before":
            control()
            self.advance()
            return
        entered, release = Event(), Event()
        name = {"generated": "_generate", "accepted": "_commit", "committed": "_notify"}.get(phase)
        obj, attr = (self.output, name) if name else (self, "write_ao")
        original = getattr(obj, attr)

        def pause(*args, **kwargs):
            if phase == "generated":
                result = original(*args, **kwargs)
            entered.set()
            assert release.wait(5), "request blocked behind writer"
            if phase == "reject":
                raise HardwareError("reject")
            return result if phase == "generated" else original(*args, **kwargs)

        setattr(obj, attr, pause)
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.advance)
            try:
                assert entered.wait(5)
                control()
            finally:
                release.set()
                setattr(obj, attr, original)
            if phase == "reject":
                with pytest.raises(HardwareError, match="reject"):
                    job.result()
            else:
                job.result()


def check_final(phase, policy, tail, actions, early=""):
    r = Rig()
    out = r.output
    run = r.start(2*N-tail, policy)
    r.advance()
    b = out.write_index
    r.engine.on_block(SimpleNamespace(end=b))
    assert run.state == ProtocolState.RUNNING
    r.requests(early)

    def control():
        for action in actions:
            if action == "P" or (action == "M" and (phase != "committed" or actions != "M")):
                with pytest.raises((ProtocolError, OutputError)):
                    r.requests(action)
            else:
                r.requests(action)

    r.interleave(phase, control)
    assert run.state.active
    if phase == "committed" and not early:
        assert run.state == ProtocolState.RUNNING
    seq = early + actions
    safety = "T" in seq or "D" in seq
    assert out.armed == (seq.rfind("A") >= max(seq.rfind("D"), seq.rfind("T")))
    assert r.markers[0][0:2] == (b-N, "protocol_start")
    if phase == "reject":
        assert len(r.markers) == 1 and not r.changes
        assert out.write_index == b and np.isnan(out.written(b, N)).all()
        assert not run.program.finished and run.program.stream.position == N
        return
    before = early + (actions if phase == "before" else "")
    safe_before = bool(set(before) & set("DT"))
    early_stop = safe_before or "U" in before
    natural = POLICY[policy]
    ordinary = -5 if policy == "hold" else natural
    frozen = -5 if safe_before else ordinary if early_stop else natural
    wave = 0 if early_stop else N-tail
    expected = np.r_[np.full(wave, 100), np.full(N-wave, frozen)]
    np.testing.assert_allclose(out.written(b, N)[0], expected/100)
    override = safety and phase != "committed"
    aborted = early_stop or override
    final = -5 if override else frozen
    end = b + wave
    assert len(r.markers) == 2
    sample, kind, _, data = r.markers[-1]
    assert sample == end == run.end_sample and data == {"run_id": run.run_id, "final_value": final}
    assert kind == ("protocol_aborted" if aborted else "protocol_end")
    reason = ("stop all" if "T" in seq else "disarm") if override else "user" if early_stop else None
    assert run.program.abort_reason == reason
    manual = actions == "M" and phase == "committed"
    hold = -5 if safety else 30 if manual else final
    assert out.hold_value(CID) == hold
    r.advance()
    np.testing.assert_allclose(out.written(b+N, N), hold/100)
    assert r.changes == ([(CID, b if safe_before else b+N, hold)] if safety or manual else [])
    r.engine.on_block(SimpleNamespace(end=end))
    assert run.state == (ProtocolState.ABORTED if aborted else ProtocolState.COMPLETED)
    assert len(r.markers) == 2
    r.engine.stop()
    assert not run.state.active


@pytest.mark.parametrize("policy", POLICY)
@pytest.mark.parametrize("tail", [0, 17])
@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("actions", ["", "U", "D", "T", "A", "M", "P"])
def test_final_write_policy(phase, policy, tail, actions):
    check_final(phase, policy, tail, actions)


def expand_requests(words):
    return sorted({word.replace("Q", q) for word in words.split() for q in "DT"})


MULTI = expand_requests("UA AU UU QU UQ QA AQ DD DT TD TT QUA QAU UQA UAQ AQU AUQ QAM QAP")
MULTI += [q+"M"+p for q in "DT" for p in "DT"]


@pytest.mark.parametrize("policy", POLICY)
@pytest.mark.parametrize("tail", [0, 17])
@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("actions", MULTI)
def test_safety_latch_permutations(phase, policy, tail, actions):
    check_final(phase, policy, tail, actions)


@pytest.mark.parametrize("q", "DT")
@pytest.mark.parametrize("policy", POLICY)
def test_cross_window(q, policy):
    for phase in ("writer", "committed"):
        check_final(phase, policy, 17, q+"A", "U")
    check_final("writer", policy, 17, "UA", q)


@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("actions", [""] + expand_requests("A AA U UA AU Q QU UQ QA QUA QAU UQA UAQ AQU AUQ M P MP PM"))
def test_nonfinal_stop_boundary(phase, actions):
    r = Rig()
    run = r.start()
    r.advance()
    b = r.output.write_index
    r.engine.on_block(SimpleNamespace(end=b))

    def control():
        for action in actions:
            if action in "MP":
                with pytest.raises((ProtocolError, OutputError)):
                    r.requests(action)
            else:
                r.requests(action)

    r.interleave(phase, control)
    if phase == "reject":
        assert r.output.write_index == b and len(r.markers) == 1 and not r.changes
        return
    t = b if phase == "before" else b+N
    safe = bool(set(actions) & set("DT"))
    stop = safe or "U" in actions
    assert len(r.markers) == 1 + int(stop and t == b)
    r.advance()
    r.engine.on_block(SimpleNamespace(end=b+2*N))
    if t > b:
        np.testing.assert_allclose(r.output.written(b, N), 1)
    target = -5 if safe else 60
    np.testing.assert_allclose(r.output.written(t, b+2*N-t), target/100 if stop else 1)
    assert r.output.hold_value(CID) == target
    assert r.changes == ([(CID, t, -5)] if safe else [])
    assert run.state == (ProtocolState.ABORTED if stop else ProtocolState.RUNNING)
    assert len(r.markers) == 1 + int(stop)
    if stop:
        assert r.markers[-1][:2] == (t, "protocol_aborted")
        assert r.markers[-1][3]["final_value"] == target


@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("actions", expand_requests("U A M AM MM P AP PM MP Q MQ QA QAM QAP PQ PQA"))
def test_pending_order_and_run_epoch(phase, actions):
    r = Rig()
    out = r.output
    b = out.write_index
    t = b if phase == "before" else b+N

    def control():
        if actions in ("DAM", "TAM", "DAP", "TAP", "PM"):
            r.requests(actions[:-1])
            with pytest.raises((ProtocolError, OutputError), match="pending" if actions != "PM" else "driving"):
                r.requests(actions[-1])
        else:
            r.requests(actions)

    r.interleave(phase, control)
    if phase == "reject":
        assert out.write_index == b and not r.changes and not r.markers
        return
    if t > b:
        np.testing.assert_allclose(out.written(b, N), .6)
        r.advance()
    safe = bool(set(actions) & set("DT"))
    prog = actions.startswith("P") or actions in ("AP", "MP")
    manual = "M" in actions and not safe and not prog
    hold = -5 if safe else 30 + actions.rfind("M") if manual else 30 if actions == "MP" else 60
    assert out.hold_value(CID) == hold
    np.testing.assert_allclose(out.written(t, N), 1 if prog and not safe else hold/100)
    assert r.changes == ([(CID, t, hold)] if safe or manual else [])
    assert [m[:2] for m in r.markers] == ([(t, "protocol_start")] * prog + [(t, "protocol_aborted")] * (prog and safe))
    if prog:
        old = r.engine.run
        assert old.program.prev_value == (30 if actions == "MP" else 60)
        r.engine.on_block(SimpleNamespace(end=t+N))
        assert old.state == (ProtocolState.ABORTED if safe else ProtocolState.RUNNING)
    if safe:
        out.arm()
        new = r.start()
        r.advance()
        assert not new.program.finished and new.program.abort_reason is None


@pytest.mark.parametrize("action", ["M", "P", "D"])
def test_pending_during_manual_write(action):
    r = Rig(second=True)
    r.output.set_hold(CID, 45)
    b = r.output.write_index
    r.interleave("writer", lambda: r.requests(action))
    if action == "P":
        r.output.set_hold("other", 15)
    r.advance()
    assert r.changes[0] == (CID, b, 45)
    assert r.changes[1] == ("other" if action == "P" else CID, b+N, {"P": 15, "M": 30, "D": -5}[action])


def acquisition_rig():
    p = default_profile()
    p.sample_rate, p.ao_lead_ms = 10000, 100
    out = OutputEngine(EventBus())
    out.configure(p)
    return out, AcquisitionEngine(out.bus), NIDAQBackend(p)


def ni_write_error(accepted, requested):
    if accepted is None:
        return "AO write failed: reject"
    return f"Partial AO write: driver accepted {accepted} of {requested} samples per channel."


@pytest.mark.parametrize("release_error", [False, True])
@pytest.mark.parametrize("accepted", [None, 0, 7, 1000])
def test_failed_start_reports_confirmed_preload(accepted, release_error):
    out, acq, backend = acquisition_rig()
    calls = []

    def writer(data, timeout):
        calls.append((data.shape[1], timeout))
        if accepted is None:
            raise RuntimeError("reject")
        return accepted

    def start(data):
        backend.ao_task = object()
        backend.writer = SimpleNamespace(write_many_sample=writer)
        backend.write_ao(data)
        raise HardwareError("clock")

    def stop():
        if release_error:
            raise HardwareError("release")

    backend.start, backend.stop = start, stop
    with pytest.raises(HardwareError) as error:
        acq.start(backend, out.profile, out)
    assert str(error.value) == ("clock" if accepted == 1000 else ni_write_error(accepted, 1000))
    assert not acq.worker_alive and calls == [(1000, 1.0)]
    assert bool(acq.release_error) == release_error
    assert acq.stats["ao_generated"] is None
    assert acq.stats["ao_submitted"] == out.write_index == backend._ao_written == (accepted or 0)
    assert np.isnan(out.written(out.write_index, 1)).all()


@pytest.mark.parametrize("release_error", [False, True])
@pytest.mark.parametrize("accepted", [200, 7, 0, None])
def test_ni_runtime_prefix(accepted, release_error):
    out, acq, backend = acquisition_rig()
    starts, pointers, order, timeouts = [], [], [], []
    stream = SimpleNamespace(total_samp_per_chan_generated=200)
    backend.ao_task = SimpleNamespace(out_stream=stream)

    def writer(data, timeout):
        timeouts.append(timeout)
        starts.append(backend._ao_written)
        pointers.append(out.write_index)
        if len(starts) < 3:
            return data.shape[1]
        acq._stop.set()
        if accepted is None:
            raise RuntimeError("reject")
        return accepted

    def read(timeout):
        stream.total_samp_per_chan_generated = 400
        return np.zeros((2, 400))

    def stop():
        order.append("stop")
        if release_error:
            raise HardwareError("release")

    backend.writer = SimpleNamespace(write_many_sample=writer)
    backend.start, backend.read, backend.stop = backend.write_ao, read, stop
    backend.emergency_safe = lambda raw: order.append("safe") or True
    for event in ("fault", "error", "stopped"):
        out.bus.subscribe("acquisition."+event, lambda topic, _: order.append(topic.split(".")[-1]))
    acq.start(backend, out.profile, out)
    acq._thread.join(5)
    assert not acq.worker_alive and starts == pointers == [0, 1000, 1200]
    assert timeouts == [1.0, 1.0, 1.0]
    assert acq.error == (None if accepted == 200 else ni_write_error(accepted, 200))
    end = 1200 + (accepted or 0)
    assert out.write_index == acq.stats["ao_submitted"] == backend._ao_written == end
    assert np.isfinite(out.written(0, end)).all() and np.isnan(out.written(end, 1)).all()
    cleanup = ["stop"] if release_error else ["stop", "safe"]
    assert order == (cleanup + ["stopped"] if accepted == 200 else ["fault", *cleanup, "error", "stopped"])


@pytest.mark.parametrize("action", ["U", "DUA", ""])
def test_failed_boundary_after_start(action):
    r = Rig()
    run = r.start(3*N)
    r.advance()
    r.interleave("writer", lambda: r.requests(action))
    b = r.output.write_index
    r.ao_samples_written = b+7
    r.interleave("reject", lambda: None)
    assert r.output.write_index == b+7 and run.program.stream.position == 2*N
    assert len(r.markers) == 1 and not r.changes
    r.engine.fail("short", b-1)
    assert run.state == ProtocolState.ERROR
    assert r.markers[-1][:2] == (b-1, "protocol_aborted")
    assert r.markers[-1][3] == {"run_id": run.run_id, "reason": "short"}


def test_safety_pending_until_whole_block_and_new_run_isolated():
    r = Rig()
    old = r.start()
    r.output.disarm()  # default reason "user" must still select safety
    r.output.arm()

    def check():
        with pytest.raises(OutputError, match="pending"):
            r.output.set_hold(CID, 1)
        with pytest.raises(ProtocolError, match="pending"):
            r.start()
        with pytest.raises(OutputError, match="busy"):
            r.advance()
        with pytest.raises(OutputError, match="progress"):
            r.output.configure(r.output.profile)

    r.interleave("accepted", check)
    assert old.program.aborted and old.program.final_value == -5
    assert not r.output.safety_pending
    with pytest.raises(ProtocolError, match="running"):
        r.start()
    r.engine.on_block(SimpleNamespace(end=r.output.write_index))
    new = r.start()
    old.program.on_start(old.program)
    old.program.on_end(old.program)
    r.engine.stop("recording error", run_id=old.run_id)
    assert new.state == ProtocolState.PREPARING and not new.program.stop_seq
    assert len(r.markers) == 2


def test_repeated_requests_only_upgrade_stop():
    r = Rig()
    p = r.start().program
    r.requests("U")
    user = p.stop_seq
    r.requests("D")
    safe = p.stop_seq
    r.requests("DUA")
    assert p.stop_seq == safe > user > 0
    r.requests("T")
    highest = p.stop_seq
    r.requests("TDUA")
    assert p.stop_seq == highest > safe and p.abort_reason == "stop all"
    r.advance()
    assert r.changes == [(CID, N, -5)]


def test_failed_safety_block_preserves_aborted_notification():
    r = Rig()
    run = r.start(2*N-17)
    r.advance()
    r.interleave("writer", lambda: r.requests("DUA"))
    assert r.markers[-1][:2] == (3*N-17, "protocol_aborted")
    assert r.markers[-1][3]["final_value"] == -5
    r.interleave("reject", lambda: None)
    assert not r.changes and len(r.markers) == 2
    assert run.program.finished and r.output.safety_pending
    with pytest.raises(OutputError, match="failed"):
        r.output.arm()
    r.output.fault()
    assert not r.output.armed and not r.output.safety_pending
    assert r.output.hold_value(CID) == -5


def test_preview_and_unconfirmed_prefix():
    r = Rig()
    run = r.start()
    assert np.isfinite(r.output.initial_block()).all()
    assert run.program.stream.position == 0 and not r.markers
    r.ao_samples_written = r.output.write_index + N + 1
    r.interleave("reject", lambda: None)
    assert r.output.write_index == N and not r.markers
    assert np.isnan(r.output.written(N, N)).all()
