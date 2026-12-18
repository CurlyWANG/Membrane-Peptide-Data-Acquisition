"""Step 1 is display only. Never open a hardware device."""
from ast import literal_eval
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import numpy as np
import pytest

from lda.core.telegraph import Decoder, SettingsMonitor
from lda.core.workstation import Workstation, WorkstationError
from lda.hardware import ni_daq
from lda.hardware.config import HardwareProfile, TelegraphConfig, TelegraphLine, default_profile
from lda.hardware.simulated_daq import SimulatedDAQ
from lda.reports.experiment import generate_report
from lda.storage.tdms_reader import RecordingFile
from tools.dev.report_conditions import extract
from tests.test_recording_logic import stepped_ws, wait


def profile(gain=True, frequency=True, auto=True):
    p = default_profile()
    p.telegraph = TelegraphConfig(TelegraphLine(gain, "ai2"), TelegraphLine(frequency, "ai3"))
    p.amplifier.auto_scale = auto
    return p


@pytest.mark.parametrize("key,step,values", [
    ("tg_gain", .5, [.05, .1, .2, .5, 1, 2, 5, 10, 20, 50, 100, 200, 500]),
    ("tg_frequency", 2, [1, 2, 5, 10, 100]),
])
def test_levels_and_boundaries(key, step, values):
    channel = profile().acquisition_profile().channel(key)
    for i, value in enumerate(values, 1):
        d = Decoder(channel, 50000)
        d.feed(np.full(999, step*i - .1))
        assert d.reading.status == "waiting"
        d.feed(np.array([step*i + .1]))
        assert d.reading.value == value
        d.feed(np.array([step*i]))
        assert d.reading.value == value
        d.feed(np.array([np.nan, np.inf, -10, step*i + .1001]))
        assert d.reading.status == "transition"
        d.feed(np.full(1000, step*i))
        assert d.reading.value == value and not d.changes
        d.feed(np.resize([0., -10., np.nan, 1.75], 4999))
        assert d.reading.status == "transition"
        d.feed(np.zeros(1))
        assert d.reading.reason == "timeout"
        d.feed(np.full(999, step*i))
        assert d.reading.status == "fallback"
        d.feed(np.array([step*i]))
        assert d.reading.value == value and len(d.changes) == 1


def test_chatter_and_recovery_on_left_boundary():
    d = Decoder(profile().setting_inputs()[0], 1000)
    d.feed(np.zeros(99))
    assert d.reading.status == "waiting"
    d.feed(np.array([10.]))
    assert d.reading.reason == "timeout"
    for i in range(6):
        d.feed(np.full(20, (i+1)*.5))
        assert d.reading.status == "stable"
    d.feed(np.full(20, 3.5))
    assert d.reading.reason == "chatter"
    assert d.last_alarm == (239, "chatter")
    d.feed(np.full(919, 3.5))
    assert d.reading.status == "fallback"
    d.feed(np.array([3.5]))
    assert d.reading.value == 5 and len(d.changes) == 5


def test_simulation_schedule_and_independent_saturation():
    p = profile()
    expanded = p.acquisition_profile()
    d = SimulatedDAQ(expanded)
    d.settings_schedule["tg_frequency"] = [(k*1000, v) for k, v in enumerate([2, 4, 6, 8, 10])]
    d.settings_schedule["tg_gain"] = [(0, None), (5000, 4.)]
    d.start(np.zeros((1, 6000)))
    mon = SettingsMonitor(p, expanded)
    for k, expected in enumerate([1, 2, 5, 10, 100, 100]):
        rows = d._synthesize(k*1000, 1000, np.zeros((1, 1000)))
        rows[0] = 10.
        mon.split(rows)
        assert mon.snapshot["tg_frequency"].value == expected
        if k == 4:
            assert mon.snapshot["tg_gain"].reason == "timeout"
    assert mon.snapshot["tg_gain"].value == 10
    d.stop()


@pytest.mark.parametrize("gain,frequency,auto", [
    (False, False, True), (True, False, True), (False, True, True), (True, True, True),
    (True, True, False), (True, False, False)])
