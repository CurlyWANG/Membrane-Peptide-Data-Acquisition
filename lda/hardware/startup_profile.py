"""Choose the hardware profile for this session without losing the saved one.

`current.json` holds the only copy of the lab's channel, range and amplifier setup. A
simulated profile that merely stands in for it (--simulation, first start, unreadable file)
is therefore never written back at startup.
"""
from __future__ import annotations

import logging
import shutil
import time
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from typing import Optional

from .config import HardwareProfile, default_profile, migrate_channel_names

log = logging.getLogger(__name__)

# alpha.3 colours: blue voltage, purple current (only if the user never changed them)
RENEWED_COLORS = {"#2563A8": "#1F5FC8", "#C2410C": "#8E35CF"}


@dataclass
class StartupProfile:
    profile: HardwareProfile
    persist: bool                   # may this session write its profile to current.json?
    problem: str = ""               # message for the user when a profile could not be read
    backup: Optional[Path] = None   # copy of the unreadable current.json
    save_problem: str = ""          # why the profile that was read could not be written back


def load_startup_profile(hardware_dir: Path, profile_arg: Optional[Path], simulation: bool) -> StartupProfile:
    """Read `profile_arg` or the saved profile; fall back to Simulation without writing it."""
    current = Path(hardware_dir) / "current.json"
    source = profile_arg or (current if current.exists() else None)
    if simulation or source is None:
        return StartupProfile(default_profile("simulated"), persist=False)
    try:
        profile = HardwareProfile.load(source)
    except Exception as exc:    # unreadable file, invalid JSON or an unexpected structure
        log.error("Could not load hardware profile %s: %s", source, exc)
        copied, backup = ("", None) if profile_arg else _back_up(current)
        return StartupProfile(default_profile("simulated"), persist=False, backup=backup, problem=(
            f"LDA could not read the saved hardware profile:\n{source}\n{exc}\n\n{copied}"
            "The saved profile was not changed. LDA is running in Simulation for this session.\n"
            "Set up the hardware again on the Devices page (Hardware profile and channels…), "
            "or close LDA, repair the file and start again."))
    _migrate(profile)
    try:
        profile.save(current)
    except OSError as exc:          # e.g. the file is open in another program; the profile itself is usable
        log.error("%s", exc, exc_info=True)
        return StartupProfile(profile, persist=True, save_problem=str(exc))
    return StartupProfile(profile, persist=True)


def _migrate(profile: HardwareProfile) -> None:
    migrate_channel_names(profile)
    for channel in profile.channels:
        if channel.role in ("Voltage", "Current"):
            channel.color = RENEWED_COLORS.get(channel.color.upper(), channel.color)


def _back_up(current: Path) -> tuple[str, Optional[Path]]:
    """Copy the unreadable file beside the original; return the paragraph to show and the copy."""
    stem = f"current.unreadable-{time.strftime('%Y%m%d-%H%M%S')}"
    names = (current.with_name(f"{stem}{'' if n == 1 else f'-{n}'}.json") for n in count(1))
    backup = next(path for path in names if not path.exists())
    try:
        shutil.copy2(current, backup)
        if backup.stat().st_size != current.stat().st_size:
            raise OSError("the copy is incomplete")
    except OSError as exc:
        log.error("Could not back up %s: %s", current, exc)
        try:
            backup.unlink(missing_ok=True)
        except OSError:
            log.warning("Could not remove the incomplete copy %s", backup)
        return f"A backup copy could not be made ({exc}). The file was left as it is.\n\n", None
    log.warning("Copied the unreadable hardware profile to %s", backup)
    return f"A copy was saved as:\n{backup}\n\n", backup
