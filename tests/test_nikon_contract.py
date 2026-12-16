from unittest.mock import Mock

import pytest

from lda.hardware.cameras.direct_camera import DirectCameraClient
from lda.hardware.cameras.direct_camera.nikon_backend import options
from lda.hardware.cameras.direct_camera.simulated_backend import Simulated


def test_live_event_contract():
    camera = Simulated(Mock())
    camera.OnNewImage = Mock(wraps=camera.OnNewImage)
    camera.start()
    try:
        for _ in range(3):
            camera.next_frame = 0
            camera.pump()
        frames = [call.args[1] for call in camera.publish.call_args_list]
        assert frames == [0, 1, 2]
        for expected, call in enumerate(camera.OnNewImage.call_args_list):
            this, number, pointer = call.args
            assert this is None and type(number) is int and number == expected
            assert type(pointer).__name__ == "LP_tagVARIANT"
        assert camera.live_stats["frame_number_source"] == "event"
    finally:
        camera.stop()


def test_device_contract():
    camera = Simulated(Mock())
    camera.connect()
    try:
        other = DirectCameraClient("simulated")
        try:
            with pytest.raises(RuntimeError, match="already connected"):
                other.connect()
        finally:
            other.release()
        camera.start()
        with pytest.raises(RuntimeError, match="not reentrant"):
            camera.ctrl.LockDevice(0)
        for owner, name in ((camera.exposure, "Gain"), (camera.stream, "TransformGamma")):
            param = getattr(owner, name)
            assert "-536739836" in camera.probe_param(owner, name)["EnumSet_error"]
            with pytest.raises(RuntimeError) as caught:
                options(param)
            assert caught.value.hresult == -536739836
        info = camera.set_gain(2)
        assert info["gain_range"] == [0, 22] and "gain_options" not in info
        assert info["gain_step"] == 2 and info["gain_display"] == "1.40x"
        assert info["gain_multiplier"] == 1.4
        assert camera.set_gain(-1)["gain_step"] == 0
        assert camera.set_gain(23)["gain_step"] == 22
        assert camera.lock_depth == 1 and camera._locked
    finally:
        camera.disconnect()
    assert camera.lock_depth == 0 and not camera._locked
    camera.connect()
    camera.disconnect()


def test_replay_live_pointer():
    # Replay independently of the simulator's own event generator.
    camera = Simulated(Mock())
    camera.start()
    try:
        camera.OnNewImage(None, 0, object())
        data, number, _ = camera.publish.call_args.args
        assert number == 0
        assert data is not None
    finally:
        camera.stop()
