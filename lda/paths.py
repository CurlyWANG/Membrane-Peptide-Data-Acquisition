"""Platform-specific locations for configuration, logs, protocols and data."""
from __future__ import annotations

import datetime as _dt
import logging
import os
import sys
from pathlib import Path

APP_DIR_NAME = "LDA Studio"


def config_dir() -> Path:
    override = os.environ.get("LDA_STUDIO_HOME")
    if override:
        base = Path(override)
    elif sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP_DIR_NAME
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "lda-studio"
    base.mkdir(parents=True, exist_ok=True)
    return base


def sub_dir(name: str) -> Path:
    p = config_dir() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def protocols_dir() -> Path:
    return sub_dir("protocols")


def hardware_dir() -> Path:
    return sub_dir("hardware")


def logs_dir() -> Path:
    return sub_dir("logs")


def default_data_root(simulated: bool) -> Path:
    root = Path.home() / "LDA-Data"
    return root / "Simulated" if simulated else root


def setup_logging(level: int = logging.INFO) -> Path:
    log_path = logs_dir() / f"lda-{_dt.date.today():%Y%m%d}.log"
    fmt = "%(asctime)s %(levelname)-7s %(threadName)-12s %(name)s: %(message)s"
    root = logging.getLogger()
    if not any(isinstance(h, logging.FileHandler) for h in root.handlers):
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setFormatter(logging.Formatter(fmt))
        root.addHandler(fh)
        sh = logging.StreamHandler()
        sh.setFormatter(logging.Formatter(fmt))
        root.addHandler(sh)
    root.setLevel(level)
    return log_path