def test_series_and_manual_snapshot(stepped_ws, gain, frequency, auto, tmp_path):
    w, gate = stepped_ws
    p = profile(gain, frequency, auto)
    if not auto:
        p.channel("ai_im").scale = 73.
    w.set_profile(p)
    w.start_monitoring()
    assert gate.ready.wait(5)
    extra = [c.id for c in p.setting_inputs()]
    assert extra == (["tg_gain"] if gain and auto else []) + (["tg_frequency"] if frequency else [])
    assert (w.profile is not p) == bool(extra)
    assert w.manual_profile is p
    assert [c.id for c in w.backend.inputs] == ["ai_vm", "ai_im"] + extra
    assert len(w.profile.inputs()) == 2
    assert w.acquisition.ring.last(1)[1].shape == (3, 1)
    if extra:
        assert w.profile.channel("ai_im") is not p.channel("ai_im")
        assert set(w.acquisition.settings_monitor.snapshot) == set(extra)
        w.acquisition._check_saturation(w.acquisition.settings_monitor.split(
            np.repeat([[10.], [0.]] + [[9.99]]*len(extra), 1000, axis=1)))
        assert w.acquisition.stats["saturated"] == {"Voltage"}
    w.arm_output(True)
    w.set_output("ao_cmd", 40.)
    w.record_options.mode = "segmented"
    w.record_options.duration_s = .8
    w.record_options.repeat_count = 2
    w.start_recording()
    s = w.recording.last_session
    gate.resume.set()
    assert gate.held.wait(5)
    w.set_amplifier(alpha=2., beta=.1, filter_khz=2.)
    assert w.profile.amplifier == p.amplifier
    assert w.profile.channel("ai_im").scale == p.channel("ai_im").scale
    if not auto:
        assert w.profile.channel("ai_im").scale == 73.
    gate.begin.set()
    assert gate.recorded.wait(5)
    w.acquisition._thread.join(5)
    assert not w.acquisition.error
    w.stop_monitoring()
    assert w.profile is p and w.acquisition.settings_monitor is None
    assert len(s.series.paths) == 2
    for i, path in enumerate(s.series.paths):
        with RecordingFile(path) as f:
            hw, md = f.json_prop("hardware_json"), f.json_prop("metadata_json")
            assert set(hw.get("telegraph", {})) == {key[3:] for key in extra}
            assert "telegraph" not in md and "tg_" not in json.dumps(md)
            assert f.props["sync_status"] == "simulated"
            assert len(f.json_prop("calibration_json")) == 2
            assert len(f.channels) == 3
            cmd = next(c for c in f.channels if c.group == "Command")
            first = int(f.props["start_sample"])
            np.testing.assert_array_equal(f.read(cmd, physical=False), w.output.written(first, cmd.length)[0])
            if i:
                for key in ("acquisition", "amplifier"):
                    assert md[key]["filter_khz"] == 2
                    assert md[key]["alpha"] == 2
                    assert md[key]["beta"] == .1
            assert [m["kind"] for m in f.markers].count("amplifier_change") == (0 if i else 1)
            assert "telegraph" not in json.dumps(f.markers).lower()
    w.poll()
    assert not any("telegraph" in json.dumps(event).lower() for event in w.experiment.events)
    conditions = extract(generate_report(s.series.paths[0].parent.parent).read_text())
    assert len(conditions["recordings"]) == 2
    assert "telegraph" not in json.dumps(conditions).lower()
    p.sample_rate = 20000
    p.save(tmp_path/"p.json")
    loaded = HardwareProfile.load(tmp_path/"p.json")
    assert loaded == p and len(loaded.channels) == 3
    assert loaded.amplifier.alpha == 2 and loaded.amplifier.beta == .1


def test_failure_and_late_snapshot(tmp_path, monkeypatch):
    p = profile()
    w = Workstation(p, tmp_path, tmp_path/"lib")
    with monkeypatch.context() as m:
        m.setattr(SimulatedDAQ, "start", lambda *_: 1/0)
        with pytest.raises(WorkstationError):
            w.start_monitoring()
    assert w.profile is p and w.acquisition.settings_monitor is None
    w.start_monitoring()
    stale = w.acquisition.settings_monitor
    w.backend.inject_error()
    wait(lambda: not w.acquisition.worker_alive)
    assert w.restore_pending and w.profile is not p
    with pytest.raises(WorkstationError):
        w.set_amplifier(alpha=20)
    with pytest.raises(WorkstationError):
        w.set_profile(default_profile())
    with pytest.raises(WorkstationError):
        w.start_monitoring()
    assert p.amplifier.alpha == w.profile.amplifier.alpha == 1
    stale.split(np.zeros((4, 5000)))
    w.poll()
    assert w.profile is p and w.acquisition.settings_monitor is None
    w.shutdown()


