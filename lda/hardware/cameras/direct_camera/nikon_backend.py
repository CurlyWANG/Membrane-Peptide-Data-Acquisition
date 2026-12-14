"""Only instantiated on the spawned worker's main thread."""

import logging
import re
import shutil
import sys
import time
import traceback
from contextlib import ExitStack, contextmanager
from fractions import Fraction
from pathlib import Path

import numpy as np

from .frames import HEIGHT, PIXELS, WIDTH
from .values import plain

log = logging.getLogger(__name__)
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
            for path in cache.glob("*"):
                if path.is_symlink():
                    path.unlink()
                elif path.is_dir():
                    shutil.rmtree(path)
                elif path.suffix == ".py" and path.name != "__init__.py":
                    path.unlink()
        marker.unlink(missing_ok=True)
    result = []
    for name in ("DsCamera2.dll", "MipParam2.dll", "DsU2.exe"):
        try:
            result.append(client.GetModule(str(directory / name)))
        except Exception as exc:
            log.error("GetModule %s failed: %s", name, exc)
            raise
    if marker:
        marker.touch()
    return result


def milliseconds(text):
    """DS-Qi1Mc bare shutter speeds are denominators: 40 means 1/40 s."""
    if not isinstance(text, str):
        raise ValueError(text)
    normalized = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text.strip().lower())
    match = re.fullmatch(r"(\d+(?:\.\d+)?(?:/\d+)?)\s*(ms|s|us|µs|μs)?",
                         normalized.replace(",", "."))
    if not match:
        raise ValueError(text)
    value, unit = match.groups()
    amount = float(Fraction(value))
    if amount <= 0:
        raise ValueError(text)
    if unit is None and "/" not in value:
        return 1000 / amount
    if unit == "ms":
        return amount
    if unit in ("us", "µs", "μs"):
        return amount / 1000
    return amount * 1000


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
    length, value = 0, outputs
    if isinstance(outputs, tuple):
        length = next((v for v in outputs if isinstance(v, int)), 0)
        value = next((v for v in outputs if not isinstance(v, int)), None)
    value = getattr(value, "value", value)
    data = value.encode("utf-16-le", "surrogatepass") if isinstance(value, str) else value
    if not isinstance(data, bytes):
        raise ValueError("incomplete camera buffer")
    if 0 < length < len(data):
        data = data[:length]
    if len(data) < expected:
        raise ValueError("incomplete camera buffer")
    return data[:expected]


def options(param):
    values = param.EnumSet
    result = []
    for i in range(1, int(plain(values.Count, "EnumSet.Count", numeric=True)) + 1):
        item = values.Item(i)
        if isinstance(item, tuple):
            item = item[0]
        result.append((item.DisplayString, item.RawValue))
    return plain(result, "options")


def set_raw(param, value):
    param.RawValue = plain(value, "RawValue", numeric=True)


def _event_callback(handler):
    # Keep "this" explicit for comtypes. Bind the inner handler inside the guard.
    def callback(self, this=None, *args, **kwargs):
        try:
            handler(self, this, *args, **kwargs)
        except Exception:
            self.event_errors += 1
            if self.event_errors == 1:
                self.first_event_error = traceback.format_exc()
    return callback


