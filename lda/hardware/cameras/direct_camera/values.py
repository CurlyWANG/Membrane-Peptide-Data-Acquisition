"""Detach SDK values from their owning COM apartment before IPC."""

import logging

import numpy as np


def plain(value, path):
    if type(value) in (type(None), bool, int, float, str, bytes):
        return value
    if isinstance(value, dict):
        return {plain(k, f"{path}.key[{i}]"): plain(v, f"{path}.{k}")
                for i, (k, v) in enumerate(value.items())}
    if isinstance(value, (list, tuple)):
        build = tuple if isinstance(value, tuple) else list
        return build(plain(item, f"{path}[{i}]") for i, item in enumerate(value))
    if isinstance(value, np.ndarray):
        if value.dtype.hasobject:
            return plain(value.tolist(), path)
        return np.asarray(value)
    try:
        inner = getattr(value, "value", value)
        if inner is value:
            for scalar in (int, float, str, bytes):
                if isinstance(value, scalar):
                    return scalar(value)
            if isinstance(value, np.integer):
                return int(value)
            logging.getLogger(__name__).warning("%s (%s) converted to str", path,
                                                type(value).__name__)
            return str(value)
    except Exception as exc:
        raise ValueError(f"cannot convert {path} ({type(value).__name__})") from exc
    return plain(inner, path)
