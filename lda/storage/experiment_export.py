"""Worker-side report update, backup checks and serial Shell operations."""
from dataclasses import dataclass

from ..reports.experiment import generate_report
from . import windows_copy
from .export_sources import discover, inventory, is_link
from .recording_paths import pipette_number

FAILED = "Copy cancelled or failed — see the Windows window."


@dataclass
class Plan:
    targets: list
    sources: list
    old_names: list
    skipped: list
    updated: set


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


def prepare(targets, experiments, progress):
    # The modeless dialog can outlive a recording or a folder rename.
    layout = experiments[0].layout
    current = {(e.root, e.name): e for e in discover(layout)}
    try:
        experiments = [current[e.root, e.name] for e in experiments]
    except KeyError:
        raise ValueError("Experiment folders changed. Refresh before exporting.") from None
    pending = [e for e in experiments if e.report in ("missing", "outdated")]
    for i, exp in enumerate(pending, 1):
        progress(f"Updating report {i} / {len(pending)} …")
        _guard(exp.root / "Reports")
        generate_report(exp.root, media_index=exp.media / "media_index.sqlite", experiment_name=exp.name)
    plan = Plan([], [inventory(e) for e in experiments], [], [], {e.root for e in pending})
    for target in targets:
        try:
            target = target.relocated()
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


def _batches(target, sources):
    for data, photos in sources:
        if data:
            yield data, target.data
        if photos:
            yield photos, target.photos


def execute(plan):
    copied = []
    for target in plan.targets:
        for group, location in _batches(target, plan.sources):
            try:
                dest = location.relocated().path
            except (OSError, ValueError):
                plan.skipped.append(target.name)
                break
            if dest != location.path:
                raise ValueError("Backup location moved during export. Refresh before retrying.")
            items = _items(group, dest)
            try:
                if not windows_copy.copy_items(items):
                    return FAILED
            except Exception:
                return FAILED
        else:
            copied.append(target.name)
    status = f"Copied to {', '.join(copied)}." if copied else ""
    if plan.skipped:
        status += f" Skipped unavailable locations: {', '.join(plan.skipped)}."
    return status.strip()
