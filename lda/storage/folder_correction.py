"""Move the data directory and its journal together, without overwriting siblings."""
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path

from .report_files import journal_dir, journal_lock

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Correction:
    base: Path
    old: Path
    new: Path
    root: Path
    experiment: str
    pipette: int
    index: Path

    def move(self) -> tuple[Path, str]:
        """Return actual data location and operator-facing error. Caller holds journal_lock."""
        old_log = journal_dir(self.old, self.root)
        new_log = journal_dir(self.new, self.root)
        source = self.old
        try:
            for current, target in ((self.old, self.new), (old_log, new_log)):
                if os.path.lexists(target) and not (current.name.casefold() == target.name.casefold()
                                                   and current.samefile(target)):
                    return self.old, (f"{target} already exists. Kept {self.old.name}. "
                                      "Check the folders and save metadata again.")
            source.rename(self.new)
            source = old_log
            if old_log.exists():
                old_log.rename(new_log)
        except OSError as exc:
            if source == old_log:
                try:
                    self.new.rename(self.old)
                except OSError:
                    log.exception("Rollback failed. Data: %s, logs: %s. Original error: %s", self.new, old_log, exc)
                    return self.new, (f"Data moved to {self.new}, but logs are still in {old_log}. "
                                      "Close programs using these folders and restart LDA.")
            log.warning("Could not rename %s: %s", source, exc)
            return self.old, (f"Could not rename {exc.filename or source}. It may be open in another program. "
                              f"Kept the original name {self.old.name}. Close the program and save metadata again.")
        return self.new, ""


def retry_requested(directory: Path, desired_name: str) -> bool:
    """Only the most recent rename in this journal can authorize an unchanged save."""
    latest = {}
    try:
        with journal_lock, (directory / "events.jsonl").open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if "Folder renamed" not in line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict) and event.get("type") == "Folder renamed":
                    latest = event
    except FileNotFoundError:
        return False
    except OSError as exc:
        log.warning("Could not check folder rename history in %s: %s", directory, exc)
        return False
    return bool(latest.get("error")) and latest.get("requested_name") == desired_name


def recover_logs(base, folder, root):
    """Rejoin a split pair only with evidence from the failed rollback event."""
    target = journal_dir(folder, root)
    if target.exists() or not target.parent.is_dir():
        return target
    for source in target.parent.iterdir():
        if source.name != base.name and not source.name.startswith(base.name + "__"):
            continue
        if (folder.parent / source.name).exists() or not (source / "events.jsonl").is_file():
            continue
        with (source / "events.jsonl").open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if "Folder renamed" not in line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if (isinstance(event, dict) and event.get("split_logs") and event.get("old_name") == source.name
                        and event.get("new_name") == folder.name):
                    break
            else:
                continue
        try:
            source.rename(target)
        except OSError:
            log.exception("Data: %s, logs still at %s", folder, source)
            return source
        break
    return target
