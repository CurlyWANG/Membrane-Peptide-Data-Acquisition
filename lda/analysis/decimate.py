"""Peak-preserving decimation for display (min/max per bin)."""
from __future__ import annotations

import numpy as np


def minmax(x: np.ndarray, y: np.ndarray, max_points: int) -> tuple[np.ndarray, np.ndarray]:
    n = y.size
    if n <= max_points:
        return x, y
    bins = max_points // 2
    per = int(np.ceil(n / bins))
    m = n // per
    body = y[:m * per].reshape(m, per)
    with np.errstate(invalid="ignore"):
        mn, mx = np.nanmin(body, axis=1), np.nanmax(body, axis=1)
    yy = np.empty(m * 2)
    yy[0::2], yy[1::2] = mn, mx
    xx = np.repeat(x[:m * per:per], 2)
    if n > m * per:
        tail = y[m * per:]
        xx = np.concatenate((xx, [x[m * per], x[-1]]))
        yy = np.concatenate((yy, [np.nanmin(tail), np.nanmax(tail)]))
    return xx, yy