class Nikon:
    original = None
    lock_depth = 0
    event_errors = 0
    first_event_error = ""
    _logged_image_args = False

    def __init__(self, publish):
        sys.coinit_flags = 2  # COINIT_APARTMENTTHREADED, applied on first import
        import comtypes.client as client
        import comtypes.client.dynamic

        self.client = client
        self.publish = publish
        self.libs = modules(client, sdk_directory(),
                            sys.prefix if sys.prefix != sys.base_prefix else None)
        self.live = False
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

    def lock(self):
        # Live holds the SDK lock. Nested edits cannot assume SDK reentrancy.
        if self.lock_depth == 0:
            self.ctrl.LockDevice(5000)
        self.lock_depth += 1

    @contextmanager
    def edit(self):
        self.lock()
        try:
            yield
        finally:
            self.unlock()

    def unlock(self):
        if self.lock_depth == 1:
            self.ctrl.UnlockDevice()
        if self.lock_depth:
            self.lock_depth -= 1

    def _set_stream(self, name, raw):
        param = self.param(getattr(self.stream, name))
        set_raw(param, raw)
        log.info("%s = %s", name, plain(param.DisplayString, name))

    def connect(self):
        self.ctrl = self.client.CreateObject(CONTROLLER)
        devices = self.ctrl.Devices
        selected = None
        for index in range(int(plain(devices.Count, "Devices.Count", numeric=True))):
            item = devices.Item(index)
            address = plain(item.Address, "Address")
            log.info("Device %d Address=%s", index, address)
            if selected is None and "DEMO" not in address.upper():
                selected = item
        if selected is None:
            raise RuntimeError("相机未连接")
        self.ctrl.Device = selected
        self.device = self.ctrl.Device
        self.device.Connect()
        self.pump(.5)
        self.stream = self.ctrl.ImageStream
        self.exposure = self.ctrl.Exposure
        size = self.param(self.stream.Resolution)
        self.original = (plain(self.param(self.stream.Format).RawValue, "Format", numeric=True),
                         plain(size.RawValue, "Resolution", numeric=True))
        with self.edit():
            self._set_stream("Format", self.symbol("FormatY8"))
            try:
                resolution = next(raw for label, raw in options(size)
                                  if re.search(r"1280\D+1024", label))
            except Exception:
                resolution = self.symbol("Size1280x1024")
            self._set_stream("Resolution", resolution)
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
                self._set_stream("Format", self.symbol(f"FormatY{bits}"))
            with self.edit():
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
                        self._set_stream("Format", self.symbol("FormatY8"))
                except Exception as exc:
                    if failure is None:
                        raise
                    failure.add_note(f"Failed to restore Y8: {exc!r}")

    def start(self):
        self.lock()
        self.live = True
        self.stream.Start(self.symbol("RenderBuffer"))

    @_event_callback
    def OnNewImage(self, this, *args):
        arrival = time.monotonic_ns()
        if not self._logged_image_args:
            self._logged_image_args = True
            log.info(
                "OnNewImage after this: count=%d types=%s", len(args),
                tuple(type(arg).__name__ for arg in args))
        if not self.live or self.error is not None:
            return
        # Missing or malformed frame numbers are dropped like the SDK's -1.
        try:
            number = int(plain(args[-1], "FrameNumber", numeric=True)) if args else -1
        except Exception:
            number = -1
        # Signature and capture-event errors only affect one notification.
        # Buffer or publication failures break Live and must escape via pump().
        try:
            data = None if number == -1 else decode_buffer(self.stream.ReadBuffer(), PIXELS)
            self.publish(data, number, arrival)
        except Exception as exc:
            self.error = exc
            raise

    @_event_callback
    def OnCapturingEvent(self, this, *args):
        self.capture_event = repr(args)

    def pump(self, seconds=.005):
        self.client.PumpEvents(seconds)
        if self.error:
            error, self.error = self.error, None
            raise error

    def stop(self):
        if self.live:
            try:
                self.stream.Stop()
            finally:
                self.live = False
                try:
                    self.pump(.5)
                finally:
                    self.unlock()

    def _restore(self):
        if self.original is None:
            return
        original, self.original = self.original, None
        try:
            with self.edit():
                for name, raw in zip(("Format", "Resolution"), original):
                    try:
                        self._set_stream(name, raw)
                    except Exception:
                        log.exception("Failed to restore %s", name)
        except Exception:
            log.exception("Failed to lock or unlock for camera restore")

    def _unlock_all(self):
        if self.lock_depth:
            self.ctrl.UnlockDevice()
            self.lock_depth = 0

    def disconnect(self):
        # Register in reverse so a failed cleanup step cannot skip later steps.
        with ExitStack() as cleanup:
            if self.events is not None:
                cleanup.callback(self.events.disconnect)
                self.events = None
            if self.device is not None:
                cleanup.callback(self.pump, .5)
                cleanup.callback(self.device.Disconnect)
                cleanup.callback(self.pump, .5)
                self.device = None
            cleanup.callback(self._unlock_all)
            cleanup.callback(self._restore)
            self.stop()
