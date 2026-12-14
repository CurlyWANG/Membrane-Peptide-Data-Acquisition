"""Only instantiated on the spawned worker's main thread."""

import re
import sys
import time
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path

import numpy as np

from .frames import HEIGHT, PIXELS, WIDTH
from .values import plain

CONTROLLER = "Nikon.DsCamera.CameraController"


def sdk_directory():
    import winreg
    try:
        clsid = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, CONTROLLER + r"\CLSID")
        dll = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\InprocServer32")
        return Path(dll.strip('"')).parent
    except OSError:
        return Path(r"C:\Program Files\Nikon\Shared\Bin")


def modules(client, directory, prefix):
    cache = Path(client.gen_dir).resolve() if client.gen_dir else None
    marker = None
    if (cache and prefix and Path(prefix).resolve() in cache.parents
            and cache.name == "gen" and cache.parent.name == "comtypes"):
        marker = cache / ".lda-nikon-complete"
        if not marker.exists():
            for path in cache.glob("*.py"):
                if path.name != "__init__.py":
                    path.unlink()
            for path in cache.glob("__pycache__/*.pyc"):
                if path.parent.is_symlink():
                    continue
                path.unlink()
        marker.unlink(missing_ok=True)
    result = [client.GetModule(str(directory / name))
              for name in ("DsCamera2.dll", "MipParam2.dll", "DsU2.exe")]
    if marker:
        marker.touch()
    return result


def milliseconds(text):
    normalized = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text.strip().lower())
    match = re.fullmatch(r"(\d+(?:\.\d+)?(?:/\d+)?)\s*(ms|s|us|µs|μs)?",
                         normalized.replace(",", "."))
    if not match:
        raise ValueError(text)
    value, unit = match.groups()
    return float(Fraction(value)) * (1000 if unit == "s" else .001 if unit in
                                     ("us", "µs", "μs") else 1)


def nearest(options, target, parse=milliseconds):
    choices = []
    for label, raw in options:
        try:
            choices.append((parse(label), raw))
        except (ValueError, ZeroDivisionError):
            continue
    if not choices:
        raise ValueError("no numeric camera settings")
    return min(choices, key=lambda item: abs(item[0]-target))


def decode_buffer(outputs, expected):
    length = next(x for x in outputs if isinstance(x, int))
    value = next(x for x in outputs if isinstance(x, str))
    data = value.encode("utf-16-le", "surrogatepass")[:length]
    if length < expected or len(data) < expected:
        raise ValueError("incomplete camera buffer")
    return data[:expected]


def options(param):
    values = param.EnumSet
    result = []
    for i in range(1, values.Count+1):
        item = values.Item(i)
        result.append((item.DisplayString, item.RawValue))
    return plain(result, "options")


def set_raw(param, value):
    param.RawValue = plain(value, "RawValue", numeric=True)


