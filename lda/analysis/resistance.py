"""Resistance and conductance from a command step.

R is computed from a KNOWN command change and the STEADY-STATE current response:
    R = ΔV / ΔI,  ΔV = V_after - V_before (command), ΔI = I_after - I_before
The capacitive transient is excluded by ignoring `settle_s` after the step. Results
are flagged invalid when the current is saturated or the change is too small.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class StepResult:
    valid: bool
    reason: str = ""
    delta_v: float = float("nan")      # command units (mV)
    delta_i: float = float("nan")      # current units (pA)
    resistance_gohm: float = float("nan")
    step_sample: int = -1


def find_last_step(cmd: np.ndarray, min_delta: float) -> int:
    """Index of the last sample where the command jumps by ≥ min_delta (or -1)."""
    if cmd.size < 2:
        return -1
    d = np.abs(np.diff(cmd))
    idx = np.flatnonzero(d >= min_delta)
    return int(idx[-1] + 1) if idx.size else -1


def step_resistance(cmd_mv: np.ndarray, i_pa: np.ndarray, rate: float, settle_s: float = 0.005,
                    window_s: float = 0.02, min_delta_mv: float = 1.0, saturated: bool = False) -> StepResult:
    k = find_last_step(cmd_mv, min_delta_mv)
    if k < 0:
        return StepResult(False, "no command step in view")
    w = max(1, int(window_s * rate))
    settle = int(settle_s * rate)
    before = slice(max(0, k - w), k)
    if k - before.start < max(3, w // 4):
        return StepResult(False, "not enough baseline before the step", step_sample=k)
    after_start = k + settle
    if i_pa.size - after_start < max(3, w // 4):
        return StepResult(False, "waiting for steady state", step_sample=k)
    after = slice(max(after_start, i_pa.size - w), i_pa.size)
    if np.ptp(cmd_mv[after]) > min_delta_mv:
        return StepResult(False, "command not constant after the step", step_sample=k)
    if saturated:
        return StepResult(False, "current saturated", step_sample=k)
    dv = float(np.mean(cmd_mv[after]) - np.mean(cmd_mv[before]))
    di = float(np.mean(i_pa[after]) - np.mean(i_pa[before]))
    if abs(di) < 1e-6:
        return StepResult(False, "no current change", dv, di, step_sample=k)
    return StepResult(True, "", dv, di, dv / di, k)    # mV / pA = GΩ


def apparent_conductance_ns(v_mv: float, i_pa: float, min_v: float = 1.0) -> float:
    """G = I / V in nS (pA / mV). NaN near 0 mV."""
    if not np.isfinite(v_mv) or abs(v_mv) < min_v:
        return float("nan")
    return i_pa / v_mv