@pytest.fixture
def driver(monkeypatch):
    """A fake driver with a call trace. No device discovery or NI tasks."""
    calls = []

    class Channels(dict):
        def add(self, physical, name_to_assign_to_channel, min_val, max_val, terminal_config=None):
            calls.append((physical, name_to_assign_to_channel, min_val, max_val, terminal_config))
            self[name_to_assign_to_channel] = NS(
                physical_channel=NS(name=physical), ai_rng_low=min_val, ai_rng_high=max_val,
                ao_min=min_val, ao_max=max_val, ao_dac_rng_low=-99, ao_dac_rng_high=99,
                ai_term_cfg=NS(name="DIFF" if terminal_config in ("Default", "Differential") else terminal_config))

        add_ai_voltage_chan = add_ao_voltage_chan = add

    class Task:
        def __init__(self, name):
            self.name = name
            self.ai_channels = self.ao_channels = Channels()
            self.in_stream, self.out_stream = NS(), NS()
            self.timing = NS(cfg_samp_clk_timing=self.cfg, ai_conv_src="Internal", ai_conv_rate=400000, ai_conv_max_rate=500000)

        def cfg(self, rate, **kw):
            calls.append((self.name, rate, kw))
            self.in_stream.channels_to_read = NS(channel_names=list(self.ai_channels))
            self.timing.samp_clk_rate = rate
            self.timing.samp_clk_src = kw.get("source", "OnboardClock")

        def control(self, mode):
            calls.append((self.name, mode))

        @property
        def channel_names(self):
            calls.append("scan")
            return list(self.ai_channels)

        def start(self):
            calls.append(self.name)

    for k, v in dict(nidaqmx=NS(Task=Task), TaskMode=NS(TASK_COMMIT="commit"),
                     AcquisitionType=NS(CONTINUOUS="continuous"),
                     RegenerationMode=NS(DONT_ALLOW_REGENERATION=False), AnalogMultiChannelReader=lambda x: x,
                     AnalogMultiChannelWriter=lambda *a, **kw: NS(write_many_sample=lambda a, timeout: a.shape[1]),
                     _terminal=lambda name: name).items():
        monkeypatch.setattr(ni_daq, k, v, raising=False)
    return calls


@pytest.mark.parametrize("case", ["legacy", "mapped", "auto_off", "reclosed"])
def test_disabled(case, driver, tmp_path, monkeypatch):
    def forbidden(*a, **kw):
        pytest.fail("disabled extension called")

    p = default_profile()
    p.save(tmp_path/"a")
    HardwareProfile.load(tmp_path/"a").save(tmp_path/"b")
    assert (tmp_path/"a").read_bytes() == (tmp_path/"b").read_bytes()
    assert "telegraph" not in p.to_dict()
    if case != "legacy":
        p = profile(case == "auto_off", False, case != "auto_off")
    w = Workstation(p, tmp_path, tmp_path/"lib")
    if case == "reclosed":
        p.telegraph.frequency.enabled = True
        w.start_monitoring()
        w.stop_monitoring()
        p.telegraph.frequency.enabled = False
    monkeypatch.setattr(Decoder, "__init__", forbidden)
    monkeypatch.setattr(HardwareProfile, "wiring", forbidden)
    monkeypatch.setattr(ni_daq.NIDAQBackend, "_readback", forbidden)
    w.start_monitoring()
    assert w.profile is p and w.acquisition.settings_monitor is None
    assert w._root_props()["sync_status"] == "simulated"
    w.stop_monitoring()
    p.backend = "nidaqmx"
    w.device_simulated = False
    for flag in (True, False):
        p.sync_verified = flag
        props = w._root_props()
        assert props["sync_status"].startswith("verified" if flag else "unverified")
        assert "telegraph" not in props["hardware_json"]
    b = ni_daq.NIDAQBackend(p)
    b.start(np.zeros((1, 12500)))
    assert driver == [
        ("SimDev1/ai0", "ai_vm", -10., 10., "Default"),
        ("SimDev1/ai1", "ai_im", -10., 10., "Default"),
        ("LDA_AI", 50000., dict(sample_mode="continuous", samps_per_chan=100000)),
        ("SimDev1/ao0", "ao_cmd", -10., 10., None),
        ("LDA_AO", 50000., dict(source="/SimDev1/ai/SampleClock", sample_mode="continuous",
                                samps_per_chan=50000)), "LDA_AO", "LDA_AI"]


