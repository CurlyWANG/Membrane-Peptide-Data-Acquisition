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
from .timing import Phases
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


class ShortBuffer(ValueError):
    pass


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
        raise ShortBuffer(f"incomplete camera buffer: {len(data)} < {expected}")
    return data[:expected]


def gain_fields(step, display):
    fields = dict(gain=step, gain_step=step, gain_display=display)
    if isinstance(display, str):
        match = re.fullmatch(r"(?:[xX×]\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*[xX×倍])",
                             display.strip())
        if match:
            fields["gain_multiplier"] = float(match[1] or match[2])
    return fields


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


def property_names(obj):
    # Inspect the generated interface hierarchy without invoking unrelated getters.
    names = {name for cls in type(obj).__mro__ for name, value in vars(cls).items()
             if isinstance(value, property)}
    for cls in type(obj).__mro__:
        for collection in ("_methods_", "_disp_methods_"):
            for member in vars(cls).get(collection) or ():
                if "propget" in getattr(member, "idlflags", ()):
                    names.add(member.name.removeprefix("_get_"))
    names.update(name for name, value in getattr(obj, "__dict__", {}).items()
                 if not callable(value))
    return sorted(name for name in names if not name.startswith("_"))


def _display(param):
    try:
        text = plain(param.DisplayString, "DisplayString")
        return text if isinstance(text, str) and text else "unavailable"
    except Exception:
        return "unavailable"


