"""Shared core data types."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

import numpy as np


@dataclass
class DataBlock:
    """A contiguous run of samples from the acquisition stream.

    start: absolute sample index of the first column (0 = first sample since
           monitoring started). Time = index / rate.
    ai:    raw DAQ volts, shape (n_inputs, n)
    ao:    raw DAQ volts actually written for the same sample indices, (n_outputs, n)
    wall_time: time.time() when the block was read (end of block, approximate)
    """
    start: int
    ai: np.ndarray
    ao: np.ndarray
    rate: float
    wall_time: float
    command_missing_from: int | None = None  # absolute start of an unsubmitted AO suffix

    @property
    def n(self) -> int:
        return self.ai.shape[1]

    @property
    def end(self) -> int:
        return self.start + self.n


class ProtocolState(str, Enum):
    IDLE = "Idle"
    PREPARING = "Preparing"
    RUNNING = "Running"
    STOPPING = "Stopping"
    COMPLETED = "Completed"
    ABORTED = "Aborted"
    ERROR = "Error"

    @property
    def active(self) -> bool:
        return self in (ProtocolState.PREPARING, ProtocolState.RUNNING, ProtocolState.STOPPING)
