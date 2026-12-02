"""Hardware backend interface.

A backend runs ONE synchronized streaming session:

* Analog input is acquired continuously with a hardware sample clock.
* Analog output (if any channel is configured) is a continuous, non-regenerating
  stream clocked by the SAME sample clock. The software keeps the output buffer
  filled a fixed lead time ahead of real time.

Because both streams share one clock and start together, AO sample k is generated
on the same clock edge as AI sample k. This is what lets the Protocol Engine report
exact protocol start/end sample indices. On real hardware the relationship must be
verified with a loopback test before it is trusted (see docs/HARDWARE_VALIDATION.md).

All data crossing this interface is raw DAQ volts, shape (n_channels, n_samples),
float64, in the channel order of profile.inputs() / profile.outputs().
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import numpy as np


class HardwareError(RuntimeError):
    """Raised by a backend when acquisition or generation can no longer be trusted."""


@dataclass
class DeviceInfo:
    name: str
    product: str
    serial: str = ""
    ai_channels: list[str] = field(default_factory=list)
    ao_channels: list[str] = field(default_factory=list)
    ai_ranges: list[float] = field(default_factory=list)     # symmetric ±V
    ao_ranges: list[float] = field(default_factory=list)
    terminals: list[str] = field(default_factory=list)
    max_single_rate: float = 0.0                              # S/s, single AI channel
    max_multi_rate: float = 0.0                               # S/s, aggregate multi-channel AI
    max_ao_rate: float = 0.0
    simultaneous_sampling: bool = False
    simulated: bool = False
    notes: str = ""

    def summary(self) -> str:
        parts = [self.product]
        if self.serial:
            parts.append(f"S/N {self.serial}")
        parts.append(f"{len(self.ai_channels)} AI, {len(self.ao_channels)} AO")
        if self.max_multi_rate:
            parts.append(f"{self.max_multi_rate / 1000:g} kS/s aggregate AI")
        return ", ".join(parts)


class DAQBackend(ABC):
    is_simulated: bool = False
    sync_method: str = ""

    def __init__(self, profile):
        self.profile = profile

    @staticmethod
    @abstractmethod
    def discover() -> list[DeviceInfo]:
        """List available devices. Must not raise if the driver is missing."""

    @abstractmethod
    def start(self, initial_ao: np.ndarray) -> None:
        """Start AO (pre-filled with `initial_ao`) and AI on a shared sample clock."""

    @abstractmethod
    def read(self, timeout: float) -> np.ndarray:
        """Return all newly acquired AI samples (n_ai, n). May return n == 0 on timeout."""

    @abstractmethod
    def write_ao(self, data: np.ndarray) -> None:
        """Append samples to the AO stream."""

    @abstractmethod
    def ao_backlog(self) -> int:
        """Samples written to AO but not yet generated."""

    def input_backlog(self) -> int:
        """Samples acquired but not yet read (buffer fill). Optional."""
        return 0

    def input_buffer_size(self) -> int:
        return 0

    @abstractmethod
    def stop(self) -> None:
        """Stop and release all tasks. Must be safe to call repeatedly."""

    def emergency_safe(self, values: dict[str, float]) -> bool:
        """Best-effort static write of safe raw voltages after a stop. Returns success."""
        return False
