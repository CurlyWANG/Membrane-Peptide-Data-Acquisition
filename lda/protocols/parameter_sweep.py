"""EP Step / parameter sweep state.

Selecting a trial (Next / Previous) never produces output by itself. Output happens
only through run_current() (or the automatic sequence started by the user).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .models import Protocol, Segment, step_trial, sweep_values


@dataclass
class SweepSettings:
    start: float = 50.0
    end: float = 1000.0
    increment: float = 50.0
    duration: float = 2.0
    return_value: float = 0.0
    shape: str = "pulse"          # pulse | ramp
    interval: float = 5.0         # s between trials in automatic mode (software-timed)
    trial_type: str = "EP"
    record: bool = True


@dataclass
class ParameterSweep:
    settings: SweepSettings = field(default_factory=SweepSettings)
    index: int = 0
    completed: set = field(default_factory=set)

    @property
    def values(self) -> list[float]:
        s = self.settings
        return sweep_values(s.start, s.end, s.increment)

    def reset(self) -> None:
        self.index = 0
        self.completed.clear()

    def clamp(self) -> None:
        n = len(self.values)
        self.index = max(0, min(self.index, n - 1))

    def next(self) -> bool:
        if self.index < len(self.values) - 1:
            self.index += 1
            return True
        return False

    def previous(self) -> bool:
        if self.index > 0:
            self.index -= 1
            return True
        return False

    @property
    def current_value(self) -> float:
        self.clamp()
        return self.values[self.index]

    def protocol(self, channel: str) -> Protocol:
        s = self.settings
        return step_trial(channel, self.current_value, s.duration, s.return_value, s.shape,
                          record=s.record, trial_type=s.trial_type, index=self.index + 1)

    @property
    def staircase_levels(self) -> list[float]:
        levels = self.values
        if abs(levels[-1] - self.settings.end) > 1e-9:
            levels.append(self.settings.end)
        return levels

    def staircase(self, channel: str) -> Protocol:
        s = self.settings
        levels = self.staircase_levels
        return Protocol(name=f"EP staircase {s.start:g} to {s.end:g}", kind="step", output_channel=channel,
                        segments=[Segment("hold", {"level": level, "duration": s.duration}) for level in levels],
                        record=s.record, trial_type=s.trial_type, end_behavior="defined", end_value=s.return_value)