class Nikon:
    def __init__(self, publish):
        sys.coinit_flags = 2  # COINIT_APARTMENTTHREADED, applied on first import
        import comtypes.client as client
        import comtypes.client.dynamic

        self.client = client
        self.publish = publish
        self.libs = modules(client, sdk_directory(),
                            sys.prefix if sys.prefix != sys.base_prefix else None)
        self.live = self.locked = False
        self.device = self.events = self.error = None
        self.capture_event = None

    def symbol(self, name):
        for lib in self.libs:
            if hasattr(lib, name):
                return getattr(lib, name)
        raise LookupError(name)

    def param(self, value):
        for wrap in (lambda x: x, lambda x: self.client.GetBestInterface(x),
                     lambda x: self.client.dynamic.Dispatch(x)):
            try:
                obj = wrap(value)
                obj.RawValue
                return obj
            except Exception:
                continue
        raise RuntimeError("unreadable camera parameter")

    @contextmanager
    def edit(self):
        self.ctrl.LockDevice(5000)
        self.locked = True
        try:
            yield
        finally:
            self.unlock()

    def unlock(self):
        if self.locked:
            self.ctrl.UnlockDevice()
            self.locked = False

    def connect(self):
        self.ctrl = self.client.CreateObject(CONTROLLER)
        devices = self.ctrl.Devices
        for index in range(devices.Count):
            item = devices.Item(index)
            if "DEMO" not in item.Address.upper():
                self.ctrl.Device = item
                break
        else:
            raise RuntimeError("相机未连接")
        self.device = self.ctrl.Device
        self.device.Connect()
        self.pump()
        self.stream = self.ctrl.ImageStream
        self.exposure = self.ctrl.Exposure
        with self.edit():
            size = self.param(self.stream.Resolution)
            try:
                resolution = next(raw for label, raw in options(size)
                                  if label.strip().lower() == "1280x1024")
            except Exception:
                resolution = self.symbol("Size1280x1024")
            set_raw(size, resolution)
            set_raw(self.param(self.stream.Format), self.symbol("FormatY8"))
        self.events = self.client.GetEvents(self.device, self,
                                             interface=self.symbol("_IDeviceEvents"))
        return self.info()

    def gain_info(self):
        try:
            gain = self.param(self.exposure.Gain)
            try:
                choices = options(gain)
            except Exception:
                choices = []
            if choices:
                return dict(gain=gain.RawValue, gain_display=gain.DisplayString,
                            gain_options=choices)
            return dict(gain=gain.RawValue,
                        gain_range=[gain.RangeLowerLimit, gain.RangeHigherLimit])
        except Exception:
            return dict(gain=None, gain_display="不支持")

    def info(self):
        value = self.param(self.exposure.Time)
        display = plain(value.DisplayString, "exposure_display")
        try:
            exposure_ms = milliseconds(display)
        except (ValueError, ZeroDivisionError):
            exposure_ms = None
        mode = self.param(self.exposure.Mode)
        try:
            auto = plain(self.symbol("ExposureAuto"), "ExposureAuto", numeric=True)
            available = any(raw == auto for _, raw in options(mode))
            enabled = plain(mode.RawValue, "exposure_mode", numeric=True) == auto
        except Exception:
            available = enabled = False
        return dict(auto_available=available, auto=enabled, model=self.param(self.ctrl.Model).DisplayString,
                    resolution=self.param(self.stream.Resolution).DisplayString,
                    format=self.param(self.stream.Format).DisplayString,
                    mode=mode.DisplayString,
                    exposure_ms=exposure_ms, exposure_display=display,
                    exposure_raw=value.RawValue, exposure_options=options(value),
                    **self.gain_info())

    def set_exposure(self, ms):
        with self.edit():
            set_raw(self.param(self.exposure.Mode), self.symbol("ExposureManual"))
            value = self.param(self.exposure.Time)
            set_raw(value, nearest(options(value), ms)[1])
        return self.info()

    def set_auto(self, enabled):
        with self.edit():
            set_raw(self.param(self.exposure.Mode), self.symbol(
                "ExposureAuto" if enabled else "ExposureManual"))
        return self.info()

    def set_gain(self, target):
        info = self.gain_info()
        if info["gain"] is not None:
            if "gain_range" in info:
                lo, hi = (plain(v, f"gain_range[{i}]", numeric=True)
                          for i, v in enumerate(info["gain_range"]))
                raw = min(hi, max(lo, target))
                if isinstance(plain(info["gain"], "gain", numeric=True), int):
                    raw = round(raw)
            else:
                try:
                    raw = nearest(info["gain_options"], target,
                                  lambda s: float(s.lower().removesuffix("db").strip()))[1]
                except ValueError:
                    values = (plain(v, f"gain_options[{i}][1]", numeric=True)
                              for i, (_, v) in enumerate(info["gain_options"]))
                    raw = min(values, key=lambda v: abs(v-target))
            with self.edit():
                set_raw(self.param(self.exposure.Gain), raw)
        return self.info()

    def snapshot(self, bits):
        failure = None
        try:
            with self.edit():
                set_raw(self.param(self.stream.Format), self.symbol(f"FormatY{bits}"))
            self.stream.Snapshot(self.symbol("RenderBuffer"))
            data = decode_buffer(self.stream.ReadBuffer(), PIXELS * (bits//8))
            return np.frombuffer(data, "u1" if bits == 8 else "<u2").reshape(HEIGHT, WIDTH)
        except BaseException as exc:
            failure = exc
            raise
        finally:
            if bits != 8:
                try:
                    with self.edit():
                        set_raw(self.param(self.stream.Format), self.symbol("FormatY8"))
                except Exception as exc:
                    if failure is None:
                        raise
                    failure.add_note(f"Failed to restore Y8: {exc!r}")

    def start(self):
        self.live = True
        self.stream.Start(self.symbol("RenderBuffer"))

    def OnNewImage(self, this, FrameNumber):
        arrival = time.monotonic_ns()
        if self.live:
            try:
                data = None if FrameNumber == -1 else decode_buffer(self.stream.ReadBuffer(), PIXELS)
                self.publish(data, FrameNumber, arrival)
            except Exception as exc:
                self.error = exc

    def OnCapturingEvent(self, this, *args):
        self.capture_event = repr(args)

    def pump(self):
        self.client.PumpEvents(.005)
        if self.error:
            error, self.error = self.error, None
            raise error

    def stop(self):
        if self.live:
            self.stream.Stop()
            self.live = False

    def disconnect(self):
        try:
            self.stop()
        finally:
            try:
                self.unlock()
            finally:
                if self.device is not None:
                    device, self.device = self.device, None
                    try:
                        self.pump()
                    finally:
                        try:
                            device.Disconnect()
                        finally:
                            try:
                                self.pump()
                            finally:
                                if self.events is not None:
                                    events, self.events = self.events, None
                                    events.disconnect()
