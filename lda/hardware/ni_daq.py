"""NI-DAQmx backend (PCI-6281 and other devices with hardware-timed AI/AO).

STATUS: has run on the lab PC's NI card (see CHANGELOG 4.1.0-alpha.13), but no completed
docs/HARDWARE_VALIDATION.md acceptance run is recorded in this repository. Until one is, treat
AI/AO alignment and the safe-output behaviour as unverified (loopback first, never on a sample).

Synchronization scheme:
    * AI task: continuous, hardware sample clock at the profile rate.
    * AO task: continuous, regeneration disabled, sample clock source = /<dev>/ai/SampleClock.
      The AO task is started (armed) before the AI task, so the first AO sample is
      generated on the first AI sample clock edge. AO stream index k therefore maps
      to AI sample index k. Any fixed pipeline delay (DAC update vs. ADC conversion,
      multiplexer skew, amplifier filter) is measured in the loopback test.
"""
from __future__ import annotations

from dataclasses import replace
import logging
from math import isclose
import time

import numpy as np

from .base import DAQBackend, DeviceInfo, HardwareError

log = logging.getLogger(__name__)

try:  # the driver is optional so the program also runs on machines without NI software
    import nidaqmx
    from nidaqmx.constants import AcquisitionType, RegenerationMode, TaskMode, TerminalConfiguration
    from nidaqmx.stream_readers import AnalogMultiChannelReader
    from nidaqmx.stream_writers import AnalogMultiChannelWriter
    _IMPORT_ERROR = None
except Exception as exc:  # pragma: no cover - depends on the machine
    nidaqmx = None
    _IMPORT_ERROR = exc


def driver_status() -> str:
    if nidaqmx is None:
        return f"nidaqmx Python package not available ({_IMPORT_ERROR})."
    try:
        v = nidaqmx.system.System.local().driver_version
        return f"NI-DAQmx {v.major_version}.{v.minor_version}.{v.update_version}"
    except Exception as exc:
        return f"NI-DAQmx driver not found ({exc})."


def _terminal(name: str):
    mapping = {
        "Default": "DEFAULT", "RSE": "RSE", "NRSE": "NRSE",
        "Differential": "DIFF", "PseudoDifferential": "PSEUDO_DIFF",
    }
    key = mapping.get(name, "DEFAULT")
    return getattr(TerminalConfiguration, key, None) or getattr(TerminalConfiguration, "DIFFERENTIAL")


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


