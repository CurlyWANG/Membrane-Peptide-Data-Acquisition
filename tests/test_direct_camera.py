import json
import subprocess
import sys
import time
from multiprocessing.shared_memory import SharedMemory
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

from lda.hardware.cameras.direct_camera import DirectCameraClient, guard
from lda.hardware.cameras.direct_camera.frames import PIXELS
from lda.hardware.cameras.direct_camera.nikon_backend import (
    Nikon, decode_buffer, milliseconds, modules, nearest,
)


def wait_for(get, seconds=2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = get()
        if value:
            return value
        time.sleep(.01)
    pytest.fail("timeout")


def test_live(monkeypatch, caplog):
    caplog.set_level("INFO")
    monkeypatch.setenv("PYTHONUTF8", "0")
    camera = DirectCameraClient("simulated", diagnostics=True)
    try:
        assert camera.connect()["utf8_mode"] == 1
        process = camera._process
        name = camera._ring.memory.name
        camera.start_live()
        first = wait_for(camera.latest_frame)
        assert first.pixels.shape == (1024, 1280)
        assert first.pixels.dtype == np.uint8
        first.pixels.fill(0)
        assert camera.latest_frame().pixels.any()
        wait_for(lambda: camera.latest_frame().number > first.number+3)
        fast = camera.stop_live()["records"]
        assert camera.set_gain(2)["gain"] == 2
        assert camera.set_auto(True)["mode"] == "Auto"
        assert camera.set_exposure_ms(250)["mode"] == "Manual"
        camera.start_live()
        wait_for(lambda: (f := camera.latest_frame()) and f.arrival_ns > fast[-1][1] and f.number >= 3)
        slow = camera.stop_live()["records"]
        assert np.median(np.diff([r[1] for r in slow])) > 1.5*np.median(
            np.diff([r[1] for r in fast]))
    finally:
        camera.release()
    lines = [line for line in caplog.messages if "connect_timing" in line]
    assert len(lines) == 1 and "first_frame_wait" in lines[0]
    timing = camera.connect_timing
    assert all(ms >= 0 for ms in timing.values())
    assert timing["total"] >= sum(timing[key] for key in (
        "request_to_connect", "process_start", "worker_ready", "ready_to_connected",
        "connected_to_start", "start_live", "first_frame_wait"))
    assert not process.is_alive()
    assert camera.state == "closed"
    with pytest.raises(FileNotFoundError):
        SharedMemory(name).close()


@pytest.mark.parametrize("watch", [True, False])
def test_hang(watch):
    fake = Mock()
    camera = DirectCameraClient("simulated", guard=fake, fault="hang", heartbeat_timeout=.45)
    try:
        camera.connect()
        camera.timeout = .4
        process = camera._process
        camera.start_live()
        if watch:
            wait_for(lambda: camera.state == "error")
        else:
            with pytest.raises(TimeoutError):
                camera.stop_live()
        assert camera.state == "error" and "timeout" in camera.last_error
        assert not process.is_alive()
        fake.cleanup.assert_called_once_with(forced=True)
    finally:
        camera.release()


def test_failure(caplog):
    caplog.set_level("INFO")
    camera = DirectCameraClient("simulated", fault="connect")
    with pytest.raises(RuntimeError, match="connection failure"):
        camera.connect()
    assert camera._process is None and camera.state == "error"
    assert "connect_timing (ms) failed" in caplog.text
    assert camera.connect_timing["total"] >= camera.connect_timing["backend_connect"]


def test_nis(monkeypatch):
    names = {1: "NisSrv.exe", 2: "nisds.exe", 3: "nisvcloc.exe"}
    monkeypatch.setattr(guard, "processes", lambda: names)
    monkeypatch.setattr(guard, "titles", lambda: [])
    assert not guard.nis_running()
    for name in ("nis_f.exe", "NIS_ar.EXE"):
        names[4] = name
        assert guard.nis_running()
    del names[4]
    monkeypatch.setattr(guard, "titles", lambda: ["Live NIS-Elements AR"])
    camera = DirectCameraClient("simulated", guard=guard.Guard())
    with pytest.raises(RuntimeError, match="NIS-Elements"):
        camera.connect()
    assert camera._process is camera._ring is None


@pytest.mark.parametrize("nis,forced,kill", [(False, False, True), (True, False, False),
                                             (True, True, True)])
def test_guard(monkeypatch, nis, forced, kill):
    names = {42: "DSU2.exe"}
    monkeypatch.setattr(guard, "processes", lambda: names)
    monkeypatch.setattr(guard, "titles", lambda: [])
    killed = []
    monkeypatch.setattr(guard, "terminate", killed.append)
    check = guard.Guard()
    check.prepare()
    names[43] = "DsU2.exe"
    if nis:
        names[44] = "nis_f.exe"
    report = check.cleanup(forced, wait=0)
    assert report["baseline"] == [42]
    assert killed == ([43] if kill else [])


def test_nearest():
    assert milliseconds("1/25 s") == milliseconds("25") == 40
    assert milliseconds("0,06 s") == milliseconds("60 ms") == 60
    assert milliseconds("1,000 ms") == 1000
    assert milliseconds("0,5 ms") == .5
    assert milliseconds("500 µs") == .5
    assert nearest([("?", 1), ("40", 30), ("60 ms", 31)], 55) == (60, 31)


def test_buffer():
    data = np.random.default_rng(3).bytes(10000) + b"\x00\xd8"
    value = (data+b"tail").decode("utf-16-le", "surrogatepass")
    assert decode_buffer((len(data), value), len(data)) == data
    assert decode_buffer((value, len(data)+4), len(data)) == data
    with pytest.raises(ValueError):
        decode_buffer((value, 1), len(data))


def test_cache(tmp_path, caplog):
    cache = tmp_path / "comtypes" / "gen"
    cache.mkdir(parents=True)
    nested = cache / "partial"
    nested.mkdir()
    partial = cache / "wrapper.py"
    partial.touch()
    client = Mock(gen_dir=str(cache))
    modules(client, tmp_path, tmp_path / "other")
    assert partial.exists()
    client.GetModule.side_effect = [None, RuntimeError("bad library")]
    with pytest.raises(RuntimeError):
        modules(client, tmp_path, tmp_path)
    assert not nested.exists()
    assert "MipParam2.dll failed: bad library" in caplog.text
    assert not partial.exists()
    partial.touch()
    client.GetModule.side_effect = None
    modules(client, tmp_path, tmp_path)
    assert not partial.exists()
    partial.touch()
    modules(client, tmp_path, tmp_path)
    assert partial.exists()


def test_cli(tmp_path):
    subprocess.run([sys.executable, "-m", "lda.hardware.cameras.direct_camera", "--check",
                    "--backend", "simulated", "--seconds", "2", "--out", str(tmp_path)],
                   check=True, timeout=20)
    summary = json.loads((tmp_path/"summary.json").read_text(encoding="utf8"))
    metadata = dict(exposure_ms=40, exposure_display="40 ms", exposure_raw=40)
    metadata.update(gain=1, gain_step=1, gain_display="1.00x", gain_multiplier=1.0)
    assert "gain_table" not in summary
    assert summary["live"]["first_frame_numbers"] == [0, 1, 2, 3, 4]
    for key, value in metadata.items():
        assert summary["initial"][key] == value
        assert key in (tmp_path / "log.txt").read_text()
    metadata["contrast"] = None
    assert summary["sdk_properties"] == summary["contrast_candidates"] == {}
    for bits in (8, 16):
        with Image.open(tmp_path / f"Y{bits}.tiff") as snapshot:
            assert json.loads(snapshot.tag_v2[270]) == metadata
    assert summary["event_errors"] == 0
    assert summary["first_event_error"] == ""
    assert summary["live"]["frames"] >= 5
    assert summary["live"]["gaps"] == 0
    assert (tmp_path/"intervals.csv").exists() and (tmp_path/"log.txt").exists()
    with Image.open(tmp_path/"Y8.tiff") as image:
        assert image.mode == "L"
    with Image.open(tmp_path/"Y16.tiff") as image:
        data = np.asarray(image)
        assert data.dtype == np.uint16
        # The moving spot cannot reach the bottom row.
        np.testing.assert_array_equal(data[-1], (20+np.arange(1280)/12).astype(np.uint16) << 8)


def test_invalid_frames():
    camera = DirectCameraClient("simulated", fault="invalid", diagnostics=True)
    try:
        camera.connect()
        camera.start_live()
        wait_for(lambda: (frame := camera.latest_frame()) and frame.number >= 3)
        stats = camera.stop_live()
        assert stats["invalid"] >= 1
        assert [r[0] for r in stats["records"]][:2] == [1, 3]
    finally:
        camera.release()


def test_nikon_stub():
    from types import SimpleNamespace as Obj

    # Bypass constructor to avoid any COM import or registration.
    camera = Nikon.__new__(Nikon)
    camera.ctrl = Mock()
    camera.ctrl.Devices.Count = Obj(value=1)
    camera.ctrl.Devices.Item.return_value.Address = "U2 Demo"
    camera.client = Mock()
    camera.client.CreateObject.return_value = camera.ctrl
    with pytest.raises(RuntimeError, match=r"^No camera connected\.$"):
        camera.connect()
    camera.ctrl.Device.Connect.assert_not_called()
    gain = Obj(RawValue=2, RangeLowerLimit=0, RangeHigherLimit=10)
    camera.exposure = Obj(Gain=gain)
    camera.info = camera.gain_info
    assert camera.gain_info()["gain_display"] is None
    gain.DisplayString = "1.4x"
    assert camera.gain_info()["gain_multiplier"] == 1.4
    gain.DisplayString = "1.4"
    assert "gain_multiplier" not in camera.gain_info()
    assert camera.set_gain(12)["gain"] == 10
    choices = [Obj(DisplayString="1 dB", RawValue=4), Obj(DisplayString="5 dB", RawValue=7)]
    gain.EnumSet = Obj(Count=2, Item=lambda i: choices[i-1])
    gain.DisplayString = "5 dB"
    assert camera.set_gain(5)["gain"] == 4
    del camera.exposure.Gain
    assert camera.set_gain(1)["gain"] is None
    with pytest.raises(ValueError):
        with camera.edit():
            raise ValueError()
    assert camera.ctrl.LockDevice.call_count == camera.ctrl.UnlockDevice.call_count == 3


@pytest.fixture
def nikon():
    camera = Nikon.__new__(Nikon)
    camera.ctrl = Mock()
    camera.stream = Mock()
    camera.stream.Format.DisplayString = "Y8"
    camera.symbol = Mock(return_value=1)
    return camera


@pytest.mark.parametrize("display", ["Auto", "--"])
def test_auto_exposure_display(nikon, display):
    nikon.exposure = Mock()
    nikon.exposure.Time.DisplayString = display
    nikon.exposure.Time.EnumSet.Count = 0
    nikon.exposure.Gain.EnumSet.Count = 0
    info = nikon.set_auto(True)
    assert info["exposure_ms"] is None
    assert info["exposure_display"] == display


def test_disconnect_after_final_pump_error(nikon):
    nikon.live = False
    nikon.device = Mock()
    events = nikon.events = Mock()
    error = RuntimeError("pump")
    nikon.pump = Mock(side_effect=[None, error])
    with pytest.raises(RuntimeError) as caught:
        nikon.disconnect()
    assert caught.value is error
    events.disconnect.assert_called_once_with()
    assert nikon.events is None


def test_snapshot_preserves_error_on_restore_failure(nikon):
    error = RuntimeError("snapshot")
    nikon.stream.Snapshot.side_effect = error
    nikon.ctrl.LockDevice.side_effect = [None, None, RuntimeError("restore lock")]
    with pytest.raises(RuntimeError) as caught:
        nikon.snapshot(16)
    assert caught.value is error
    assert "restore lock" in error.__notes__[0]


def test_snapshot_restore_failure_after_success(nikon):
    nikon.stream.ReadBuffer.return_value = (2 * PIXELS, "x" * PIXELS)
    nikon.ctrl.LockDevice.side_effect = [None, None, RuntimeError("restore lock")]
    with pytest.raises(RuntimeError, match="restore lock"):
        nikon.snapshot(16)


def test_snapshot_y8_skips_restore(nikon):
    nikon.stream.Snapshot.side_effect = RuntimeError("snapshot")
    with pytest.raises(RuntimeError, match="snapshot"):
        nikon.snapshot(8)
    assert nikon.ctrl.LockDevice.call_count == nikon.ctrl.UnlockDevice.call_count == 2


def test_worker_com_values(monkeypatch, caplog):
    import ctypes
    import pickle
    from types import SimpleNamespace

    from lda.hardware.cameras.direct_camera import simulated_backend, worker
    from lda.hardware.cameras.direct_camera.protocol import Command, Heartbeat, Reply

    class WithPointer(ctypes.Structure):
        _fields_ = [("pointer", ctypes.POINTER(ctypes.c_int))]

    class BadVariant:
        @property
        def value(self):
            raise ValueError("unreadable")

    pointer = ctypes.pointer(ctypes.c_int(5))
    info = dict(gain_range=[ctypes.c_int(1), SimpleNamespace(value=ctypes.c_int(7))],
                exposure_options=[("40 ms", WithPointer(pointer))], model=pointer)
    with pytest.raises(ValueError, match="cannot be pickled"):
        pickle.dumps(info)
    camera = Mock(event_errors=100, first_event_error="first traceback")
    camera.connect.return_value = info
    camera.set_gain.side_effect = [{"gain_range": [BadVariant()]}, info]
    monkeypatch.setattr(simulated_backend, "Simulated", lambda *_: camera)
    monkeypatch.setattr(worker, "Ring", Mock())
    monkeypatch.setattr(worker, "sys", SimpleNamespace(maxsize=sys.maxsize,
                                                       flags=SimpleNamespace(utf8_mode=1)))
    pipe = Mock()
    pipe.recv.side_effect = [Command(1, "connect", 1), Command(2, "set_gain", 1, 3),
                             Command(3, "set_gain", 1, 4), Command(4, "quit", 1)]
    worker.run(pipe, None, None, "simulated", None, False)
    messages = [pickle.loads(call.args[0]) for call in pipe.send_bytes.call_args_list]
    beats = [m for m in messages if isinstance(m, Heartbeat)]
    client = DirectCameraClient("simulated")
    client._pipe = Mock()
    client._pipe.recv.side_effect = beats
    for _ in beats:
        client._receive()
    assert client.event_errors == 100
    assert client.first_event_error == "first traceback"
    assert sum(bool(m.first_event_error) for m in beats) == 1
    first, error, retry, quit_reply = [m for m in messages if isinstance(m, Reply)]
    for reply in first, retry:
        assert reply.result["gain_range"] == [1, 7]
        assert isinstance(reply.result["model"], str)
        assert isinstance(reply.result["exposure_options"][0][1], str)
    assert "connect.exposure_options[0][1]" in caplog.text
    assert "set_gain.gain_range[0] (BadVariant)" in error.error
    assert "Traceback" in error.error and "unreadable" in error.error
    assert quit_reply.state == "closed"


def test_pickle_preflight(monkeypatch):
    import ctypes
    import pickle
    from lda.hardware.cameras.direct_camera import worker
    from lda.hardware.cameras.direct_camera.protocol import Reply

    # Simulate a converter regression that leaves a pointer in a nested result.
    monkeypatch.setattr(worker, "plain", lambda value, path: value)
    pipe = Mock()
    pointer = ctypes.pointer(ctypes.c_int(2))
    worker._send(pipe, Reply(4, "connected", dict(gain_range=[pointer])), "connect")
    reply = pickle.loads(pipe.send_bytes.call_args.args[0])
    assert "connect.gain_range[0]" in reply.error
    assert type(pointer).__name__ in reply.error and "Traceback" in reply.error
    assert reply.id == 4 and reply.result is None


def test_cli_failure(tmp_path, monkeypatch, capsys):
    from lda.hardware.cameras.direct_camera import __main__ as cli

    camera = DirectCameraClient("simulated", fault="connect")
    monkeypatch.setattr(cli, "DirectCameraClient", lambda *a, **kw: camera)
    assert cli.main(["--check", "--backend", "simulated", "--out", str(tmp_path)]) == 1
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf8"))
    assert summary["error_step"] == "connect"
    assert "simulated connection failure" in summary["error"]
    log = (tmp_path / "log.txt").read_text(encoding="utf8")
    assert "error_step = connect" in log and "Traceback" in log
    assert "simulated_backend.py" in log
    console = capsys.readouterr().out
    assert str(tmp_path / "log.txt") in console and "Traceback" not in console


@pytest.mark.parametrize("probe_failure", [False, True])
def test_nikon_wrapped_info(nikon, monkeypatch, probe_failure):
    import ctypes
    from types import SimpleNamespace as Obj
    from lda.hardware.cameras.direct_camera.values import plain

    nikon.client = Mock()
    nikon.client.CreateObject.return_value = nikon.ctrl
    nikon.ctrl.Devices.Count = Obj(value=1)
    nikon.ctrl.Devices.Item.return_value.Address = "test"
    nikon.pump = Mock()
    nikon.symbol.side_effect = lambda name: ctypes.c_int(3) if name != "_IDeviceEvents" else object()
    nikon.ctrl.Model.DisplayString = "test"
    stream = nikon.ctrl.ImageStream
    stream.Resolution.RawValue = Obj(value=8)
    stream.Format.RawValue = Obj(value=9)
    stream.Resolution.EnumSet.Count = Obj(value=0)
    stream.Resolution.DisplayString = "1280x1024"
    stream.Format.DisplayString = "Y8"
    exposure = nikon.ctrl.Exposure
    exposure.Mode.DisplayString = "Manual"
    exposure.Mode.RawValue = ctypes.c_int(1)
    exposure.Mode.EnumSet.Count = Obj(value=1)
    exposure.Mode.EnumSet.Item.return_value = (Obj(DisplayString="Auto", RawValue=ctypes.c_int(3)),)
    exposure.Time.DisplayString = Obj(value="40 ms")
    exposure.Time.RawValue = ctypes.c_int(4)
    exposure.Time.EnumSet.Count = Obj(value=1)
    exposure.Time.EnumSet.Item.return_value = (Obj(DisplayString="40 ms", RawValue=ctypes.c_int(4)),)
    exposure.Gain = Obj(RawValue=ctypes.c_int(5), RangeLowerLimit=ctypes.c_int(0),
                        RangeHigherLimit=ctypes.c_int(9))
    nikon.diagnostics = True
    exposure.ContrastMode = Obj(DisplayString="Linear", RawValue=3,
                                EnumSet=Obj(Count=1, Item=lambda i: Obj(DisplayString="Linear", RawValue=3)))
    exposure.Gamma = Obj(DisplayString="Default")
    if probe_failure:
        stream.Transform = exposure.DetailedGain = exposure.DetailedTime = Obj()
        monkeypatch.setattr("lda.hardware.cameras.direct_camera.nikon_backend.property_names",
                            Mock(side_effect=RuntimeError("unavailable")))
    else:
        stream.Transform = exposure.ContrastMode
        exposure.DetailedGain = Obj(DisplayString="test gain", RawValue=7)
        exposure.DetailedTime = Obj(DisplayString="test time", RawValue=8)
        nikon.ctrl.Levels = Obj(Brightness=exposure.DetailedGain)
        nikon.ctrl.Effects = Obj(Filter=stream.Transform)
    info = plain(nikon.connect(), "connect")
    assert all(nikon.timing.steps[key] >= 0 for key in (
        "create_object", "select_device", "device_connect", "pump_after_connect",
        "format_resolution", "attach_events"))
    probes = info["probe_params"]
    if probe_failure:
        assert all("RawValue_error" in probes[key] for key in (
            "ImageStream.Transform", "Exposure.DetailedGain", "Exposure.DetailedTime"))
    else:
        assert info["sdk_properties"]["Levels"] == ["Brightness"]
        assert info["sdk_properties"]["Effects"] == ["Filter"]
        assert probes["Levels.Brightness"]["RawValue"] == 7
        assert probes["Effects.Filter"]["EnumSet"] == {"Count": 1, "items": [("Linear", 3)]}
        assert "ImageStream.Transform" in info["contrast_candidates"]
        assert probes["Exposure.DetailedTime"]["DisplayString"] == "test time"
    if probe_failure:
        assert info["contrast"] is None and not info["contrast_candidates"]
    else:
        assert "ContrastMode" in info["sdk_properties"]["Exposure"]
        assert info["contrast_candidates"]["Exposure.ContrastMode"] == {
            "DisplayString": "Linear", "RawValue": 3, "EnumSet": [("Linear", 3)]}
        assert "RawValue_error" in info["contrast_candidates"]["Exposure.Gamma"]
        assert info["contrast"] == "Linear"
        exposure.ContrastMode.DisplayString = "Dynamic"
        assert nikon.info()["contrast"] == "Dynamic"
    assert info["gain_range"] == [0, 9] and info["exposure_ms"] == 40
    assert info["exposure_options"] == [("40 ms", 4)]
    assert info["auto_available"] is True and info["auto"] is False
    auto = nikon.set_auto(True)
    assert exposure.Mode.RawValue == 3
    assert auto["auto_available"] is True and auto["auto"] is True
    assert stream.Format.RawValue == stream.Resolution.RawValue == 3
    nikon.set_gain(12)
    assert exposure.Gain.RawValue == 9


def test_numpy_scalar_types():
    from lda.hardware.cameras.direct_camera.values import plain

    values = plain([np.float32(1.25), np.bool_(True), np.int32(7)], "info")
    assert values == [1.25, True, 7]
    assert list(map(type, values)) == [float, bool, int]


def test_variant_recursion_guards():
    from types import SimpleNamespace
    from lda.hardware.cameras.direct_camera.values import plain

    class Endless:
        @property
        def value(self):
            return Endless()

    loop = SimpleNamespace()
    loop.value = loop
    with pytest.raises(ValueError, match=r"cycle.*info.gain"):
        plain({"gain": loop}, "info")
    with pytest.raises(ValueError, match=r"depth limit.*info.gain"):
        plain({"gain": Endless()}, "info")
    shared = SimpleNamespace(value=3)
    assert plain([shared, shared], "info") == [3, 3]


@pytest.mark.parametrize("invalid", [object(), "text", None, [1]])
def test_raw_requires_number(invalid):
    from types import SimpleNamespace
    from lda.hardware.cameras.direct_camera.nikon_backend import set_raw

    param = SimpleNamespace(RawValue=5)
    with pytest.raises(ValueError, match="RawValue"):
        set_raw(param, SimpleNamespace(value=invalid))
    assert param.RawValue == 5


def test_gain_rejects_invalid_bound(nikon):
    nikon.gain_info = lambda: dict(gain=3, gain_range=[object(), 8])
    with pytest.raises(ValueError, match=r"gain_range\[0\]"):
        nikon.set_gain(2)


def test_connect_preserves_reply_error(monkeypatch):
    from lda.hardware.cameras.direct_camera import client

    camera = DirectCameraClient("simulated")
    context = Mock()
    context.Pipe.return_value = (Mock(), Mock())
    monkeypatch.setattr(client.mp, "get_context", Mock(return_value=context))
    monkeypatch.setattr(client, "Ring", Mock())
    monkeypatch.setattr(client, "channel", Mock(return_value=(None, None)))
    error = client._ReplyError("bad result")
    camera._call = Mock(side_effect=error)
    camera.release = Mock(side_effect=RuntimeError("disconnect failed"))
    with pytest.raises(client._ReplyError) as caught:
        camera.connect()
    assert caught.value is error
    assert "disconnect failed" in error.__notes__[0]


@pytest.fixture
def event_camera():
    camera = Nikon.__new__(Nikon)
    camera.live = True
    camera.error = None
    camera.stream = Mock()
    camera.client = Mock()
    camera.publish = Mock()
    return camera


def test_real_image_signature(event_camera, caplog):
    from lda.hardware.cameras.direct_camera.simulated_backend import LP_tagVARIANT
    caplog.set_level("INFO")
    camera = event_camera
    camera.stream.ReadBuffer.return_value = (PIXELS, "\0" * (PIXELS // 2))
    pointer = LP_tagVARIANT()
    camera.OnNewImage(None, 42, pointer)
    data, number, _ = camera.publish.call_args.args
    assert data == bytes(PIXELS)
    assert type(number) is int and number == 42
    camera.OnNewImage(None, -1, pointer)
    assert camera.publish.call_args.args[:2] == (None, -1)
    camera.stream.ReadBuffer.assert_called_once()
    assert camera.live_stats["invalid_reasons"]["frame_number_minus_one"] == 1
    for n in range(44, 48):
        camera.OnNewImage(None, True, n, 99)
        assert camera.publish.call_args.args[1] == n
    assert camera.live_stats["first_frame_numbers"] == [42, -1, 44, 45, 46]
    assert camera.live_stats["frame_number_source"] == "event"
    assert len(caplog.messages) == 6
    assert "types=('int', 'LP_tagVARIANT')" in caplog.messages[0]
    assert camera.event_errors == 0


def test_counter(event_camera, caplog, tmp_path):
    from lda.hardware.cameras.direct_camera.__main__ import statistics
    event_camera.stream.ReadBuffer.return_value = bytes(PIXELS)
    for args in [(False, object()), ()]:
        event_camera.OnNewImage(None, *args)
    records = [(c.args[1], c.args[2], 100) for c in event_camera.publish.call_args_list]
    stats = statistics(tmp_path, records, 0, **event_camera.live_stats)
    assert stats["frame_number_source"] == "counter"
    assert stats["frames"] == 2 and stats["first_frame_numbers"] == [1, 2]
    assert stats["invalid_reasons"]["no_integer_argument"] == 2
    assert stats["gaps"] is stats["missing"] is None
    assert len(caplog.messages) == 1


@pytest.mark.parametrize("fault,reason", [("invalid", "frame_number_minus_one"),
                                         ("short_buffer", "short_buffer"),
                                         ("read_error", "read_error")])
def test_check_bad_live(tmp_path, monkeypatch, capsys, fault, reason):
    from lda.hardware.cameras.direct_camera import __main__ as cli
    camera = DirectCameraClient("simulated", fault=fault, diagnostics=True)
    monkeypatch.setattr(cli, "DirectCameraClient", lambda *a, **kw: camera)
    assert cli.main(["--check", "--backend", "simulated", "--seconds", ".7",
                     "--out", str(tmp_path)]) == 1
    live = json.loads((tmp_path / "summary.json").read_text())["live"]
    assert live["invalid_reasons"][reason] == live["invalid"] > 0
    assert (live["frames"] > 0) == (fault == "invalid")
    for output in (capsys.readouterr().out, (tmp_path / "log.txt").read_text()):
        assert all(key in output for key in live["invalid_reasons"])
        assert live["first_invalid_reason"] in output


@pytest.mark.parametrize("table", [False, True])
def test_gain_table(tmp_path, monkeypatch, table):
    from lda.hardware.cameras.direct_camera import __main__ as cli
    camera = DirectCameraClient("simulated", diagnostics=True)
    camera.set_gain = Mock(wraps=camera.set_gain)
    monkeypatch.setattr(cli, "DirectCameraClient", lambda *a, **kw: camera)
    args = ["--check", "--backend", "simulated", "--seconds", ".4", "--out", str(tmp_path)]
    assert cli.main(args + (["--gain-table"] if table else [])) == 0
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["connect_timing"]["first_frame_wait"] >= 0
    if table:
        assert [c.args[0] for c in camera.set_gain.call_args_list] == [*range(23), 1]
        assert summary["gain_table_matches_nis"] is False
        for i, row in enumerate(summary["gain_table"]):
            assert row["requested"] == row["gain_step"] == i
            display = row["gain_display"]
            assert display.endswith("x")
            assert row["DetailedGain"] == {"DisplayString": display, "RawValue": i}
            assert row["DetailedTime"]["RawValue"] == 40
            assert row["nis_match"] == (float(display[:-1]) == row["nis_candidate"])
    else:
        camera.set_gain.assert_not_called()


def test_event_signature_errors_count_once(event_camera, monkeypatch):
    import traceback
    formatter = Mock(wraps=traceback.format_exc)
    monkeypatch.setattr(traceback, "format_exc", formatter)
    for _ in range(100):
        event_camera.OnNewImage(None, unexpected=True)
    formatter.assert_called_once()
    assert event_camera.event_errors == 100
    assert "TypeError" in event_camera.first_event_error
    event_camera.OnCapturingEvent(None, 1, 2)
    event_camera.pump()


def test_read_buffer_failure_stops_live(event_camera):
    event_camera.stream.ReadBuffer.side_effect = RuntimeError("read failed")
    event_camera.OnNewImage(None, 1, object())
    assert event_camera.event_errors == 1
    assert "RuntimeError: read failed" in event_camera.first_event_error
    with pytest.raises(RuntimeError, match="read failed"):
        event_camera.pump()


def test_device_lifecycle(nikon, caplog):
    from types import SimpleNamespace as Obj
    from unittest.mock import call

    caplog.set_level("INFO")
    trace = Mock()
    ctrl = nikon.ctrl
    nikon.client = Mock()
    nikon.client.CreateObject.return_value = ctrl
    nikon.live = False
    nikon.error = None
    nikon.info = Mock(return_value={})
    device = Mock(Address="USB")
    ctrl.Devices.Count = Obj(value=2)
    ctrl.Devices.Item.side_effect = [Mock(Address="Demo"), device]
    stream = ctrl.ImageStream
    size = Obj(DisplayString=Obj(value="Full 1280 × 1024"), RawValue=Obj(value=42))
    stream.Resolution.EnumSet.Count = Obj(value=1)
    stream.Resolution.EnumSet.Item.return_value = (size,)
    stream.Format.RawValue = Obj(value=7)
    stream.Resolution.RawValue = Obj(value=8)
    stream.Format.DisplayString = "Y8"
    stream.Resolution.DisplayString = "Full"
    nikon.symbol.side_effect = {"FormatY8": 1, "RenderBuffer": 2, "_IDeviceEvents": 3}.__getitem__
    for name, method in (("connect", device.Connect), ("pump", nikon.client.PumpEvents),
                         ("lock", ctrl.LockDevice), ("unlock", ctrl.UnlockDevice),
                         ("start", stream.Start), ("stop", stream.Stop),
                         ("disconnect", device.Disconnect),
                         ("unsubscribe", nikon.client.GetEvents.return_value.disconnect)):
        trace.attach_mock(method, name)
    nikon.connect()
    assert ctrl.Devices.Item.call_args_list == [call(0), call(1)]
    assert "Device 0 Address=Demo" in caplog.text and "Device 1 Address=USB" in caplog.text
    assert caplog.messages[-2:] == ["Format = Y8", "Resolution = Full"]
    assert stream.Resolution.RawValue == 42
    stream.Resolution.EnumSet.Item.assert_called_once_with(1)
    nikon.client.GetEvents.assert_called_once_with(device, nikon, interface=3)
    nikon.start()
    with nikon.edit():
        assert nikon.lock_depth == 2
    assert nikon.lock_depth == 1
    nikon.disconnect()
    assert nikon.lock_depth == 0
    assert (stream.Format.RawValue, stream.Resolution.RawValue) == (7, 8)
    assert trace.mock_calls == [
        call.connect(), call.pump(.5), call.lock(5000), call.unlock(),
        call.lock(5000), call.start(2),
        call.stop(), call.pump(.5), call.unlock(), call.lock(5000), call.unlock(),
        call.pump(.5), call.disconnect(), call.pump(.5), call.unsubscribe()]


def test_failed_restore_releases_remaining_locks(nikon, caplog):
    nikon.live = False
    nikon.device = device = Mock()
    nikon.events = None
    nikon.original = (3, 4)
    nikon.pump = Mock()
    nikon.lock()
    nikon.lock()
    nikon._set_stream = Mock(side_effect=[RuntimeError("bad format"), None])
    nikon.disconnect()
    assert "bad format" in caplog.text
    assert nikon._set_stream.call_count == 2
    nikon.ctrl.LockDevice.assert_called_once_with(5000)
    nikon.ctrl.UnlockDevice.assert_called_once_with()
    assert nikon.lock_depth == 0
    device.Disconnect.assert_called_once()


def test_live_exposure_shares_device_lock(nikon):
    from types import SimpleNamespace as Obj

    nikon.pump = Mock()
    nikon.info = Mock()
    nikon.exposure = Mock()
    option = Obj(DisplayString="40", RawValue=Obj(value=30))
    nikon.exposure.Time.EnumSet = Obj(Count=Obj(value=1), Item=lambda i: (option,))
    nikon.start()
    nikon.set_exposure(25)
    assert nikon.exposure.Time.RawValue == 30
    assert nikon.lock_depth == 1
    nikon.ctrl.LockDevice.assert_called_once_with(5000)
    nikon.ctrl.UnlockDevice.assert_not_called()

    nikon.stop()
    assert nikon.lock_depth == 0
    nikon.ctrl.LockDevice.assert_called_once_with(5000)
    nikon.ctrl.UnlockDevice.assert_called_once_with()

    nikon.ctrl.reset_mock()
    nikon.set_exposure(25)
    nikon.ctrl.LockDevice.assert_called_once_with(5000)
    nikon.ctrl.UnlockDevice.assert_called_once_with()
    assert nikon.lock_depth == 0


def test_snapshot_lock_order(nikon):
    from unittest.mock import call
    trace = Mock()
    trace.attach_mock(nikon.ctrl, "ctrl")
    trace.attach_mock(nikon.stream, "stream")
    nikon.stream.ReadBuffer.return_value = (PIXELS, "x" * (PIXELS // 2))
    nikon.snapshot(8)
    assert nikon.lock_depth == 0
    assert trace.mock_calls == [
        call.ctrl.LockDevice(5000), call.ctrl.UnlockDevice(),
        call.ctrl.LockDevice(5000), call.stream.Snapshot(1), call.stream.ReadBuffer(),
        call.ctrl.UnlockDevice()]


def test_buffer_variants():
    from types import SimpleNamespace as Obj
    for value in (b"ab", Obj(value=b"ab"), "扡", (0, Obj(value="扡")), (b"ab", b"cd", 2)):
        assert decode_buffer(value, 2) == b"ab"
    with pytest.raises(ValueError, match="incomplete"):
        decode_buffer((1, b"ab"), 2)


def test_simulated_sdk_boundary():
    from lda.hardware.cameras.direct_camera.simulated_backend import Simulated
    camera = Simulated(Mock())
    values = camera.Resolution.EnumSet
    assert values.Count.value == 1 and values.Item(1)[0].RawValue.value == 1
    length, text = camera.ReadBuffer()
    assert length == PIXELS and isinstance(text, str)
    camera.OnNewImage = Mock(wraps=camera.OnNewImage)
    camera.start()
    camera.pump()
    camera.OnNewImage.assert_called_once()
    this, number, pointer = camera.OnNewImage.call_args.args
    assert this is None and number == 0
    assert type(pointer).__name__ == "LP_tagVARIANT" and not hasattr(pointer, "value")
    camera.publish.assert_called_once()


def test_shutter_table():
    labels = ("4000 3000 2000 1500 1000 700 500 350 250 180 125 90 60 40 30 20 15 10 7 6 "
              "4 3 2 1.5 1s 1.5s 2s 3s 4s 6s 8s 12s 15s 20s 30s 45s 60s 90s 120s 180s "
              "240s 360s 480s 600s").split()
    expected = [
        .25, 1/3, .5, 2/3, 1, 10/7, 2, 20/7, 4, 50/9, 8, 100/9, 50/3, 25, 100/3,
        50, 200/3, 100, 1000/7, 500/3, 250, 1000/3, 500, 2000/3, 1000, 1500, 2000,
        3000, 4000, 6000, 8000, 12000, 15000, 20000, 30000, 45000, 60000, 90000,
        120000, 180000, 240000, 360000, 480000, 600000]
    actual = [milliseconds(label) for label in labels]
    assert len(actual) == 44
    assert actual == pytest.approx(expected)
    assert all(a < b for a, b in zip(actual, actual[1:]))
    for raw, label, ms in zip(range(43, -1, -1), labels, actual):
        print(f"| {raw} | {label} | {ms:.9g} |")
    assert milliseconds("500 us") == .5


def test_shutter_selection(nikon):
    from types import SimpleNamespace as Obj
    choices = [Obj(DisplayString=label, RawValue=Obj(value=raw))
               for label, raw in [("60", 31), ("40", 30), ("30", 29)]]
    nikon.exposure = Mock()
    value = nikon.exposure.Time
    value.EnumSet = Obj(Count=Obj(value=3), Item=lambda i: (choices[i-1],))
    nikon.info = Mock()
    nikon.set_exposure(24)
    assert value.RawValue == 30


@pytest.mark.parametrize("restore", [dict(gain=1), dict(gain=0), RuntimeError("write failed")])
def test_gain_table_restores_after_error(restore):
    from lda.hardware.cameras.direct_camera.__main__ import gain_table
    camera = Mock()
    camera.set_gain.side_effect = [RuntimeError("scan failed"), restore]
    reason = "scan failed" if restore == {"gain": 1} else "gain restore failed"
    with pytest.raises(RuntimeError, match=reason):
        gain_table(camera, dict(gain=1, gain_range=[0, 22]))
    assert [c.args[0] for c in camera.set_gain.call_args_list] == [0, 1]


def test_generated_interface_properties():
    from types import SimpleNamespace
    from lda.hardware.cameras.direct_camera.nikon_backend import property_names

    class Interface:
        _methods_ = [SimpleNamespace(name="_get_ContrastMode", idlflags=["propget"])]

        @property
        def ToneCurve(self):
            raise AssertionError("discovery must not call getters")

    assert property_names(Interface()) == ["ContrastMode", "ToneCurve"]


def test_probe_range_and_candidate(nikon):
    from types import SimpleNamespace as Obj

    class COMError(Exception):
        hresult = -536739836

    class Parameter:
        DisplayString = "candidate"
        RawValue = 4
        RangeLowerLimit = 0
        RangeHigherLimit = 9

        @property
        def EnumSet(self):
            raise COMError("illegal limitation")

    nikon.diagnostics = True
    nikon.ctrl = Obj()
    nikon.stream = Obj(Transform=Parameter(), TransformOther=Parameter())
    nikon.exposure = Obj()
    _, candidates = nikon.probe_sdk()
    assert list(candidates) == ["ImageStream.Transform"]
    assert nikon.contrast_display() is None
    entry = nikon.probes["ImageStream.Transform"]
    assert entry["Range"] == [0, 9]
    assert "-536739836" in entry["EnumSet_error"] and "illegal limitation" in entry["EnumSet_error"]
    missing = nikon.details()["DetailedGain"]
    assert missing["DisplayString"] is missing["RawValue"] is None and missing["error"]


def test_nis_failure_timing(monkeypatch, caplog):
    caplog.set_level("INFO")
    monkeypatch.setattr(guard, "nis_running", lambda: True)
    camera = DirectCameraClient("simulated", guard=guard.Guard())
    with pytest.raises(RuntimeError, match="NIS"):
        camera.connect()
    timing = camera.connect_timing
    assert timing["total"] >= timing["guard"] >= timing["nis_check"] >= 0
    assert "nis_check" in caplog.text


def test_stop_serializes_first_frame_heartbeat(caplog):
    from concurrent.futures import ThreadPoolExecutor
    from lda.hardware.cameras.direct_camera.protocol import Heartbeat, Reply

    caplog.set_level("INFO")
    camera = DirectCameraClient("simulated")
    camera._process = Mock()
    camera._pipe = Mock()
    camera._pipe.recv.side_effect = [
        Reply(0, "connected", result={"frames": 0}),
        Heartbeat("live", timing={"first_frame_wait": 1.0}),
    ]
    camera._started_ns = time.monotonic_ns()
    camera._timing_open = True
    log_connection = camera._log_connection

    def receive_if_unlocked():
        if not camera._control.acquire(blocking=False):
            return False
        try:
            camera._receive()
            return True
        finally:
            camera._control.release()

    with ThreadPoolExecutor(max_workers=1) as watcher:
        def log_during_stop(outcome):
            # Try the watcher exactly between the stop reply and the log write.
            if outcome == "stopped_before_frame":
                assert not watcher.submit(receive_if_unlocked).result(timeout=2)
            log_connection(outcome)

        camera._log_connection = log_during_stop
        assert camera.stop_live() == {"frames": 0}
        assert watcher.submit(receive_if_unlocked).result(timeout=2)

    lines = [line for line in caplog.messages if "connect_timing" in line]
    assert len(lines) == 1 and "stopped_before_frame" in lines[0]
    assert "first_frame_wait" not in camera.connect_timing


@pytest.mark.parametrize("command", ["start", "set_gain"])
def test_reply_error_before_first_frame(command, caplog):
    from lda.hardware.cameras.direct_camera.client import _ReplyError
    from lda.hardware.cameras.direct_camera.protocol import Reply

    caplog.set_level("INFO")
    camera = DirectCameraClient("simulated")
    camera._process = Mock()
    camera._process.is_alive.return_value = False
    camera._pipe = Mock()
    camera._pipe.recv.side_effect = [
        Reply(0, "live", error="bad result"), Reply(1, "connected"),
        Reply(2, "idle"), Reply(3, "closed"),
    ]
    camera._started_ns = camera._previous_ns = time.monotonic_ns()
    camera._timing_open = True
    camera.state = "connected" if command == "start" else "live"
    with pytest.raises(_ReplyError, match="bad result"):
        if command == "start":
            camera.start_live()
        else:
            camera.set_gain(2)
    camera.release()
    lines = [line for line in caplog.messages if "connect_timing" in line]
    assert len(lines) == 1 and "failed" in lines[0]


def test_no_connected_camera_message(nikon):
    nikon.client = Mock()
    nikon.client.CreateObject.return_value = nikon.ctrl
    nikon.ctrl.Devices.Count = 0
    with pytest.raises(RuntimeError, match=r"^No camera connected\.$"):
        nikon.connect()


@pytest.mark.parametrize("missing", [False, True])
def test_camera_original_settings(nikon, missing, monkeypatch, caplog):
    import pickle
    from types import SimpleNamespace
    from unittest.mock import PropertyMock

    from lda.hardware.cameras.direct_camera import nikon_backend, worker
    from lda.hardware.cameras.direct_camera.protocol import Command, Reply

    caplog.set_level("INFO")
    nikon.live = False
    nikon.error = nikon.events = None
    nikon.client = Mock()
    nikon.client.CreateObject.return_value = nikon.ctrl
    nikon.ctrl.Devices.Count = 1
    nikon.ctrl.Devices.Item.return_value.Address = "USB"
    stream = nikon.ctrl.ImageStream
    stream.Format.RawValue = 7
    stream.Resolution.RawValue = 8
    stream.Resolution.EnumSet.Count = 0
    for param, before, after in [(stream.Format, "Y16", "Y8"),
                                 (stream.Resolution, "640 x 480", "1280 x 1024")]:
        type(param).DisplayString = PropertyMock(side_effect=[
            RuntimeError("getter failed") if missing else before, after, before])
    nikon.info = Mock(return_value=dict(mode="Auto", exposure_display="4 s", exposure_raw=17,
                                        gain=0, gain_display=None if missing else "1.00x"))
    monkeypatch.setattr(nikon_backend, "Nikon", lambda *_: nikon)
    monkeypatch.setattr(worker, "Ring", Mock())
    monkeypatch.setattr(worker, "sys", SimpleNamespace(maxsize=sys.maxsize,
                                                       flags=SimpleNamespace(utf8_mode=1)))
    pipe = Mock()
    pipe.recv.side_effect = [Command(1, "connect", 1), Command(2, "quit", 1)]
    worker.run(pipe, None, None, "nikon", None, False)
    replies = [pickle.loads(call.args[0]) for call in pipe.send_bytes.call_args_list]
    client = DirectCameraClient("simulated")
    client._pipe = Mock()
    client._pipe.recv.return_value = next(m for m in replies if isinstance(m, Reply))
    assert client._receive().result["exposure_raw"] == 17
    assert (stream.Format.RawValue, stream.Resolution.RawValue) == (7, 8)
    fmt, size, gain = ("unavailable",) * 3 if missing else ("Y16", "640 x 480", "1.00x")
    assert [line for line in caplog.messages if "Camera original" in line] == [
        f"Camera original Format=7 ({fmt}) Resolution=8 ({size}) mode=Auto "
        f"exposure=4 s (raw=17) gain=0 ({gain})"]


@pytest.mark.parametrize("fault", [None, "invalid", "hang"])
def test_frame_watchdog_summary(fault, caplog):
    import threading
    from types import SimpleNamespace
    from lda.ui.camera_feed import CameraFeed
    from lda.ui.panels.microscope import MicroscopePanel

    camera = DirectCameraClient("simulated", fault=fault, diagnostics=True)
    feed = CameraFeed()
    feed.client = camera
    feed.state = "live"
    feed.stop = threading.Event()
    feed.frame = None
    feed.live_since = feed.last_ns = time.monotonic_ns()
    try:
        camera.connect()
        camera.set_exposure_ms(5000)  # One event before the next simulated exposure.
        camera.start_live()
        if fault is None:
            wait_for(feed.latest_frame)
        camera.timeout = .5 if fault == "hang" else 5
        panel = SimpleNamespace(feed=feed, direct_active=True, period_ms=None, frame_number=0,
                                wait_ns=time.monotonic_ns() - 4_000_000_000)
        MicroscopePanel._camera_frame(panel)
        assert feed.stop.is_set() and "frame watchdog timeout" in caplog.text
        feed._cleanup()
        line, = [s for s in caplog.messages if "Camera lost Live" in s]
        assert "records" not in line
        if fault == "hang":
            assert "stats unavailable" in line
            assert "stop timeout" in camera.last_error
        elif fault == "invalid":
            assert "OnNewImage=1 published=0" in line and "'frame_number_minus_one': 1" in line
            assert "last_frame=none age=none" in line
        else:
            assert "OnNewImage=1 published=1" in line and "'frame_number_minus_one': 0" in line
            assert "last_frame=0 age=" in line and float(line.split("age=")[-1][:-1]) >= 0
    finally:
        camera.release()


def test_camera_log_overflow_and_recovery(caplog):
    import logging
    import multiprocessing as mp
    import threading
    from lda.hardware.cameras.direct_camera.worker_log import Forward, _receive, _LIMIT, _SLOTS

    caplog.set_level("INFO")
    context = mp.get_context("spawn")
    memory = SharedMemory(create=True, size=_LIMIT * _SLOTS)
    free, ready = context.Semaphore(_SLOTS), context.Semaphore(0)
    stopped = threading.Event()
    handler = Forward((memory.name, free, ready))
    thread = threading.Thread(target=_receive, args=(memory, free, ready, stopped, None), daemon=True)
    record = logging.LogRecord("comtypes.client", logging.INFO, "", 0, "message", (), None)
    try:
        for _ in range(_SLOTS + 10):
            handler.handle(record)
        assert handler.dropped == 10
        thread.start()
        wait_for(lambda: caplog.messages.count(record.msg) == _SLOTS)
        handler.report_drops()
        wait_for(lambda: "Camera worker dropped 10 log records" in caplog.messages)
        assert handler.dropped == 0
        record.msg = "恢复 %s"
        record.args = ("OK",)
        handler.handle(record)
    finally:
        handler.memory.close()
        memory.unlink()
        stopped.set()
        if thread.ident is None:
            thread.start()
        thread.join(2)
    assert not thread.is_alive()
    assert caplog.messages[-1] == "恢复 OK" and caplog.records[-1].name == "comtypes.client"


def test_lost_on_read_error_without_diagnostics(caplog, monkeypatch):
    from lda.ui import camera_feed

    camera = DirectCameraClient("simulated", fault="read_error")
    monkeypatch.setattr(camera_feed, "DirectCameraClient", lambda *_: camera)
    feed = camera_feed.CameraFeed()
    try:
        assert feed.start(True)
        feed.thread.join(10)  # No Qt event delivery before cleanup.
        assert not feed.thread.is_alive()
        line, = [s for s in caplog.messages if "Camera lost Live" in s]
        assert "OnNewImage=1 published=0" in line and "'read_error': 1" in line
        assert "last_frame=none age=none" in line
    finally:
        feed.shutdown()


def _exit_before_log_setup(*args):
    import os
    os._exit(42)


@pytest.mark.parametrize("early_exit", [False, True])
def test_worker_log_setup_failure(monkeypatch, capfd, early_exit):
    import threading
    from lda.hardware.cameras.direct_camera import client

    original = client.channel
    readers = []
    names = []

    def channel(*args):
        before = set(threading.enumerate())
        (name, free, ready), finish = original(*args)
        readers.extend(t for t in threading.enumerate() if t not in before and t.name == "CameraWorker")
        names.append(name)
        # Force the spawned worker to fail while opening only the logging segment.
        return (name if early_exit else name + "_missing", free, ready), finish

    monkeypatch.setattr(client, "channel", channel)
    if early_exit:
        monkeypatch.setattr(client, "run", _exit_before_log_setup)
    camera = DirectCameraClient("simulated")
    try:
        if early_exit:
            with pytest.raises((EOFError, OSError)):
                camera.connect()
        else:
            assert camera.connect()["model"] == "Simulated"
            camera.start_live()
            wait_for(camera.latest_frame)
    finally:
        camera.release()
    reader, = readers
    reader.join(2)
    assert not reader.is_alive()
    with pytest.raises(FileNotFoundError):
        SharedMemory(names[0]).close()
    if not early_exit:
        stderr = capfd.readouterr().err
        assert "Camera worker log channel unavailable" in stderr
        assert "OnNewImage event 1" in stderr


@pytest.mark.parametrize("summary", [{}, {"last_frame": ()}])
def test_release_result_survives_bad_live_summary(summary, caplog):
    from lda.ui.camera_feed import CameraFeed

    feed = CameraFeed()
    feed._lost = True
    feed.client = Mock(live_summary=summary, cleanup_report={})
    feed.client.release.return_value = {}
    result = Mock()
    feed._result.connect(result)
    feed._cleanup()
    result.assert_called_once_with("released", None)
    assert caplog.messages.count("Camera lost Live stats unavailable") == 1


def test_lost_while_paused_does_not_report_previous_live(caplog):
    import queue
    import threading
    from lda.ui.camera_feed import CameraFeed

    feed = CameraFeed()
    feed.state = "live"
    feed.stop = threading.Event()
    feed.last_ns = time.monotonic_ns()
    feed.commands = queue.Queue()
    client = feed.client = Mock(guard=None, event_errors=0, state="live", cleanup_report={})
    client.release.return_value = {}

    def pause():
        client.live_summary = dict(events=5, published=5, last_frame=(4, feed.last_ns), invalid_reasons={})
        client.state = "error"
        client.last_error = "lost while paused"

    client.stop_live.side_effect = pause
    feed.pause()
    feed._run()
    client.stop_live.assert_called_once()
    assert "Camera lost Live stats unavailable" in caplog.messages
    assert "OnNewImage=5" not in caplog.text
