"""Simulated DAQ backend.

Emulates a multiplexed M-series-like device and an Axopatch-style amplifier connected
to a membrane. It follows the same streaming contract as the NI backend:

* A virtual sample clock advances with wall time from start().
* read() returns every sample produced since the previous read (like a DAQ buffer),
  and raises HardwareError on input overflow.
* AO must be written ahead of the clock; running out raises an underflow error.

The electrical model (per sample, linear part via an IIR filter):
    command -> series resistance Rs -> membrane (R || C)  + stochastic pores (g each)
    -> additive Gaussian noise -> amplifier low-pass (4-pole Bessel at the filter setting)
    -> scaled to DAQ volts with the channel calibration -> clipped to the AI range.

Simulated timing says nothing about real-hardware synchronization.
"""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass

import numpy as np
from scipy import signal

from .base import DAQBackend, DeviceInfo, HardwareError


@dataclass
class SimModel:
    r_membrane: float = 1.0e9        # Ω
    r_series: float = 50.0e6         # Ω (pipette / access resistance)
    c_membrane: float = 20e-12       # F
    noise_rms_pa: float = 1.2        # after the amplifier filter
    vmon_noise_mv: float = 0.03
    pores: bool = True
    pore_conductance_ns: float = 0.25
    pore_open_rate: float = 0.08     # 1/s at 0 mV
    pore_voltage_e_fold: float = 45.0  # mV
    pore_close_rate: float = 1.5     # 1/s per open pore
    max_pores: int = 8


