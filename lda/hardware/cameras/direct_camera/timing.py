"""Sequential worker phases, including the active phase on failure."""
import time


class Phases:
    def __init__(self):
        self.steps = {}
        self.phase = None

    def begin(self, phase, *, at=None):
        # A synchronous callback can arrive inside Start, leaving zero extra wait.
        now = time.monotonic_ns() if at is None else max(at, self.since)
        if self.phase:
            self.steps[self.phase] = (now - self.since) / 1e6
        self.phase = phase
        self.since = now