@pytest.mark.parametrize("bad", ["rate", "range", "scan", "terminal", "convert", "unknown", "partner",
                                 "ao_range", "ao_clock", "ai_clock", "serial", None])
def test_extended_preflight(driver, bad, monkeypatch):
    p = profile()
    p.backend = "nidaqmx"
    if bad == "partner":
        p.telegraph.gain = TelegraphLine(True, "ai8", "RSE")
    b = ni_daq.NIDAQBackend(p.acquisition_profile())
    b.device_info = SimulatedDAQ.discover()[0]
    check = b._readback

    def preflight():
        assert "LDA_AI" not in driver and "LDA_AO" not in driver
        ai = b.ai_task
        if bad == "rate":
            ai.timing.samp_clk_rate -= 1
        elif bad == "range":
            ai.ai_channels["ai_vm"].ai_rng_high = 5
        elif bad == "ao_range":
            b.ao_task.ao_channels["ao_cmd"].ao_min = -5
        elif bad == "ao_clock":
            b.ao_task.timing.samp_clk_src = "/Other/ai/SampleClock"
        elif bad == "ai_clock":
            ai.timing.samp_clk_src = "/Other/OnboardClock"
        elif bad == "serial":
            b.device_info.simulated = False
            b.device_info.serial = "0"
        elif bad == "scan":
            ai.ai_channels["ai_vm"] = ai.ai_channels.pop("ai_vm")
        elif bad == "terminal":
            ai.ai_channels["tg_gain"].ai_term_cfg.name = "NRSE"
        elif bad == "convert":
            ai.timing.ai_conv_rate = 100000
        elif bad == "unknown":
            del ai.timing.ai_conv_rate
        return check()

    monkeypatch.setattr(b, "_readback", preflight)
    if bad:
        with pytest.raises(ni_daq.HardwareError):
            b.start(np.zeros((1, 12500)))
        assert "LDA_AI" not in driver and "LDA_AO" not in driver
    else:
        b.start(np.zeros((1, 12500)))
        assert driver[-6:] == [("LDA_AI", "commit"), ("LDA_AO", "commit"), "scan", "scan", "LDA_AO", "LDA_AI"]
        assert b.readback["terminals"] == ["Differential"]*4


@pytest.mark.parametrize("source, accepted", [
    ("ai/SampleClockTimebase", True), ("/dEv1/AI/sampleCLOCKtimeBASE", True),
    ("/Dev1/PFI0", False), ("/Dev1/ao/SampleClock", False), ("/Other/ai/SampleClockTimebase", False),
])
def test_sample_clock_readback(driver, monkeypatch, caplog, source, accepted):
    p = profile()
    p.device = "Dev1"
    b = ni_daq.NIDAQBackend(p.acquisition_profile())
    b.device_info = SimulatedDAQ.discover()[0]
    check = b._readback
    caplog.set_level("INFO", logger=ni_daq.__name__)

    def preflight():
        b.ai_task.timing.samp_clk_src = source
        return check()

    monkeypatch.setattr(b, "_readback", preflight)
    if not accepted:
        with pytest.raises(ni_daq.HardwareError, match="Unexpected AI sample clock"):
            b.start(np.zeros((1, 12500)))
        assert "LDA_AI" not in driver and "LDA_AO" not in driver
    else:
        b.start(np.zeros((1, 12500)))
        assert driver[-2:] == ["LDA_AO", "LDA_AI"]
        assert b.readback["ai"] == "ai/sampleclocktimebase"
    prefix = "NI-DAQmx readback: "
    line, = [m for m in caplog.messages if m.startswith(prefix)]
    assert len(line.splitlines()) == 1
    data = literal_eval(line.removeprefix(prefix))
    assert (data["convert_source"], data["convert"], data["max_convert"]) == ("Internal", 400000, 500000)
    ai, ao = data["ai"], data["ao"]
    assert (ai["source"], ao["source"]) == (source, "/Dev1/ai/SampleClock")
    assert ai["rate"] == ao["rate"] == 50000
    assert ai["scan"] == ai["read_order"] == ["ai_vm", "ai_im", "tg_gain", "tg_frequency"]
    for i, key in enumerate(ai["scan"]):
        assert ai["channels"][key] == dict(physical=f"Dev1/ai{i}", low=-10, high=10, terminal="DIFF")
    assert ao["scan"] == ["ao_cmd"]
    assert ao["channels"]["ao_cmd"] == dict(physical="Dev1/ao0", low=-10, high=10)


