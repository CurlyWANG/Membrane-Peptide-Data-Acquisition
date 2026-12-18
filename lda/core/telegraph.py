"""Display-only Axopatch 200B settings, indexed by the AI sample clock."""
from collections import deque
from dataclasses import dataclass
from math import ceil

import numpy as np

# Voltage = (index + 1) * step. Gain is total G in mV/pA, Frequency in kHz.
TABLES = {
    "tg_gain": (0.5, (.05, .1, .2, .5, 1, 2, 5, 10, 20, 50, 100, 200, 500)),
    "tg_frequency": (2., (1, 2, 5, 10, 100)),
}


@dataclass(frozen=True)
class Reading:
    status: str = "waiting"
    value: float | None = None
    reason: str = ""


class Decoder:
    def __init__(self, channel, rate):
        self.step, self.values = TABLES[channel.id]
        self.limit = channel.hw_range * .999
        self.frequency = channel.id == "tg_frequency"
        self.confirm, self.timeout, self.window = (ceil(rate * t) for t in (.02, .1, 1))
        self.changes = deque()
        self.reading = Reading()
        self.last_alarm = None
        self.previous = self.candidate = None
        self.cursor = self.since = self.unstable = 0

    def feed(self, volts):
        """Process constant candidate runs so ordinary blocks cost one state update."""
        if not len(volts):
            return
        with np.errstate(invalid="ignore", over="ignore"):
            codes = np.rint(volts / self.step)
            valid = (codes >= 1) & (codes <= len(self.values)) & np.isfinite(volts)
            valid &= np.abs(volts - codes * self.step) <= .10 + 1e-12
        valid &= (np.abs(volts) < self.limit) | (self.frequency & (codes == 5))
        codes[~valid] = 0
        start = self.cursor
        for end in [*np.flatnonzero(np.diff(codes)), len(codes) - 1]:
            code = int(codes[end])
            self._run(self.values[code - 1] if code else None, start + int(end))

    def _run(self, value, end):
        if value != self.candidate:
            self.candidate = value
            self.since = self.cursor
            if self.reading.status == "stable":
                self.unstable = self.since
                self.reading = Reading("transition", self.previous)
        confirm = self.since + self.confirm - 1
        deadline = self.unstable + self.timeout - 1
        if (self.reading.status in ("waiting", "transition") and end >= deadline
                and (value is None or confirm > deadline)):
            self.last_alarm = (deadline, "timeout")
            self.reading = Reading("fallback", reason="timeout")
        if value is not None and end >= confirm:
            # While rate-limited, returning to the same confirmed level
            # must not postpone recovery. A timeout recovery still counts.
            same_chatter = self.reading.reason == "chatter" and value == self.previous
            if self.cursor <= confirm and not same_chatter:
                self._expire(confirm)
                if self.previous is not None and (value != self.previous or self.reading.reason == "timeout"):
                    self.changes.append(confirm)
                self.previous = value
                if len(self.changes) > 5:
                    if self.reading.status != "fallback":
                        self.last_alarm = (confirm, "chatter")
                    self.reading = Reading("fallback", reason="chatter")
                else:
                    self.reading = Reading("stable", value)
            if self.reading.reason == "chatter":
                # Recover at the first free slot, even inside a long constant run.
                free = max(confirm, self.changes[-5] + self.window)
                if free <= end:
                    self._expire(free)
                    self.changes.append(free)
                    self.reading = Reading("stable", value)
        self.cursor = end + 1

    def _expire(self, sample):
        while self.changes and self.changes[0] <= sample - self.window:
            self.changes.popleft()


class SettingsMonitor:
    """One instance per acquisition. Only immutable snapshots cross to the UI."""
    def __init__(self, profile, expanded):
        rows = {c.id: i for i, c in enumerate(expanded.inputs())}
        self.signals = [rows[c.id] for c in profile.inputs()]
        self.lines = {c.id: (rows[c.id], Decoder(c, profile.sample_rate)) for c in profile.setting_inputs()}
        self.snapshot = {key: Reading() for key in self.lines}
        self.alarms = {}

    def split(self, ai):
        for row, decoder in self.lines.values():
            decoder.feed(ai[row])
        self.snapshot = {key: decoder.reading for key, (_, decoder) in self.lines.items()}
        self.alarms = {key: d.last_alarm for key, (_, d) in self.lines.items() if d.last_alarm}
        return ai[self.signals]