class SimulatedDAQ(DAQBackend):
    is_simulated = True
    sync_method = "Simulated: AI and AO share one virtual sample clock (not a hardware verification)."

    def __init__(self, profile, model: SimModel | None = None, seed: int | None = None):
        super().__init__(profile)
        self.model = model or SimModel()
        # Absolute sample -> voltage. None represents an open line (0 V).
        self.settings_schedule = {c.id: [(0, 2.5 if c.id == "tg_gain" else 8.)]
                                  for c in profile.setting_inputs()}
        self.rng = np.random.default_rng(200 if seed is None and self.settings_schedule else seed)
        self._lock = threading.Lock()
        self._running = False
        self._pending_error: str | None = None
        self._n_open = 0
        self.time_scale = 1.0  # tests may run the virtual clock faster than real time

    # ------------------------------------------------------------------
    @staticmethod
    def discover() -> list[DeviceInfo]:
        return [DeviceInfo(
            name="SimDev1", product="Simulated M-series device (PCI-6281-like)", serial="SIM-0001",
            ai_channels=[f"ai{i}" for i in range(16)], ao_channels=["ao0", "ao1"],
            ai_ranges=[0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0], ao_ranges=[5.0, 10.0],
            terminals=["RSE", "NRSE", "Differential"],
            max_single_rate=625_000, max_multi_rate=500_000, max_ao_rate=2_860_000,
            simulated=True, notes="No hardware is involved.")]

    def inject_error(self, message: str = "Simulated DAQ error: device not responding") -> None:
        self._pending_error = message

    # ------------------------------------------------------------------
    def start(self, initial_ao: np.ndarray) -> None:
        p = self.profile
        self.rate = float(p.sample_rate)
        self.inputs = p.inputs()
        self.outputs = p.outputs()
        n_ao = len(self.outputs)
        self._ao_cap = int(self.rate * 20)
        self._ao_buf = np.zeros((max(n_ao, 1), self._ao_cap))
        self._ao_written = 0
        self._delivered = 0
        self._in_buf_size = int(self.rate * 10)
        self._build_filters()
        self._running = False
        if n_ao:
            self.write_ao(initial_ao)
        self._t0 = time.perf_counter()
        self._running = True

    def _build_filters(self) -> None:
        m, fs = self.model, self.rate
        R, Rs, C = m.r_membrane, m.r_series, m.c_membrane
        b = np.array([R * C, 1.0]) / (R + Rs) * 1e9      # pA per mV
        a = np.array([Rs * R * C / (R + Rs), 1.0])
        self._elec_b, self._elec_a = signal.bilinear(b, a, fs)
        self._elec_zi = None
        fc = self.profile.amplifier.filter_khz * 1000.0
        self._fc = fc
        if fc < 0.45 * fs:
            self._amp_b, self._amp_a = signal.bessel(4, fc, fs=fs, norm="mag")
            self._noise_pre = m.noise_rms_pa * math.sqrt((fs / 2) / fc)
        else:
            self._amp_b, self._amp_a = np.array([1.0]), np.array([1.0])
            self._noise_pre = m.noise_rms_pa
        self._amp_zi = None

    def _elapsed_samples(self) -> int:
        return int((time.perf_counter() - self._t0) * self.rate * self.time_scale)

    # ------------------------------------------------------------------
    @staticmethod
    def check_ao_backlog(backlog: int) -> None:
        if backlog < 0:
            raise HardwareError("Simulated AO underflow: the non-regenerating stream ran out of samples.")

    def _checked_clock(self) -> int:
        elapsed = self._elapsed_samples()
        if self.outputs:
            self.check_ao_backlog(self._ao_written - elapsed)
        return elapsed

    def read(self, timeout: float) -> np.ndarray:
        if not self._running:
            raise HardwareError("Simulated device is not running.")
        n_ai = len(self.inputs)
        min_n = max(1, int(self.rate * 0.01))
        deadline = time.perf_counter() + timeout
        while True:
            if self._pending_error:
                msg, self._pending_error = self._pending_error, None
                raise HardwareError(msg)
            avail = self._checked_clock() - self._delivered
            if avail >= min_n:
                break
            if time.perf_counter() >= deadline:
                return np.empty((n_ai, 0))
            time.sleep(min(0.004, max(0.0005, (min_n - avail) / self.rate / self.time_scale)))
        if avail > self._in_buf_size:
            raise HardwareError(f"Input buffer overflow: {avail:,} samples waiting, buffer holds "
                                f"{self._in_buf_size:,}. Samples were lost.")
        k0, n = self._delivered, avail
        with self._lock:
            if self.outputs:
                idx = np.arange(k0, k0 + n) % self._ao_cap
                ao = self._ao_buf[:, idx]
            else:
                ao = np.zeros((0, n))
        raw = self._synthesize(k0, n, ao)
        self._delivered += n
        return raw

    def _find(self, chans, cid, role):
        for c in chans:
            if cid and c.id == cid:
                return c
        for c in chans:
            if c.role == role:
                return c
        return None

    def _synthesize(self, k0: int, n: int, ao: np.ndarray) -> np.ndarray:
        amp, m = self.profile.amplifier, self.model
        cmd_ch = self._find(self.outputs, amp.command_channel, "Command")
        if cmd_ch is not None:
            v_mv = cmd_ch.to_physical(ao[self.outputs.index(cmd_ch)])
        else:
            v_mv = np.zeros(n)

        if self._elec_zi is None:
            self._elec_zi = signal.lfilter_zi(self._elec_b, self._elec_a) * v_mv[0]
        i_pa, self._elec_zi = signal.lfilter(self._elec_b, self._elec_a, v_mv, zi=self._elec_zi)
        if m.pores:
            i_pa = i_pa + self._pore_current(v_mv)
        i_pa = i_pa + self.rng.normal(0.0, self._noise_pre, n)
        if self._amp_zi is None:
            self._amp_zi = signal.lfilter_zi(self._amp_b, self._amp_a) * i_pa[0]
        i_pa, self._amp_zi = signal.lfilter(self._amp_b, self._amp_a, i_pa, zi=self._amp_zi)

        cur_ch = self._find(self.inputs, amp.current_channel, "Current")
        vm_ch = self._find(self.inputs, amp.vmon_channel, "Voltage")
        t = (k0 + np.arange(n)) / self.rate
        out = np.empty((len(self.inputs), n))
        for i, c in enumerate(self.inputs):
            if c.id in self.settings_schedule:
                raw = np.zeros(n)
                for sample, volts in self.settings_schedule[c.id]:
                    if sample >= k0 + n:
                        break
                    raw[max(0, sample - k0):] = volts or 0.
            elif c is cur_ch:
                raw = c.to_raw(i_pa)
            elif c is vm_ch:
                raw = c.to_raw(v_mv + self.rng.normal(0.0, m.vmon_noise_mv, n))
            else:
                raw = 0.2 * np.sin(2 * np.pi * 0.2 * t + i) + self.rng.normal(0, 0.001, n)
            out[i] = np.clip(raw, -c.hw_range, c.hw_range)
        return out

    def _pore_current(self, v_mv: np.ndarray) -> np.ndarray:
        m, n = self.model, v_mv.size
        dt = 1.0 / self.rate
        open_count = np.empty(n)
        v_abs = float(np.mean(np.abs(v_mv)))
        k_on = m.pore_open_rate * math.exp(v_abs / m.pore_voltage_e_fold) if v_abs > 5 else 0.0
        pos, t_block = 0, n * dt
        t = 0.0
        while True:
            rate_on = k_on if self._n_open < m.max_pores else 0.0
            rate_off = m.pore_close_rate * self._n_open
            total = rate_on + rate_off
            if total <= 0:
                break
            t += self.rng.exponential(1.0 / total)
            if t >= t_block:
                break
            k = int(t / dt)
            open_count[pos:k] = self._n_open
            pos = k
            self._n_open += 1 if self.rng.random() < rate_on / total else -1
        open_count[pos:] = self._n_open
        return open_count * m.pore_conductance_ns * v_mv

    # ------------------------------------------------------------------
    def write_ao(self, data: np.ndarray) -> None:
        if not self.outputs:
            return
        data = np.atleast_2d(np.asarray(data, dtype=float))
        n = data.shape[1]
        with self._lock:
            backlog = self._ao_written - (self._checked_clock() if self._running else 0)
            if backlog + n > self._ao_cap:
                raise HardwareError("Output buffer overflow in simulated AO stream.")
            idx = np.arange(self._ao_written, self._ao_written + n) % self._ao_cap
            self._ao_buf[:, idx] = data
            self._ao_written += n

    def ao_backlog(self) -> int:
        if not self.outputs:
            return 0
        return self._ao_written - self._elapsed_samples()

    def input_backlog(self) -> int:
        return max(0, self._elapsed_samples() - self._delivered) if self._running else 0

    def input_buffer_size(self) -> int:
        return getattr(self, "_in_buf_size", 0)

    def stop(self) -> None:
        self._running = False

    def emergency_safe(self, values: dict[str, float]) -> bool:
        return True