def test_combined_readback_errors(driver, monkeypatch):
    p = profile()
    p.telegraph.gain = TelegraphLine(True, "ai8", "RSE")
    b = ni_daq.NIDAQBackend(p.acquisition_profile())
    b.device_info = SimulatedDAQ.discover()[0]
    b.device_info.simulated = False
    b.device_info.serial = "0"
    check = b._readback

    def preflight():
        ai = b.ai_task
        ai.timing.ai_conv_src = ""
        del ai.timing.ai_conv_rate
        ai.timing.samp_clk_src = "/SimDev1/PFI0"
        ai.in_stream.channels_to_read.channel_names.reverse()
        ai.ai_channels["ai_vm"].physical_channel.name = "SimDev1/ai7"
        ai.ai_channels["ai_vm"].ai_rng_high = 5
        ai.ai_channels["tg_frequency"].ai_term_cfg.name = "NRSE"
        b.ao_task.timing.samp_clk_rate -= 1
        b.ao_task.timing.samp_clk_src = "PFI1"
        b.ao_task.ao_channels["ao_cmd"].ao_min = -5
        return check()

    monkeypatch.setattr(b, "_readback", preflight)
    with pytest.raises(ni_daq.HardwareError) as exc:
        b.start(np.zeros((1, 12500)))
    for issue in ("conversion clock source", "ai_conv_rate", "Invalid AI rates", "serial number",
                  "Unexpected AI sample clock", "scan order", "physical channel", "range mismatch (",
                  "mismatched terminal", "ao sample rate", "AO clock", "differential ai0 uses ai8"):
        assert issue in str(exc.value)
    assert str(exc.value).count("range mismatch") == 2
    assert "LDA_AI" not in driver and "LDA_AO" not in driver


