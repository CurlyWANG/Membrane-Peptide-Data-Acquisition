"""Worker-side report update, backup checks and serial Shell operations."""
from concurrent.futures import CancelledError
from dataclasses import dataclass, field, replace
import logging

from ..reports.experiment import generate_report
from . import windows_copy
from .export_sources import discover, inventory, is_link
from .export_targets import InvalidTarget
from .recording_paths import pipette_number

log = logging.getLogger(__name__)
ABORTED = "Copy cancelled or some items were skipped — see the Windows window."


class ReportError(RuntimeError):
    """The report must be ready before any backup is started."""


@dataclass
class Plan:
    experiments: list
    sources: list
    updated: set
    targets: list = field(default_factory=list)
    old_names: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    invalid: list = field(default_factory=list)


def _old_names(exp, data):
    for root in (exp.root, *exp.siblings):
        backup = data / root.relative_to(exp.layout.data)
        if not root.is_dir() or not backup.is_dir() or is_link(backup):
            continue
        numbers = {pipette_number(p) for p in root.iterdir() if p.is_dir()}
        numbers.discard(None)
        for p in backup.iterdir():
            if pipette_number(p) in numbers and not is_link(p) and p.is_dir() and not (root / p.name).exists():
                yield p


def _guard(path):
    if any(is_link(p) for p in (path, *path.parents)):
        raise ValueError(f"Linked path {path}. Select the original folder in Settings.")


def prepare(targets, experiments, progress, cancel=None):
    # The modeless dialog can outlive a recording or a folder rename.
    layout = experiments[0].layout
    current = {(e.root, e.name): e for e in discover(layout, cancel=cancel)}
    try:
        experiments = [current[e.root, e.name] for e in experiments]
    except KeyError:
        raise ValueError("Experiment folders changed. Refresh before exporting.") from None
    pending = [e for e in experiments if e.report in ("missing", "outdated")]
    for i, exp in enumerate(pending, 1):
        if cancel and cancel.is_set():
            raise CancelledError
        progress(f"Updating report {i} / {len(pending)} …")
        try:
            _guard(exp.root / "Reports")
            generate_report(exp.root, media_index=exp.media / "media_index.sqlite", experiment_name=exp.name)
        except Exception as exc:
            log.exception("Report generation failed for %s", exp.name)
            raise ReportError(f"Report generation failed for {exp.name}: {exc}") from exc
    plan = Plan([], [], {e.root for e in pending})
    for exp in experiments:
        if cancel and cancel.is_set():
            raise CancelledError
        notices = []
        plan.sources.append(inventory(exp, warnings=notices, cancel=cancel))
        plan.experiments.append(replace(exp, media_warnings=tuple(notices)))
    for target in targets:
        try:
            target = target.relocated()
        except InvalidTarget as exc:
            plan.invalid.append(f"Skipped {target.name}. {exc}")
            continue
        except (OSError, ValueError):
            plan.skipped.append(target.name)
            continue
        for dest in (target.data.path, target.photos.path):
            _guard(dest)
            for source in (layout.data.resolve(), layout.media.resolve()):
                if dest.resolve().is_relative_to(source) or source.is_relative_to(dest.resolve()):
                    raise ValueError(f"Backup and source overlap at {dest}. Check Settings.")
        for exp in experiments:
            plan.old_names.extend(_old_names(exp, target.data.path))
        plan.targets.append(target)
    return plan


def _items(group, dest):
    items = []
    for source, relative in group.items():
        _guard(source)
        folder = dest / relative
        _guard(folder / source.name)
        if source.is_dir():
            for entry in source.rglob("*"):
                if is_link(entry) or is_link(folder / source.name / entry.relative_to(source)):
                    raise ValueError(f"Linked path in {source} or its backup.")
        folder.mkdir(parents=True, exist_ok=True)
        items.append((source, folder))
    return items


def _batches(target, plan):
    for exp, (data, photos) in zip(plan.experiments, plan.sources):
        if data:
            yield f"{target.name} / {exp.name} / data", data, target.data
        if photos:
            yield f"{target.name} / {exp.name} / photos", photos, target.photos


def execute(plan, cancel=None):
    copied, partial, skipped = [], [], list(plan.skipped)

    def summary(message=""):
        lines = [message]
        if copied:
            lines.append(f"Copied to {', '.join(copied)}.")
        if partial:
            lines.append(f"Completed batches: {', '.join(partial)}.")
        if skipped:
            lines.append(f"Skipped unavailable locations: {', '.join(skipped)}.")
        return " ".join(filter(None, [*lines, *plan.invalid]))

    for target in plan.targets:
        start = len(partial)
        for label, group, location in _batches(target, plan):
            if cancel and cancel.is_set():
                return summary("Export stopped.")
            try:
                dest = location.relocated().path
            except (OSError, ValueError):
                skipped.append(target.name)
                break
            try:
                if dest != location.path:
                    raise ValueError("Backup location moved during export. Refresh before retrying.")
                items = _items(group, dest)
                if cancel and cancel.is_set():
                    return summary("Export stopped.")
                if not windows_copy.copy_items(items):
                    return summary(ABORTED)
            except Exception as exc:
                log.exception("Copy failed for %s", label)
                return summary(f"Copy failed for {label}: {type(exc).__name__}: {exc}")
            partial.append(label)
        else:
            # A complete target replaces its individual batches in the summary.
            del partial[start:]
            copied.append(target.name)
    return summary()
