"""Hardware configuration: channels, amplifier profile and hardware profile.

Nothing here is tied to a specific DAQ. Physical channel names are device-relative
("ai0", "ao1"); the device name is stored separately in the profile.

Calibration convention (all channels):
    physical = raw_daq_volts * scale + offset
    raw_daq_volts = (physical - offset) / scale
"""
from __future__ import annotations

import copy
import json
import math
import re
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Optional

ROLES = ["Voltage", "Current", "Command", "Position", "Custom"]
TERMINALS = ["Default", "RSE", "NRSE", "Differential", "PseudoDifferential"]
TRACE_COLORS = ["#2563A8", "#C2410C", "#2F855A", "#7C3AED", "#B7791F", "#0E7490", "#BE185D", "#4B5563"]

AXOPATCH_ALPHAS = [0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500]
AXOPATCH_BETAS = [1.0, 0.1]
AXOPATCH_FILTERS_KHZ = [1, 2, 5, 10, 100]


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _filter_kwargs(cls, d: dict) -> dict:
    names = {f.name for f in fields(cls)}
    return {k: v for k, v in d.items() if k in names}


@dataclass
class ChannelConfig:
    id: str
    name: str
    direction: str                 # "input" | "output"
    physical: str                  # device-relative, e.g. "ai0" / "ao0"
    role: str = "Custom"
    unit: str = "V"
    scale: float = 1.0             # physical units per DAQ volt
    offset: float = 0.0            # physical units
    hw_range: float = 10.0         # ±V DAQ range
    terminal: str = "Default"
    color: str = TRACE_COLORS[0]
    display: bool = True
    record: bool = True
    plot: int = 0                  # plot row; channels with the same row overlay
    out_min: float = -10.0         # output limits, physical units
    out_max: float = 10.0
    safe_value: float = 0.0        # physical units
    enabled: bool = True

    @property
    def is_input(self) -> bool:
        return self.direction == "input"

    def to_physical(self, raw):
        return raw * self.scale + self.offset

    def to_raw(self, physical):
        return (physical - self.offset) / self.scale

    @property
    def label(self) -> str:
        return f"{self.name} ({self.unit})" if self.unit else self.name

    @classmethod
    def from_dict(cls, d: dict) -> "ChannelConfig":
        return cls(**_filter_kwargs(cls, d))


@dataclass
class AmplifierProfile:
    """Amplifier settings used to derive channel scaling.

    Axopatch 200B conventions used here (verify against your own wiring):
      * Scaled output: alpha * beta mV/pA  ->  I[pA] = V_daq * 1000 / (alpha*beta)
      * 10 Vm output: V_daq = 10 * Vm      ->  Vm[mV] = V_daq * 1000 / 10
      * External command: command_mv_per_v mV of membrane potential per DAQ volt.
        The lab currently uses a 10:1 input, i.e. 100 mV/V. This MUST be confirmed
        on the actual amplifier input in use.
    """

    model: str = "Generic"                  # "Axopatch 200B" | "Generic"
    alpha: float = 1.0
    beta: float = 1.0
    filter_khz: float = 5.0
    command_mv_per_v: float = 100.0
    vmon_gain: float = 10.0
    polarity: int = 1
    output_type: str = "Scaled output"
    current_channel: str = ""               # channel ids
    vmon_channel: str = ""
    command_channel: str = ""
    auto_scale: bool = True

    @property
    def is_axopatch(self) -> bool:
        return self.model.lower().startswith("axopatch")

    def current_scale(self) -> float:
        return self.polarity * 1000.0 / (self.alpha * self.beta)

    def vmon_scale(self) -> float:
        return 1000.0 / self.vmon_gain

    def apply_to(self, channels: list[ChannelConfig]) -> list[str]:
        """Write derived scales into linked channels. Returns names of channels changed."""
        changed = []
        if not self.auto_scale:
            return changed
        by_id = {c.id: c for c in channels}
        if self.current_channel in by_id:
            c = by_id[self.current_channel]
            c.scale, c.unit = self.current_scale(), "pA"
            changed.append(c.name)
        if self.vmon_channel in by_id:
            c = by_id[self.vmon_channel]
            c.scale, c.unit = self.vmon_scale(), "mV"
            changed.append(c.name)
        if self.command_channel in by_id:
            c = by_id[self.command_channel]
            if c.scale != self.command_mv_per_v and self.command_mv_per_v:
                # Keep existing physical limits within the newly reachable voltage range.
                span = c.hw_range * abs(self.command_mv_per_v)
                c.out_min = max(c.out_min, c.offset - span)
                c.out_max = min(c.out_max, c.offset + span)
            c.scale, c.unit = self.command_mv_per_v, "mV"
            changed.append(c.name)
        return changed

    @classmethod
    def from_dict(cls, d: dict) -> "AmplifierProfile":
        return cls(**_filter_kwargs(cls, d))