def test_ui_and_ao_rows(stepped_ws, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from lda.ui.dialogs.hardware_dialog import HardwareDialog
    from lda.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    w, gate = stepped_ws
    dlg = HardwareDialog(w)
    assert dlg._collect().telegraph is None
    for key, port in (("gain", "ai2"), ("frequency", "ai3")):
        switch, ai, _ = dlg.lines[key]
        assert not switch.isChecked() and ai.parentWidget().isHidden()
        switch.setChecked(True)
        assert not dlg._validate() and "mapping" in dlg.errors.text()
        ai.setText(port)
    dlg._accept()
    p = dlg.result_profile
    p.outputs()[0].display = True
    p.channels.append(replace(p.outputs()[0], id="aux", name="Aux", physical="ao1", display=False))
    w.set_profile(p)
    win = MainWindow(w, QSettings(str(tmp_path/"s.ini"), QSettings.IniFormat))
    win.quick.iv.channel.setCurrentIndex(1)
    assert win.quick.iv.channel_id == "aux"
    win.toggle_monitoring(True)
    assert gate.ready.wait(5)
    monitor = w.acquisition.settings_monitor
    try:
        assert win.measure.cur is w.profile.channel("ai_im")
        assert win.psd_tab.channel.count() == 2 and win.psd_tab.channel.currentIndex() == 1
        assert len(win.measure.raw_values) == 4 and win.plots.curves[1][1] == 2
        assert win.quick.iv.channel_id == "aux"
        assert win.quick_amp["alpha"].isEnabled() and win.amp_controls["beta"].isEnabled()
        win._update_ui()
        assert "Total gain from telegraph, β from settings" in win.strip_caption.text()
        # Distinct current, command and telegraph rows, 40 mV / 20 pA = 2 GΩ.
        raw = np.repeat([[0., 0.], [0., .02], [.5, .5], [10., 10.]], 10000, axis=1)
        ai = monitor.split(raw)
        w.acquisition.ring.append(1000, np.vstack([ai, np.repeat([0., .4], 10000), np.zeros(20000)]))
        win._update_ui()
        win.measure.update_values()
        win.psd_tab.refresh()
        assert win.psd_tab.last_key[-1] == 1
        assert win.psd_tab.filter_line.value() == pytest.approx(np.log10(5000))
        assert win.measure.raw_values[2].text() == "0.4000 V"
        assert "ΔV 40 mV, ΔI 20 pA" in win.measure.rows["r"].toolTip()
        assert "2" in win.measure.rows["r"].text() and "GΩ" in win.measure.rows["r"].text()
        for widget in (win.strip_caption, win.amp_summary, win.metadata_tab.amp_card.title, win.st["amp"]):
            assert "β mismatch" in widget.text() and "100 kHz inferred" in widget.text()
        monitor.split(np.zeros((4, 5000)))
        win._update_ui()
        assert win.strip_caption.text().count("timeout") == 2
    finally:
        gate.resume.set()
        gate.begin.set()
        w.acquisition._thread.join(5)
        win.toggle_monitoring(False)
        win.close()
    assert win.measure.cur is p.channel("ai_im") and win.quick_amp["alpha"].isEnabled()
    assert "timeout" not in win.strip_caption.text()
    assert win.quick.iv.channel_id == "aux"


def test_verification_bound_to_expanded_wiring_and_readback(tmp_path):
    p = profile()
    p.backend = "nidaqmx"
    p.sync_verified = True
    w = Workstation(p, tmp_path, tmp_path/"lib")
    w.backend = NS(readback=dict(serial="123", convert=400000))
    w.recording.extra_root = w._root_props()
    assert w.recording.extra_root["sync_status"] == "unverified"
    w._check_loopback()
    p.telegraph.verified = w.loopback_candidate
    p.save(tmp_path/"verified")
    w.profile = HardwareProfile.load(tmp_path/"verified")
    w._check_loopback()
    assert w.recording.extra_root["sync_status"].startswith("verified")
    for change in ("role", "order", "frequency", "gain", "clock", "rate", "terminal", "device"):
        w.profile = p.copy()
        w.backend.readback = dict(serial="123", convert=400000)
        if change == "role":
            w.profile.channels[0].role = "Custom"
        elif change == "order":
            w.profile.channels.reverse()
        elif change in ("frequency", "gain"):
            getattr(w.profile.telegraph, change).enabled = False
        elif change == "clock":
            w.backend.readback["convert"] -= 1
        elif change == "rate":
            w.profile.sample_rate -= 1
        elif change == "terminal":
            w.profile.channels[0].terminal = "RSE"
        else:
            w.backend.readback["serial"] = "321"
        w._check_loopback()
        assert w.recording.extra_root["sync_status"] == "unverified"
        assert w.profile.sync_verified
    w.profile.telegraph.gain.enabled = w.profile.telegraph.frequency.enabled = False
    assert w._root_props()["sync_status"].startswith("verified")


def test_prerecord_and_live_command(stepped_ws):
    w, gate = stepped_ws
    w.set_profile(profile())
    w.start_monitoring()
    assert gate.ready.wait(5)
    w.arm_output(True)
    w.set_output("ao_cmd", 40.)
    gate.resume.set()
    assert gate.held.wait(5)
    w.record_options.mode = "timed"
    w.record_options.pre_record_s = .5
    w.record_options.duration_s = .5
    w.start_recording()
    w.set_output("ao_cmd", -25.)
    gate.begin.set()
    assert gate.recorded.wait(5)
    with RecordingFile(w.recording.last_session.path) as rec:
        cmd = next(c for c in rec.channels if c.group == "Command")
        assert rec.props["start_sample"] == 5000 and cmd.length == 50000
        data = rec.read(cmd, physical=False)
        np.testing.assert_array_equal(data, w.output.written(5000, 50000)[0])
        assert set(data) == {0., .4, -.25}
        assert len(rec.json_prop("calibration_json")) == 1
        assert "telegraph" not in json.dumps(rec.markers).lower()


def test_dialog_confirmation_requires_this_wiring(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from lda.ui.dialogs import hardware_dialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(hardware_dialog, "discover", lambda _: SimulatedDAQ.discover())
    p = profile()
    p.backend, p.sync_verified = "nidaqmx", True
    w = Workstation(p, tmp_path, tmp_path/"lib")
    dlg = hardware_dialog.HardwareDialog(w)
    assert dlg.sync.isChecked() and not dlg.sync.isEnabled()
    assert dlg._validate(show_ok=True) and dlg.errors.objectName() == "muted"
    dlg.confirm.click()
    assert dlg.errors.objectName() == "errorText"
    assert not dlg.confirm.isChecked()
    w.loopback_candidate = dict(request=p.wiring(), actual=dict(serial="123"))
    dlg.confirm.click()
    assert dlg._collect().telegraph.verified == w.loopback_candidate
    dlg.inputs.rows[0]["role"].setCurrentText("Position")
    assert not dlg.confirm.isChecked() and dlg._collect().telegraph.verified is None
    for switch, _, _ in dlg.lines.values():
        switch.setChecked(False)
    assert dlg.sync.isEnabled() and dlg._collect().sync_verified
    dlg.close()


@pytest.mark.parametrize("tg", [{"gain": None}, {"frequency": None}, {"gain": None, "frequency": None}])
def test_null_line_is_disabled(tg):
    loaded = HardwareProfile.from_dict(dict(default_profile().to_dict(), telegraph=tg))
    assert loaded.telegraph == TelegraphConfig()
    assert loaded.setting_inputs() == []


def test_chatter_return_does_not_consume_a_slot():
    d = Decoder(profile().setting_inputs()[0], 1000)
    with np.errstate(all="raise"):
        d.feed(np.array([np.finfo(float).max, np.nan, np.inf]))
    d.feed(np.repeat(np.arange(.5, 4, .5), 20))
    assert d.reading.reason == "chatter"
    changes = list(d.changes)
    alarm = d.last_alarm
    for _ in range(3):
        d.feed(np.full(19, 2.5))
        d.feed(np.full(20, 3.5))
        assert list(d.changes) == changes and d.last_alarm == alarm
    # One expired entry leaves exactly five in the window. A recovery
    # needs another slot, even when the input is back at the same level.
    d.feed(np.full(changes[0] + 1000 - d.cursor, 3.5))
    d.feed(np.array([0.]))
    d.feed(np.full(19, 3.5))
    assert d.reading.reason == "chatter"
    d.feed(np.array([3.5]))
    assert d.reading.value == 5 and list(d.changes) == changes[2:] + [changes[1] + 1000]
    d.feed(np.zeros(1100))
    assert d.reading.reason == "timeout"
    d.feed(np.full(20, 3.5))
    assert d.reading.value == 5 and list(d.changes) == [d.cursor - 1]


def test_configuration_failure_preserves_original_exception(tmp_path, monkeypatch):
    error = ValueError("rejected by output.configure")

    def reject(p):
        raise error

    for p in (default_profile(), profile(False, False), profile(True, False, False), profile()):
        w = Workstation(p, tmp_path, tmp_path/"lib")
        monkeypatch.setattr(w.output, "configure", reject)
        with pytest.raises(WorkstationError if p.setting_inputs() else ValueError) as exc:
            w.start_monitoring()
        if not p.setting_inputs():
            assert exc.value is error
        assert w.profile is p and not w.monitoring and w.acquisition.settings_monitor is None


def test_fault_between_amplifier_profile_reads(tmp_path):
    class FaultDuringEdit(Workstation):
        inject = False

        def __getattribute__(self, name):
            value = super().__getattribute__(name)
            if name == "profile" and self.inject:
                self.inject = False
                self.backend.inject_error()
                wait(lambda: not self.acquisition.worker_alive)
            return value

    p = profile()
    w = FaultDuringEdit(p, tmp_path, tmp_path/"lib")
    w.start_monitoring()
    runtime = w.profile
    w.inject = True
    w.set_amplifier(alpha=5.)
    assert not w.monitoring and w.restore_pending and w.profile is runtime
    assert runtime.amplifier.alpha == p.amplifier.alpha == 5
    assert runtime.channel("ai_im").scale == p.channel("ai_im").scale == 200.
    w.poll()
    assert not w.restore_pending and w.profile is p and w.acquisition.settings_monitor is None


def test_next_recording_keeps_configuration_snapshot(tmp_path):
    snapshots = []
    for n, (gain, frequency) in enumerate(((False, False), (True, False), (False, True), (True, True))):
        p = profile(gain, frequency)
        w = Workstation(p, tmp_path/str(n), tmp_path/"lib")
        w.experiment.metadata["experiment"]["id"] = "TestExp"
        w.start_monitoring()
        try:
            w.set_amplifier(alpha=5.)
            w.record_options.mode = "timed"
            w.record_options.duration_s = .04
            w.start_recording()
            session = w.recording.last_session
            wait(lambda: session.status == "completed")
            with RecordingFile(session.path) as f:
                snapshots.append(f.json_prop("hardware_json")["amplifier"])
                assert f.json_prop("metadata_json")["amplifier"]["alpha"] == 5.
        finally:
            w.shutdown()
    assert snapshots == [default_profile().to_dict()["amplifier"]] * 4


def test_missing_device_info_is_a_hardware_error():
    b = ni_daq.NIDAQBackend(profile().acquisition_profile())
    assert b.device_info is b.readback is None
    with pytest.raises(ni_daq.HardwareError, match="Device information"):
        b._readback()


@pytest.mark.parametrize("has_ao", [True, False])
def test_committed_readback_variants(driver, monkeypatch, has_ao):
    p = profile()
    p.backend = "nidaqmx"
    if not has_ao:
        p.outputs()[0].enabled = False
    b = ni_daq.NIDAQBackend(p.acquisition_profile())
    b.device_info = SimulatedDAQ.discover()[0]
    b.device_info.serial = ""
    check = b._readback

    def preflight():
        ai = b.ai_task
        ai.timing.samp_clk_rate *= 1 + 1e-12
        ai.timing.samp_clk_src = "/SimDev1/OnboardClock"
        ai.timing.ai_conv_src = "/SimDev1/Internal"
        ai.ai_channels["ai_vm"].ai_term_cfg.name = "PSEUDO_DIFF"
        ai.ai_channels["ai_im"].ai_term_cfg.name = "NRSE"
        ai.ai_channels["tg_gain"].ai_rng_low += 1e-12
        if has_ao:
            b.ao_task.timing.samp_clk_src = "ai/SampleClock"
            b.ao_task.ao_channels["ao_cmd"].ao_max -= 1e-12
        return check()

    monkeypatch.setattr(b, "_readback", preflight)
    b.start(np.zeros((int(has_ao), 12500)))
    assert b.readback["terminals"][:2] == ["PseudoDifferential", "NRSE"]
    assert b.readback["ai"] == "onboardclock" and b.readback["convert_source"] == "internal"
    assert driver.count(("LDA_AI", "commit")) == 1
    assert driver.count(("LDA_AO", "commit")) == int(has_ao)


def test_max_simulated_never_confirms_loopback(tmp_path, driver, monkeypatch):
    p = profile()
    p.backend = "nidaqmx"
    p.sync_verified = True
    w = Workstation(p, tmp_path, tmp_path/"lib")
    dev = SimulatedDAQ.discover()[0]
    dev.serial = ""
    monkeypatch.setattr(w, "discover", lambda: [dev])

    def start(backend, profile, output, *, on_ready=None):
        backend.start(np.zeros((1, 12500)))
        assert on_ready is None
        assert backend.readback["serial"] == ""

    monkeypatch.setattr(w.acquisition, "start", start)
    w.start_monitoring()
    assert w.loopback_candidate is None
    assert w.recording.extra_root["sync_status"] == w.settings_sync == "simulated"
    w.stop_monitoring()
