"""Detach SDK values from their owning COM apartment before IPC."""

import logging

import numpy as np


_MISSING = object()
_MAX_DEPTH = 8


def plain(value, path, *, numeric=False):
    """Only display values may fall back to text."""
    return _convert(value, path, numeric, ())


def _convert(value, path, numeric, ancestors):
    if isinstance(value, np.generic):
        value = value.item()
        # Extended precision scalars can remain NumPy scalars after item().
        if isinstance(value, np.floating):
            value = float(value)
    for scalar in (bool, int, float):
        if isinstance(value, scalar):
            return scalar(value)
    if not numeric:
        if value is None:
            return None
        if isinstance(value, (str, bytes)):
            return str(value) if isinstance(value, str) else bytes(value)

    if id(value) in ancestors:
        raise ValueError(f"cycle converting {path} ({type(value).__name__})")
    if len(ancestors) >= _MAX_DEPTH:
        raise ValueError(f"depth limit converting {path} ({type(value).__name__})")
    # Track only active ancestors so siblings may share the same SDK object.
    ancestors = ancestors + (id(value),)
    if not numeric:
        if isinstance(value, dict):
            return {_convert(k, f"{path}.key[{i}]", False, ancestors):
                    _convert(v, f"{path}.{k}", False, ancestors)
                    for i, (k, v) in enumerate(value.items())}
        if isinstance(value, (list, tuple)):
            build = tuple if isinstance(value, tuple) else list
            return build(_convert(item, f"{path}[{i}]", False, ancestors)
                         for i, item in enumerate(value))
        if isinstance(value, np.ndarray):
            if value.dtype.hasobject:
                return _convert(value.tolist(), path, False, ancestors)
            return np.asarray(value)
    try:
        inner = getattr(value, "value", _MISSING)
        if inner is _MISSING and not numeric:
            logging.getLogger(__name__).warning("%s (%s) converted to str", path,
                                                type(value).__name__)
            return str(value)
    except Exception as exc:
        raise ValueError(f"cannot convert {path} ({type(value).__name__})") from exc
    if inner is _MISSING:
        raise ValueError(f"expected numeric {path} ({type(value).__name__})")
    return _convert(inner, path, numeric, ancestors)


# 2026-12-14 实验电脑 NIS 界面显示，待 --gain-table 核实。仅供界面提示与诊断比较。
NIS_GAIN_TABLE = (1.00, 1.20, 1.40, 1.70, 2.00, 2.40, 2.80, 3.40, 4.00, 4.80,
                  5.60, 6.80, 8.00, 9.60, 11.30, 13.60, 16.00, 19.20, 22.50,
                  27.00, 32.00, 38.40, 46.00)


def nis_gain_candidate(info):
    step = info.get("gain")
    if info.get("gain_range") == [0, 22] and type(step) is int and 0 <= step < len(NIS_GAIN_TABLE):
        return NIS_GAIN_TABLE[step]
    return None
