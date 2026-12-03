"""Fixed-size circular buffer indexed by absolute sample number."""
from __future__ import annotations

import threading

import numpy as np


class RingBuffer:
    def __init__(self, rows: int, capacity: int):
        self.rows = rows
        self.capacity = int(capacity)
        self._buf = np.zeros((rows, self.capacity))
        self._continuous_start = 0
        self._end = 0          # absolute index one past the newest sample
        self._lock = threading.Lock()

    @property
    def end(self) -> int:
        return self._end

    @property
    def start(self) -> int:
        return max(self._continuous_start, self._end - self.capacity)

    def append(self, start: int, data: np.ndarray) -> None:
        n = data.shape[1]
        with self._lock:
            if start != self._end:
                # discontinuity: never splice silently; the caller reports the gap
                self._continuous_start = start
            if n >= self.capacity:
                data = data[:, -self.capacity:]
                start = start + n - self.capacity
                n = self.capacity
            i0 = start % self.capacity
            first = min(n, self.capacity - i0)
            self._buf[:, i0:i0 + first] = data[:, :first]
            if first < n:
                self._buf[:, :n - first] = data[:, first:]
            self._end = start + n

    def get(self, start: int, end: int) -> tuple[int, np.ndarray]:
        """Copy of samples [start, end) clipped to what is available. Returns (actual_start, data)."""
        with self._lock:
            s = max(start, self.start)
            e = min(end, self._end)
            if e <= s:
                return s, np.empty((self.rows, 0))
            i0, n = s % self.capacity, e - s
            if i0 + n <= self.capacity:
                return s, self._buf[:, i0:i0 + n].copy()
            first = self.capacity - i0
            return s, np.concatenate((self._buf[:, i0:], self._buf[:, :n - first]), axis=1)

    def last(self, n: int) -> tuple[int, np.ndarray]:
        e = self._end
        return self.get(e - n, e)