class Nikon:
    diagnostics = False
    contrast_path = None
    original = None
    lock_depth = 0
    event_errors = 0
    first_event_error = ""
    _logged_image_args = False

    def __init__(self, publish, timing=None):
        self.timing = timing or Phases()
        self.timing.begin("comtypes_import")
        sys.coinit_flags = 2  # COINIT_APARTMENTTHREADED, applied on first import
        import comtypes.client as client
        import comtypes.client.dynamic

        self.client = client
        self.publish = publish
        self.timing.begin("get_module")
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
        if not hasattr(self, "timing"):
            self.timing = Phases()
        self.timing.begin("create_object")
        self.ctrl = self.client.CreateObject(CONTROLLER)
        self.timing.begin("select_device")
        devices = self.ctrl.Devices
        selected = None
        for index in range(int(plain(devices.Count, "Devices.Count", numeric=True))):
            item = devices.Item(index)
            address = plain(item.Address, "Address")
            log.info("Device %d Address=%s", index, address)
            if selected is None and "DEMO" not in address.upper():
                selected = item
        if selected is None:
            raise RuntimeError("No camera connected.")
        self.ctrl.Device = selected
        self.device = self.ctrl.Device
        self.timing.begin("device_connect")
        self.device.Connect()
        self.timing.begin("pump_after_connect")
        self.pump(.5)
        self.timing.begin("format_resolution")
        self.stream = self.ctrl.ImageStream
        self.exposure = self.ctrl.Exposure
        size = self.param(self.stream.Resolution)
        fmt = self.param(self.stream.Format)
        self.original = (plain(fmt.RawValue, "Format", numeric=True),
                         plain(size.RawValue, "Resolution", numeric=True))
        self.original_display = _display(fmt), _display(size)
        del fmt
        with self.edit():
            self._set_stream("Format", self.symbol("FormatY8"))
            try:
                resolution = next(raw for label, raw in options(size)
                                  if re.search(r"1280\D+1024", label))
            except Exception:
                resolution = self.symbol("Size1280x1024")
            self._set_stream("Resolution", resolution)
        self.timing.begin("attach_events")
        self.events = self.client.GetEvents(self.device, self,
                                             interface=self.symbol("_IDeviceEvents"))
        self.timing.begin("read_info")
        properties, candidates = self.probe_sdk()
        result = self.info()
        if self.diagnostics:
            result.update(sdk_properties=properties, contrast_candidates=candidates,
                          probe_params=self.probes)
        return result

    def probe_param(self, obj, name, *, limits=True, skip_scalar=False):
        entry = dict(DisplayString=None, RawValue=None)
        try:
            value = getattr(obj, name)
            if skip_scalar and (value is None or isinstance(value, (bool, int, float, str, bytes))):
                return None
            try:
                value = self.param(value)
            except Exception:
                pass  # Preserve independent reads and their original SDK errors.
        except Exception as exc:
            return dict(entry, error=str(exc) or repr(exc))

        for key in ("DisplayString", "RawValue"):
            try:
                entry[key] = plain(getattr(value, key), key)
            except Exception as exc:
                entry[key + "_error"] = str(exc) or repr(exc)
        if limits:
            try:
                items = options(value)
                entry["EnumSet"] = dict(Count=len(items), items=items)
                if items:
                    return entry
            except Exception as exc:
                code = getattr(exc, "hresult", None)
                entry["EnumSet_error"] = f"{code}: {exc}" if code is not None else repr(exc)
            try:
                entry["Range"] = [plain(getattr(value, key), key, numeric=True)
                                  for key in ("RangeLowerLimit", "RangeHigherLimit")]
            except Exception as exc:
                entry["Range_error"] = str(exc) or repr(exc)
        return entry

    def details(self, *, limits=False):
        return {name: self.probe_param(self.exposure, name, limits=limits)
                for name in ("DetailedGain", "DetailedTime")}

    def probe_sdk(self):
        properties, candidates = {}, {}
        self.probes = {}
        if self.diagnostics:
            self.probes["ImageStream.Transform"] = self.probe_param(self.stream, "Transform")
            self.probes.update({"Exposure." + k: v for k, v in self.details(limits=True).items()})
            for group in ("Levels", "Effects"):
                properties[group] = []
                try:
                    obj = getattr(self.ctrl, group)
                    properties[group] = property_names(obj)
                except Exception as exc:
                    self.probes[group] = {"error": str(exc)}
                    continue
                for name in properties[group]:
                    entry = self.probe_param(obj, name, skip_scalar=True)
                    if entry is not None:
                        self.probes[f"{group}.{name}"] = entry
        self.contrast_path = None
        for label, attr in (("controller", "ctrl"), ("ImageStream", "stream"),
                            ("Exposure", "exposure")):
            try:
                obj = getattr(self, attr)
                names = property_names(obj)
            except Exception as exc:
                log.warning("Cannot list %s properties: %s", label, exc)
                names = []
            properties[label] = names
            for name in names:
                if self.diagnostics and name.lower() == "transform":
                    path = f"{label}.{name}"
                    candidates[path] = self.probes.get(path) or self.probe_param(obj, name)
                    continue
                if not re.search("contrast|lut|tone|gamma|curve", name, re.I):
                    continue
                explicit = name.lower() in ("contrast", "contrastmode")
                if not explicit and not self.diagnostics:
                    continue
                entry = candidates[f"{label}.{name}"] = {}
                try:
                    param = getattr(obj, name)
                    try:
                        param = self.param(param)
                    except Exception:
                        pass  # DisplayString may work even if RawValue fails.
                except Exception as exc:
                    entry["error"] = str(exc)
                    continue
                for key in ("DisplayString", "RawValue", "EnumSet"):
                    if not self.diagnostics and key != "DisplayString":
                        continue
                    try:
                        entry[key] = (options(param) if key == "EnumSet" else
                                      plain(getattr(param, key), key, numeric=key == "RawValue"))
                    except Exception as exc:
                        entry[key + "_error"] = str(exc)
                if explicit and isinstance(entry.get("DisplayString"), str) and not self.contrast_path:
                    self.contrast_path = attr, name
        return properties, candidates

    def contrast_display(self):
        if self.contrast_path:
            attr, name = self.contrast_path
            try:
                param = getattr(getattr(self, attr), name)
                try:
                    display = param.DisplayString
                except Exception:
                    display = self.param(param).DisplayString
                return plain(display, "contrast")
            except Exception:
                log.warning("Cannot read %s.%s", attr, name)
        return None

    def gain_info(self):
        try:
            gain = self.param(self.exposure.Gain)
            try:
                display = plain(gain.DisplayString, "Gain.DisplayString")
            except Exception:
                display = None
            result = gain_fields(plain(gain.RawValue, "Gain.RawValue", numeric=True), display)
            try:
                choices = options(gain)
                log.info("Gain.EnumSet readable, count=%d", len(choices))
            except Exception as exc:
                log.info("Gain.EnumSet unreadable, count=unknown: %s", exc)
                choices = []
            if choices:
                result["gain_options"] = choices
            else:
                result["gain_range"] = [gain.RangeLowerLimit, gain.RangeHigherLimit]
            return result
        except Exception:
            return gain_fields(None, None)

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
                    contrast=self.contrast_display(), **self.gain_info())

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

    live_stats = None

    def reset_live_stats(self):
        self._event_count = 0
        self.live_stats = dict(
            frame_number_source=None, first_frame_numbers=[], first_invalid_reason=None,
            invalid_reasons=dict(frame_number_minus_one=0, no_integer_argument=0,
                                 read_error=0, short_buffer=0))

    def _invalid(self, reason, detail):
        stats = self.live_stats
        stats["invalid_reasons"][reason] += 1
        if stats["first_invalid_reason"] is None:
            stats["first_invalid_reason"] = f"{reason}: {detail}"

    @_event_callback
    def OnNewImage(self, this, *args):
        arrival = time.monotonic_ns()
        if not self._logged_image_args:
            self._logged_image_args = True
            log.info("OnNewImage after this: count=%d types=%s", len(args),
                     tuple(type(arg).__name__ for arg in args))
            if len(args) > 1:
                try:
                    value = args[1].contents.value
                    if type(value) in (int, float, bool, str):
                        log.info("OnNewImage argument 2 value=%.120r", value)
                except Exception:
                    pass  # Optional SDK metadata, never needed for capture.
        if not self.live or self.error is not None:
            return
        if self.live_stats is None:
            self.reset_live_stats()
        stats = self.live_stats
        self._event_count += 1
        for arg in args:
            if isinstance(arg, int) and not isinstance(arg, bool):
                number = plain(arg, "FrameNumber", numeric=True)
                if stats["frame_number_source"] is None:
                    stats["frame_number_source"] = "event"
                break
        else:
            number = self._event_count
            if stats["frame_number_source"] != "counter":
                log.warning("OnNewImage has no integer argument, using counter")
            stats["frame_number_source"] = "counter"
            stats["invalid_reasons"]["no_integer_argument"] += 1
        if self._event_count <= 5:
            stats["first_frame_numbers"].append(number)
            log.info("OnNewImage event %d frame_number=%d", self._event_count, number)

        try:
            if number == -1:
                self._invalid("frame_number_minus_one", "SDK frame number -1")
                self.publish(None, number, arrival)
                return
            try:
                outputs = self.stream.ReadBuffer()
            except Exception as exc:
                self._invalid("read_error", repr(exc))
                raise
            try:
                data = decode_buffer(outputs, PIXELS)
            except Exception as exc:
                self._invalid("short_buffer" if isinstance(exc, ShortBuffer) else "read_error",
                              repr(exc))
                raise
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