class NIDAQBackend(DAQBackend):
    is_simulated = False

    def __init__(self, profile):
        super().__init__(profile)
        self.ai_task = None
        self.ao_task = None
        self.device_info = None
        self.readback = None
        self._ao_written = 0
        dev = profile.device
        self.sync_method = (f"AO sample clock = /{dev}/ai/SampleClock; AO armed before AI start; "
                            f"AO index k == AI index k (requires loopback verification)")

    # ------------------------------------------------------------------
    @staticmethod
    def discover() -> list[DeviceInfo]:
        if nidaqmx is None:
            return []
        try:
            devices = list(nidaqmx.system.System.local().devices)
        except Exception as exc:
            log.warning("NI device discovery failed: %s", exc)
            return []
        out = []
        for dev in devices:
            def short(chans):
                return [c.name.split("/")[-1] for c in chans]

            def ranges(flat):
                flat = list(flat or [])
                return sorted({round(abs(flat[i + 1]), 6) for i in range(0, len(flat) - 1, 2)
                               if abs(flat[i] + flat[i + 1]) < 1e-9})

            ai = _safe(lambda: short(dev.ai_physical_chans), [])
            terms = []
            if ai:
                cfgs = _safe(lambda: dev.ai_physical_chans[0].ai_term_cfgs, []) or []
                names = {"RSE": "RSE", "NRSE": "NRSE", "DIFF": "Differential",
                         "DIFFERENTIAL": "Differential", "PSEUDO_DIFF": "PseudoDifferential"}
                terms = [names.get(getattr(c, "name", str(c)), str(c)) for c in cfgs]
            serial = _safe(lambda: dev.dev_serial_num, 0)
            out.append(DeviceInfo(
                name=dev.name,
                product=_safe(lambda: dev.product_type, "NI device"),
                serial=f"{serial:X}" if serial else "",
                ai_channels=ai,
                ao_channels=_safe(lambda: short(dev.ao_physical_chans), []),
                ai_ranges=_safe(lambda: ranges(dev.ai_voltage_rngs), []),
                ao_ranges=_safe(lambda: ranges(dev.ao_voltage_rngs), []),
                terminals=terms,
                max_single_rate=_safe(lambda: float(dev.ai_max_single_chan_rate), 0.0),
                max_multi_rate=_safe(lambda: float(dev.ai_max_multi_chan_rate), 0.0),
                max_ao_rate=_safe(lambda: float(dev.ao_max_rate), 0.0),
                simultaneous_sampling=bool(_safe(lambda: dev.ai_simultaneous_sampling_supported, False)),
                simulated=bool(_safe(lambda: dev.dev_is_simulated, False)),
            ))
        return out

    # ------------------------------------------------------------------
    def _readback(self):
        """Fail closed before any task starts. Read resolved terminals, including Default."""
        dev, p = self.device_info, self.profile
        if dev is None:
            log.warning("NI-DAQmx readback unavailable: missing device information.")
            raise HardwareError("Device information required for expanded AI readback.")
        self.ai_task.control(TaskMode.TASK_COMMIT)
        if self.ao_task is not None:
            self.ao_task.control(TaskMode.TASK_COMMIT)

        def clock_source(source):
            # Drivers may qualify local terminals with the device name.
            return (source or "").lstrip("/").lower().removeprefix(p.device.lower() + "/")

        def within_limit(value, limit):
            return value <= limit or isclose(value, limit)

        errors = []

        def read(label, getter):
            # A missing DAQmx property must block startup without hiding the rest.
            try:
                return getter()
            except Exception as exc:
                errors.append(f"{label} read failed: {exc}")
                return None

        timing = self.ai_task.timing
        raw_convert_source = read("ai_conv_src", lambda: timing.ai_conv_src)
        convert_source = clock_source(raw_convert_source)
        if not convert_source:
            errors.append("Unknown conversion clock source.")
        rate = read("AI sample rate", lambda: timing.samp_clk_rate)
        convert = read("ai_conv_rate", lambda: timing.ai_conv_rate)
        maximum = read("ai_conv_max_rate", lambda: timing.ai_conv_max_rate)
        aggregate = rate * len(self.inputs) if rate is not None else None
        rates_known = None not in (aggregate, convert, maximum)
        if not (rates_known and dev.max_multi_rate and within_limit(aggregate, dev.max_multi_rate)
                and within_limit(aggregate, convert) and within_limit(convert, maximum) and maximum < np.inf):
            errors.append(f"Invalid AI rates: aggregate {aggregate}, conversion {convert}, "
                          f"max conversion {maximum}, max multi {dev.max_multi_rate}.")
        if not dev.simulated and (not dev.serial or dev.serial == "0"):
            errors.append("Unknown device serial number.")
        result = dict(serial=dev.serial, product=dev.product, convert=convert,
                      convert_source=convert_source, terminals=[])
        diagnostic = dict(serial=dev.serial, product=dev.product, convert_source=raw_convert_source,
                          convert=convert, max_convert=maximum, aggregate=aggregate, max_multi=dev.max_multi_rate)
        resolved = []
        for task, expected, kind in ((self.ai_task, self.inputs, "ai"), (self.ao_task, self.outputs, "ao")):
            if not expected:
                continue
            raw_source = read(f"{kind} clock", lambda: task.timing.samp_clk_src)
            source = clock_source(raw_source)
            sample_rate = rate if kind == "ai" else read("AO sample rate", lambda: task.timing.samp_clk_rate)
            if sample_rate is None or not isclose(sample_rate, p.sample_rate):
                errors.append(f"{kind} sample rate mismatch: {sample_rate}.")
            # 12-18 PCI-6281: TASK_COMMIT returned ai/SampleClockTimebase for the default AI clock.
            if kind == "ai" and source not in ("onboardclock", "ai/sampleclocktimebase"):
                errors.append(f"Unexpected AI sample clock: {source}.")
            if kind == "ao" and source != "ai/sampleclock":
                errors.append(f"AO clock is not AI SampleClock: {source}.")
            result[kind] = source
            names = [c.id for c in expected]
            scan = read(f"{kind} scan", lambda: task.channel_names)
            details = dict(source=raw_source, rate=sample_rate, scan=scan, channels={})
            diagnostic[kind] = details
            if scan != names:
                errors.append(f"{kind} scan order mismatch.")
            if kind == "ai":
                details["read_order"] = read("AI read order", lambda: task.in_stream.channels_to_read.channel_names)
                if details["read_order"] != names:
                    errors.append("ai stream scan order mismatch.")
            for c in expected:
                ch = read(c.id, lambda: getattr(task, kind + "_channels")[c.id])
                if ch is None:
                    errors.append(f"{c.name}: missing channel.")
                    details["channels"][c.id] = None
                    continue
                physical = read(f"{c.id} physical", lambda: ch.physical_channel.name)
                low = read(f"{c.id} low", lambda: ch.ai_rng_low if c.is_input else ch.ao_min)
                high = read(f"{c.id} high", lambda: ch.ai_rng_high if c.is_input else ch.ao_max)
                values = dict(physical=physical, low=low, high=high)
                details["channels"][c.id] = values
                if (physical or "").lstrip("/").lower() != f"{p.device}/{c.physical}".lower():
                    errors.append(f"{c.name}: physical channel mismatch ({physical}).")
                if low is None or high is None or not isclose(low, -c.hw_range) or not isclose(high, c.hw_range):
                    errors.append(f"{c.name}: range mismatch ({low}, {high}).")
                if c.is_input:
                    values["terminal"] = read(f"{c.id} terminal", lambda: ch.ai_term_cfg.name)
                    term = {"DIFF": "Differential", "DIFFERENTIAL": "Differential",
                            "PSEUDO_DIFF": "PseudoDifferential", "NRSE": "NRSE",
                            "RSE": "RSE"}.get(values["terminal"])
                    if not term or c.terminal not in ("Default", term):
                        errors.append(f"{c.name}: unknown or mismatched terminal ({values['terminal']}).")
                    result["terminals"].append(term)
                    resolved.append(replace(c, terminal=term))
        errors.extend(p._diff_conflicts(resolved))
        log.info("NI-DAQmx readback: %s", diagnostic)
        if errors:
            raise HardwareError(" ".join(errors))
        return result

    def start(self, initial_ao: np.ndarray) -> None:
        self._ao_written = 0
        if nidaqmx is None:
            raise HardwareError(f"NI-DAQmx is not available: {_IMPORT_ERROR}")
        p = self.profile
        dev, rate = p.device, float(p.sample_rate)
        self.inputs, self.outputs = p.inputs(), p.outputs()
        try:
            self.ai_task = nidaqmx.Task("LDA_AI")
            for c in self.inputs:
                self.ai_task.ai_channels.add_ai_voltage_chan(
                    f"{dev}/{c.physical}", name_to_assign_to_channel=c.id,
                    terminal_config=_terminal(c.terminal), min_val=-c.hw_range, max_val=c.hw_range)
            self.ai_task.timing.cfg_samp_clk_timing(
                rate, sample_mode=AcquisitionType.CONTINUOUS, samps_per_chan=int(rate * 2))
            self.ai_task.in_stream.input_buf_size = int(rate * 10)
            self.reader = AnalogMultiChannelReader(self.ai_task.in_stream)

            if self.outputs:
                lead = initial_ao.shape[1]
                self.ao_task = nidaqmx.Task("LDA_AO")
                for c in self.outputs:
                    self.ao_task.ao_channels.add_ao_voltage_chan(
                        f"{dev}/{c.physical}", name_to_assign_to_channel=c.id,
                        min_val=-c.hw_range, max_val=c.hw_range)
                self.ao_task.timing.cfg_samp_clk_timing(
                    rate, source=f"/{dev}/ai/SampleClock",
                    sample_mode=AcquisitionType.CONTINUOUS, samps_per_chan=max(lead * 4, 4096))
                self.ao_task.out_stream.regen_mode = RegenerationMode.DONT_ALLOW_REGENERATION
                self.ao_task.out_stream.output_buf_size = max(lead * 4, 4096)
                self.writer = AnalogMultiChannelWriter(self.ao_task.out_stream, auto_start=False)
            if p.setting_inputs():
                self.readback = self._readback()
            if self.outputs:
                self.write_ao(initial_ao)
                self.ao_task.start()          # armed, waits for the AI sample clock
            self.ai_task.start()
        except Exception as exc:
            # AcquisitionEngine.start releases partially created tasks and
            # records any cleanup failure separately from this driver error.
            raise HardwareError(f"Could not start NI-DAQmx tasks on {dev}: {exc}") from exc

    def read(self, timeout: float) -> np.ndarray:
        n_ai = len(self.inputs)
        min_n = max(1, int(self.profile.sample_rate * 0.01))
        deadline = time.perf_counter() + timeout
        try:
            while True:
                avail = self.ai_task.in_stream.avail_samp_per_chan
                if avail >= min_n:
                    break
                if time.perf_counter() >= deadline:
                    return np.empty((n_ai, 0))
                time.sleep(0.002)
            buf = np.empty((n_ai, avail), dtype=np.float64)
            self.reader.read_many_sample(buf, number_of_samples_per_channel=avail, timeout=timeout + 1.0)
            return buf
        except Exception as exc:
            raise HardwareError(f"AI read failed: {exc}") from exc

    def write_ao(self, data: np.ndarray) -> None:
        if self.ao_task is None:
            raise HardwareError("AO write requested without an active AO task.")
        try:
            n = self.writer.write_many_sample(np.ascontiguousarray(data, dtype=np.float64), timeout=1.0)
            self._ao_written += n
        except Exception as exc:
            raise HardwareError(f"AO write failed: {exc}") from exc
        if n != data.shape[1]:
            raise HardwareError(f"Partial AO write: driver accepted {n} of {data.shape[1]} samples per channel.")

    @property
    def ao_samples_written(self) -> int:
        """Count confirmed by the driver, including any partial final write."""
        return self._ao_written

    def ao_backlog(self) -> int:
        if self.ao_task is None:
            return 0
        try:
            return self._ao_written - int(self.ao_task.out_stream.total_samp_per_chan_generated)
        except Exception as exc:
            raise HardwareError(f"AO status failed: {exc}") from exc

    def input_backlog(self) -> int:
        return _safe(lambda: int(self.ai_task.in_stream.avail_samp_per_chan), 0) if self.ai_task else 0

    def input_buffer_size(self) -> int:
        return _safe(lambda: int(self.ai_task.in_stream.input_buf_size), 0) if self.ai_task else 0

    def stop(self) -> None:
        close_errors = []
        for name in ("ao_task", "ai_task"):
            task = getattr(self, name, None)
            if task is not None:
                try:
                    task.stop()
                except Exception as exc:
                    log.warning("NI %s stop reported %s; closing task", name, exc)
                try:
                    task.close()
                except Exception as exc:
                    close_errors.append(f"{name}: {exc}")
                else:
                    setattr(self, name, None)
        if close_errors:
            raise HardwareError("Could not release NI tasks: " + ", ".join(close_errors))

    def emergency_safe(self, values: dict[str, float]) -> bool:
        """Static (software-timed) write of safe raw voltages after all tasks are stopped."""
        if nidaqmx is None or not values:
            return False
        try:
            with nidaqmx.Task("LDA_SAFE") as t:
                order = []
                for c in self.profile.outputs():
                    if c.id in values:
                        t.ao_channels.add_ao_voltage_chan(f"{self.profile.device}/{c.physical}",
                                                          min_val=-c.hw_range, max_val=c.hw_range)
                        order.append(values[c.id])
                if not order:
                    return False
                t.write(order if len(order) > 1 else order[0], auto_start=True)
                t.stop()
            return True
        except Exception as exc:
            log.error("Emergency safe output failed: %s", exc)
            return False
