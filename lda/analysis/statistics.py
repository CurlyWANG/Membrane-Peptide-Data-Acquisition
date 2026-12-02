"""Basic real-time statistics on a window of samples (physical units)."""
from __future__ import annotations

import numpy as np


def window_stats(x: np.ndarray) -> dict:
    x = x[np.isfinite(x)] if x.size else x
    if x.size == 0:
        return {k: float("nan") for k in ("latest", "mean", "std", "rms_noise", "p2p", "min", "max")}
    mn, mx = float(x.min()), float(x.max())
    return {
        "latest": float(x[-1]),
        "mean": float(x.mean()),
        "std": float(x.std()),
        "rms_noise": float(x.std()),        # RMS about the mean (AC noise)
        "p2p": mx - mn,
        "min": mn,
        "max": mx,
    }