@dataclass
class TelegraphLine:
    enabled: bool = False
    physical: str = ""
    terminal: str = "Differential"


@dataclass
class TelegraphConfig:
    gain: TelegraphLine = field(default_factory=TelegraphLine)
    frequency: TelegraphLine = field(default_factory=TelegraphLine)
    verified: Optional[dict] = None  # expanded loopback fingerprint, independent of sync_verified


@dataclass
class HardwareProfile:
    name: str = "Simulation"
    backend: str = "simulated"              # "simulated" | "nidaqmx"
    device: str = "SimDev1"
    sample_rate: float = 50_000.0
    ao_lead_ms: float = 250.0               # how far ahead of real time the AO stream is written
    ring_seconds: float = 30.0              # in-memory history for display / pre-record
    store_calibrated: bool = False          # additionally store scaled channels in TDMS
    sync_verified: bool = False             # set only after the loopback test has passed
    channels: list[ChannelConfig] = field(default_factory=list)
    amplifier: AmplifierProfile = field(default_factory=AmplifierProfile)
    telegraph: Optional[TelegraphConfig] = None

    def setting_inputs(self) -> list[ChannelConfig]:
        if self.telegraph is None:
            return []
        result = []
        for key in ("gain", "frequency"):
            line = getattr(self.telegraph, key)
            if line.enabled is True and (key != "gain" or self.amplifier.auto_scale is True):
                result.append(ChannelConfig("tg_" + key, "Telegraph " + key, "input", line.physical,
                                            terminal=line.terminal, display=False, record=False))
        return result

    def acquisition_profile(self) -> "HardwareProfile":
        extra = self.setting_inputs()
        if not extra:
            return self
        p = self.copy()
        p.channels.extend(extra)
        return p

    def wiring(self) -> dict:
        """Requested expanded wiring. Include the purpose of each physical channel."""
        channels = self.inputs() + self.setting_inputs() + self.outputs()
        a = self.amplifier
        return dict(device=self.device, backend=self.backend, rate=self.sample_rate,
                    links=[a.current_channel, a.vmon_channel, a.command_channel],
                    channels=[[c.id, c.direction, c.role, c.physical, c.hw_range, c.terminal]
                              for c in channels])

    # ---- access ---------------------------------------------------------
    def inputs(self) -> list[ChannelConfig]:
        return [c for c in self.channels if c.direction == "input" and c.enabled]

    def outputs(self) -> list[ChannelConfig]:
        return [c for c in self.channels if c.direction == "output" and c.enabled]

    def channel(self, cid: str) -> Optional[ChannelConfig]:
        for c in self.channels:
            if c.id == cid:
                return c
        return None

    def copy(self) -> "HardwareProfile":
        return copy.deepcopy(self)

    @property
    def simulated(self) -> bool:
        return self.backend == "simulated"

    # ---- persistence ----------------------------------------------------
    def to_dict(self) -> dict:
        d = asdict(self)
        if self.telegraph is None:
            del d["telegraph"]
        d["schema"] = "lda-hardware-profile/1"
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "HardwareProfile":
        d = dict(d)
        chans = [ChannelConfig.from_dict(c) for c in d.pop("channels", [])]
        amp = AmplifierProfile.from_dict(d.pop("amplifier", {}) or {})
        tg = d.pop("telegraph", None)
        p = cls(**_filter_kwargs(cls, d))
        if tg:
            p.telegraph = TelegraphConfig(
                **{key: TelegraphLine(**_filter_kwargs(TelegraphLine, tg.get(key) or {}))
                   for key in ("gain", "frequency")}, verified=tg.get("verified"))
        p.channels, p.amplifier = chans, amp
        return p

    def save(self, path: Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "HardwareProfile":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    # ---- validation -----------------------------------------------------
    def validate(self, device=None) -> list[str]:
        """Return a list of human-readable problems. Empty list means valid.

        `device` is an optional DeviceInfo; when given, channels, ranges and rates
        are checked against what the device reports.
        """
        errs: list[str] = []
        ins, outs = self.inputs(), self.outputs()
        if not ins:
            errs.append("At least one enabled input channel is required.")
        channels = self.channels
        extra = self.setting_inputs()
        if extra:
            channels = channels + extra
            ins.extend(extra)
            for c in extra:
                if not re.fullmatch(r"ai[0-9]+", c.physical, re.I):
                    errs.append(f"{c.name}: select an AI mapping (e.g. ai2).")
                if c.terminal not in TERMINALS:
                    errs.append(f"{c.name}: invalid terminal.")
        if not (self.sample_rate > 0 and math.isfinite(self.sample_rate)):
            errs.append("Sampling rate must be a positive number.")
        if not (10 <= self.ao_lead_ms <= 5000):
            errs.append("Output lead time must be between 10 and 5000 ms.")

        ids = [c.id for c in channels]
        if len(ids) != len(set(ids)):
            errs.append("Channel IDs are not unique.")
        names = [c.name.strip() for c in channels if c.enabled]
        if any(not n for n in names):
            errs.append("Every channel needs a name.")
        dup = {n for n in names if names.count(n) > 1}
        if dup:
            errs.append(f"Duplicate channel names: {', '.join(sorted(dup))}.")

        for group, kind in ((ins, "input"), (outs, "output")):
            phys = [c.physical.lower() for c in group]
            dupp = {p for p in phys if phys.count(p) > 1}
            if dupp:
                errs.append(f"Physical {kind} channel used more than once: {', '.join(sorted(dupp))}.")

        for c in channels:
            if not c.enabled:
                continue
            if not (isinstance(c.scale, (int, float)) and math.isfinite(c.scale) and c.scale != 0):
                errs.append(f"{c.name}: scale must be a finite, non-zero number.")
            if not math.isfinite(c.offset):
                errs.append(f"{c.name}: offset must be finite.")
            if not (c.hw_range > 0):
                errs.append(f"{c.name}: hardware range must be positive.")
            if c.direction == "output":
                if not c.out_min < c.out_max:
                    errs.append(f"{c.name}: output minimum must be below maximum.")
                elif not (c.out_min <= c.safe_value <= c.out_max):
                    errs.append(f"{c.name}: safe value must lie within the output limits.")
                elif c.scale and math.isfinite(c.scale):
                    lo, hi = sorted((c.to_raw(c.out_min), c.to_raw(c.out_max)))
                    if lo < -c.hw_range - 1e-9 or hi > c.hw_range + 1e-9:
                        errs.append(
                            f"{c.name}: output limits {c.out_min:g}..{c.out_max:g} {c.unit} need "
                            f"{lo:.3g}..{hi:.3g} V, beyond the ±{c.hw_range:g} V DAQ range.")

        errs.extend(self._diff_conflicts(ins))

        if device is not None:
            avail_ai = {p.lower() for p in device.ai_channels}
            avail_ao = {p.lower() for p in device.ao_channels}
            for c in ins:
                if c.physical.lower() not in avail_ai:
                    errs.append(f"{c.name}: {c.physical} does not exist on {device.name}.")
                if device.ai_ranges and not any(abs(c.hw_range - r) < 1e-9 for r in device.ai_ranges):
                    errs.append(f"{c.name}: ±{c.hw_range:g} V is not a supported input range "
                                f"({', '.join(f'±{r:g}' for r in device.ai_ranges)}).")
                if c.terminal != "Default" and device.terminals and c.terminal not in device.terminals:
                    errs.append(f"{c.name}: terminal mode {c.terminal} is not supported by {device.name}.")
            for c in outs:
                if c.physical.lower() not in avail_ao:
                    errs.append(f"{c.name}: {c.physical} does not exist on {device.name}.")
            if ins and device.max_multi_rate:
                agg = self.sample_rate * len(ins)
                limit = device.max_multi_rate if len(ins) > 1 else (device.max_single_rate or device.max_multi_rate)
                if agg > limit + 1e-6:
                    errs.append(f"{len(ins)} inputs × {self.sample_rate:,.0f} S/s = {agg:,.0f} S/s exceeds "
                                f"the device limit of {limit:,.0f} S/s.")
            if outs and device.max_ao_rate and self.sample_rate > device.max_ao_rate:
                errs.append(f"Output rate {self.sample_rate:,.0f} S/s exceeds {device.max_ao_rate:,.0f} S/s.")

        amp = self.amplifier
        if amp.alpha <= 0 or amp.beta <= 0 or amp.vmon_gain <= 0 or amp.command_mv_per_v == 0:
            errs.append("Amplifier gains must be positive (command scale non-zero).")
        for attr in ("current_channel", "vmon_channel", "command_channel"):
            cid = getattr(amp, attr)
            if cid and self.channel(cid) is None:
                errs.append(f"Amplifier link '{attr}' points to a channel that no longer exists.")
        return errs

    @staticmethod
    def _diff_conflicts(ins: list[ChannelConfig]) -> list[str]:
        """NI M-series pairing: differential aiN (N mod 16 < 8) also occupies ai(N+8)."""
        errs = []
        used = {c.physical.lower(): c for c in ins}
        for c in ins:
            if c.terminal != "Differential":
                continue
            m = re.fullmatch(r"ai(\d+)", c.physical.lower())
            if not m:
                continue
            n = int(m.group(1))
            if n % 16 >= 8:
                errs.append(f"{c.name}: ai{n} cannot be the positive input of a differential pair "
                            f"(M-series pairs ai0–7 with ai8–15).")
                continue
            partner = f"ai{n + 8}"
            if partner in used:
                errs.append(f"{c.name}: differential ai{n} uses {partner}, which is also assigned to "
                            f"'{used[partner].name}'.")
        return errs


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------
def default_profile(backend: str = "simulated", device: str = "SimDev1") -> HardwareProfile:
    vm = ChannelConfig(id="ai_vm", name="Voltage", direction="input", physical="ai0",
                       role="Voltage", unit="mV", scale=100.0, color="#1F5FC8", plot=0)
    im = ChannelConfig(id="ai_im", name="Current", direction="input", physical="ai1",
                       role="Current", unit="pA", scale=1000.0, color="#8E35CF", plot=1)
    cmd = ChannelConfig(id="ao_cmd", name="Voltage Command", direction="output", physical="ao0",
                        role="Command", unit="mV", scale=100.0, color="#8A94A0", plot=0,
                        display=False, record=True, out_min=-1000.0, out_max=1000.0, safe_value=0.0)
    amp = AmplifierProfile(model="Axopatch 200B", alpha=1.0, beta=1.0, filter_khz=5.0,
                           command_mv_per_v=100.0, vmon_gain=10.0,
                           current_channel="ai_im", vmon_channel="ai_vm", command_channel="ao_cmd")
    p = HardwareProfile(name="Simulation" if backend == "simulated" else "PCI-6281 + Axopatch 200B",
                        backend=backend, device=device, channels=[vm, im, cmd], amplifier=amp)
    amp.apply_to(p.channels)
    return p


def migrate_channel_names(profile: HardwareProfile) -> bool:
    """4.1.0-alpha.13 renamed the default inputs "Membrane Voltage" / "Membrane Current" to
    "Voltage" / "Current". Rename saved profiles that still use the old defaults; names the user
    chose are kept. Returns True if anything changed."""
    renamed = {"Membrane Voltage": "Voltage", "Membrane Current": "Current"}
    changed = False
    for c in profile.channels:
        if c.direction == "input" and renamed.get(c.name) == c.role:
            c.name, changed = c.role, True
    return changed
