"""Noise helpers."""
from __future__ import annotations

import numpy as np


def rms_noise(x: np.ndarray, detrend: bool = True) -> float:
    """RMS noise after removing the mean (and a linear trend if requested)."""
    x = x[np.isfinite(x)]
    if x.size < 3:
        return float("nan")
    if detrend:
        t = np.arange(x.size)
        x = x - np.polyval(np.polyfit(t, x, 1), t)
    else:
        x = x - x.mean()
    return float(np.sqrt(np.mean(x * x)))
