"""Plan without writes, then copy each target serially. No Qt or acquisition state."""
from collections import Counter
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from datetime import datetime
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
from uuid import uuid4

from .. import __version__
from .export_sources import Experiment, inventory, is_link, unsafe_relative
from .export_targets import Target, marker

BLOCK = 4 * 1024**2
RESERVE = 1_000_000_000


class SourceError(OSError):
    """Only this file is affected. Destination failures stop the drive."""


def _source_call(fn, *args):
    try:
        return fn(*args)
    except OSError as exc:
        raise SourceError(str(exc)) from exc


def _stamp(path):
    s = path.stat()
    return s.st_size, s.st_mtime_ns


def _check(cancel):
    if cancel.is_set():
        raise CancelledError


def _stream(src, cancel, out=None, cached=None, progress=None):
    digest = None if cached else hashlib.sha256()
    size = 0
    # With an output stream only the input open/read operations are
    # recoverable. Failure reading back a destination must stop the drive.
    with (_source_call(src.open, "rb") if out else src.open("rb")) as f:
        while True:
            _check(cancel)
            block = _source_call(f.read, BLOCK) if out else f.read(BLOCK)
            if not block:
                break
            if digest:
                digest.update(block)
            if out:
                out.write(block)
            size += len(block)
            if progress:
                progress(size)
    return size, cached or digest.hexdigest()


class TargetReadError(OSError):
    """A target failed during preflight. Do not start writes on that drive."""


class DestinationPathError(OSError):
    """A single file cannot be placed at the requested path."""


def _path_problem(exc, rel):
    if isinstance(exc, DestinationPathError):
        return str(exc)
    if getattr(exc, "winerror", None) == 206 or getattr(exc, "errno", None) == errno.ENAMETOOLONG:
        return f"Destination path too long for {rel}. Select a shorter target path in Settings."
    return ""


def _destination(base, rel, create=False):
    # Never mkdir the selected directory or follow a redirect on the drive.
    if unsafe_relative(rel):
        raise ValueError(f"Unsafe export path {rel}. Check folder names in Settings.")
    if is_link(base):
        raise ValueError(f"Linked target {base}. Choose another target in Settings.")
    path = base
    for part in rel.parts:
        path /= part
        if is_link(path):
            raise ValueError(f"Linked path {path}. Choose another target in Settings.")
        if path != base / rel:
            if create:
                try:
                    path.mkdir(exist_ok=True)
                except (FileExistsError, NotADirectoryError) as exc:
                    raise DestinationPathError(f"Path conflict at {path}. Move the blocking file.") from exc
            elif path.exists() and not path.is_dir():
                raise DestinationPathError(f"Path conflict at {path}. Move the blocking file.")
    return path


@dataclass
class Entry:
    src: Path
    rel: Path
    stamp: tuple
    before: tuple | None
    action: str
    sha: str = ""
    error: str = ""


@dataclass
class Plan:
    target: Target
    exp: Experiment
    base: Path | None = None
    latest: Path | None = None
    entries: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    error: str = ""
    verified: dict = field(default_factory=dict)
    pending: set = field(default_factory=set)

    @property
    def label(self):
        return f"{self.target.name} / {self.exp.name}"

    @property
    def required(self):
        return sum(e.stamp[0] for e in self.entries if e.action == "copy")

    def guard(self):
        if marker(self.base)["id"] != self.target.id:
            raise ValueError("Target marker changed. Reselect the folder in Settings.")


def _prepare(plan, files, hashes, cancel):
    exp, base = plan.exp, plan.base
    dest, photos = exp.layout.preview(base, exp.root, exp.name)
    for source in (exp.layout.data, exp.layout.media):
        for path in (base, dest, photos):
            if path.resolve().is_relative_to(source.resolve()):
                raise ValueError("Source and destination overlap. Choose a separate target in Settings.")
    plan.latest = (dest / ".lda-export/latest.json").relative_to(base)
    latest = _destination(base, plan.latest)
    if latest.exists():
        prior = json.loads(latest.read_text(encoding="utf-8"))
        if prior.get("contract_version") != "lda-export/1" or prior.get("experiment_id") != exp.name:
            raise ValueError("Manifest conflict. Choose a different target in Settings.")
        plan.verified = prior["verified"]
    pending = _destination(base, plan.latest.with_name("pending.json"))
    if pending.exists():
        plan.pending = set(json.loads(pending.read_text(encoding="utf-8")))
    for rel, src in files.items():
        _check(cancel)
        entry = Entry(src, rel, (None, None), None, "copy")
        plan.entries.append(entry)
        try:
            _prepare_entry(plan, entry, hashes, cancel)
        except SourceError as exc:
            entry.action, entry.error = "failed", str(exc)
        except OSError as exc:
            problem = _path_problem(exc, rel)
            if not problem:
                raise TargetReadError(f"Cannot inspect {rel}. Check the target drive and refresh ({exc}).") from exc
            entry.action, entry.error = "path-error", problem
            plan.warnings.append(problem)
    unavailable = [e.rel for e in plan.entries if e.action == "failed"]
    if unavailable:
        plan.warnings.append(f"Cannot read {unavailable[0]}. Check source access or continue without unreadable files.")
    conflicts = [e.rel for e in plan.entries if e.action == "conflict"]
    if conflicts:
        plan.warnings.append(f"{len(conflicts)} path conflict(s), including {conflicts[0]}. Move changed files aside or continue without overwriting them.")


def _prepare_entry(plan, entry, hashes, cancel):
    src, rel = entry.src, entry.rel
    entry.stamp = stamp = _source_call(_stamp, src)
    path = _destination(plan.base, rel)
    entry.before = before = _stamp(path) if path.exists() else None
    part = path.with_name(path.name + ".lda-part")
    if is_link(part) or (part.exists() and (not part.is_file() or rel.as_posix() not in plan.pending)):
        entry.action = "conflict"
        return
    key = (src, stamp)
    if before is None:
        entry.sha = hashes.get(key, "")
        return
    previous = plan.verified.get(rel.as_posix())
    if not path.is_file() or (not previous and before[0] != stamp[0]):
        entry.action = "conflict"
        return
    if key not in hashes:
        hashes[key] = _source_call(_stream, src, cancel)[1]
    entry.sha = hashes[key]
    if previous and list(before) == previous[:2]:
        if previous[2] == entry.sha:
            entry.action = "unchanged"
        return

    # A shifted clock invalidates the stat shortcut, but the last verified
    # digest can still identify our old copy even if the source has grown.
    actual = _stream(path, cancel)
    if actual == (stamp[0], entry.sha):
        entry.action = "unchanged"
    elif not previous or actual != (previous[0], previous[2]):
        entry.action = "conflict"


def prepare(targets, experiments, cancel, progress=lambda *args: None):
    plans, hashes, sources, space = [], {}, {}, {}
    for target in targets:
        try:
            base = target.locate()
            device = base.stat().st_dev
            if device not in space:
                space[device] = shutil.disk_usage(base).free - RESERVE
        except (ValueError, OSError) as exc:
            plans.extend(Plan(target, exp, error=str(exc)) for exp in experiments)
            continue
        group = []
        drive_error = ""
        for exp in experiments:
            plan = Plan(target, exp, base)
            plans.append(plan)
            if drive_error:
                plan.error = drive_error
                continue
            progress(0, plan.label)
            try:
                _check(cancel)
                plan.guard()
                if exp not in sources:
                    sources[exp] = inventory(exp, cancel)
                files, warnings = sources[exp]
                plan.warnings = warnings.copy()
                _prepare(plan, files, hashes, cancel)
                group.append(plan)
            except TargetReadError as exc:
                drive_error = plan.error = str(exc)
                for previous in group:
                    previous.error = drive_error
                group.clear()
            except json.JSONDecodeError:
                plan.error = "Unreadable export manifest. Check the target folder in Settings."
            except ValueError as exc:
                plan.error = str(exc)
            except (OSError, KeyError, TypeError, AttributeError) as exc:
                plan.error = f"{exc} Check folder access and refresh."
        needed = sum(p.required for p in group)
        if needed > space[device]:
            for plan in group:
                plan.error = f"Insufficient space. Free {needed - space[device]:,} bytes or choose another drive in Settings."
        else:
            space[device] -= needed
    return plans


def _transfer(plan, entry, hashes, cancel, progress, row):
    src, rel, stamp = entry.src, entry.rel, entry.stamp
    if entry.action == "failed":
        raise SourceError(entry.error)
    if entry.action == "path-error":
        raise DestinationPathError(entry.error)
    plan.guard()
    dst = _destination(plan.base, rel, create=True)
    if entry.action == "conflict" or (_stamp(dst) if dst.exists() else None) != entry.before:
        return "conflict"
    if _source_call(_stamp, src) != stamp:
        return "changed-during-copy"
    part = dst.with_name(dst.name + ".lda-part")
    if entry.action == "unchanged" and rel.as_posix() in plan.pending and not is_link(part):
        part.unlink(missing_ok=True)
    if entry.action == "copy":
        key = (src, stamp)
        if is_link(part) or (part.exists() and rel.as_posix() not in plan.pending):
            return "conflict"
        part.unlink(missing_ok=True)
        with part.open("xb") as out:
            size, digest = _stream(src, cancel, out, entry.sha or hashes.get(key), progress)
            out.flush()
            os.fsync(out.fileno())
        row["sha256"] = digest
        readback = _stream(part, cancel)
        if _source_call(_stamp, src) != stamp:
            plan.guard()
            part.unlink()
            return "changed-during-copy"
        if size != stamp[0] or readback != (size, digest):
            raise OSError(f"Read-back verification failed for {rel}")
        _check(cancel)
        plan.guard()
        _destination(plan.base, rel)
        if (_stamp(dst) if dst.exists() else None) != entry.before:
            return "conflict"
        os.utime(part, ns=(stamp[1], stamp[1]))
        os.replace(part, dst)
        hashes[key] = digest
    plan.verified[rel.as_posix()] = [*_stamp(dst), row["sha256"]]
    return "copied" if entry.action == "copy" else "unchanged"


def _atomic(path, payload):
    tmp = path.with_name(path.name + ".lda-part")
    if is_link(tmp):
        raise ValueError(f"Linked temporary path {tmp}. Choose another target in Settings.")
    tmp.unlink(missing_ok=True)
    with tmp.open("x", encoding="utf-8") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _begin(plan):
    # If the drive disappears before latest.json, this scopes recovery to
    # paths the exporter was actually writing, including updated files.
    if plan.target.locate() != plan.base:
        raise ValueError("Drive moved. Refresh before exporting.")
    if shutil.disk_usage(plan.base).free < plan.required + RESERVE:
        raise ValueError("Insufficient space. Free space and retry.")
    pending = _destination(plan.base, plan.latest.with_name("pending.json"), create=True)
    # Keep the original plan.pending for ownership checks during transfer.
    names = plan.pending.union(e.rel.as_posix() for e in plan.entries if e.action == "copy")
    _atomic(pending, json.dumps(sorted(names), ensure_ascii=False))
    return names


def _save(plan, manifest, pending_names):
    plan.guard()
    latest = _destination(plan.base, plan.latest, create=True)
    history = latest.with_name(datetime.now().strftime("export-%Y%m%d-%H%M%S-%f.json"))
    payload = json.dumps(manifest, indent=2, ensure_ascii=False)
    _atomic(history, payload)
    _atomic(latest, payload)
    # Older verified records say nothing about the current attempt. A
    # successful transfer has already replaced or removed its owned part.
    pending_names.difference_update(row["path"] for row in manifest["files"]
                                    if row["result"] in ("copied", "unchanged"))
    pending = _destination(plan.base, plan.latest.with_name("pending.json"))
    if pending_names:
        _atomic(pending, json.dumps(sorted(pending_names), ensure_ascii=False))
    else:
        pending.unlink(missing_ok=True)


def execute(plans, cancel, operator="", progress=lambda *args: None):
    total = sum(p.required for p in plans if not p.error)
    done, hashes, summary = 0, {}, []
    stopped = set()
    for plan in plans:
        if plan.target.id in stopped:
            summary.append(f"{plan.label} — skipped · previous drive error")
            continue
        if plan.error or cancel.is_set():
            summary.append(f"{plan.label} — skipped · {plan.error or 'cancelled'}")
            continue
        try:
            pending_names = _begin(plan)
        except (OSError, ValueError) as exc:
            stopped.add(plan.target.id)
            summary.append(f"{plan.label} — failed · {exc} Check the drive in Settings.")
            continue
        rows, error, counts = [], "", Counter()
        exp = plan.exp
        for entry in plan.entries:
            row = dict(path=entry.rel.as_posix(), bytes=entry.stamp[0], mtime_ns=entry.stamp[1], sha256=entry.sha)
            rows.append(row)

            def update(n):
                progress(int(100 * (done + n) / max(total, 1)), f"{plan.label} · {entry.rel}")

            try:
                _check(cancel)
                update(0)
                result = _transfer(plan, entry, hashes, cancel, update, row)
            except SourceError as exc:
                result = "failed"
                row["error"] = str(exc)
                error = f"Cannot read {entry.rel}. Check source access and retry."
            except CancelledError:
                result = "failed"
                row["error"] = "cancelled"
            except Exception as exc:
                problem = _path_problem(exc, entry.rel)
                if not problem:
                    stopped.add(plan.target.id)
                result = "failed"
                error = row["error"] = problem or str(exc)
            row["result"] = result
            counts[result] += 1
            if entry.action == "copy":
                done += entry.stamp[0]
            if plan.target.id in stopped or cancel.is_set():
                break
        good = counts["copied"] + counts["unchanged"]
        if good == len(plan.entries):
            status = "partial" if exp.skipped else "complete"
        elif cancel.is_set():
            status = "cancelled"
        elif good or exp.skipped or counts["conflict"] or counts["changed-during-copy"]:
            status = "partial"
        else:
            status = "failed"
        manifest = dict(contract_version="lda-export/1", submission_id=uuid4().hex,
                        created_at=datetime.now().astimezone().isoformat(), producer=f"LDA {__version__}",
                        operator=operator, experiment_id=exp.name, source=dict(data=str(exp.layout.data),
                        media=str(exp.layout.media)), status=status, files=rows, verified=plan.verified,
                        warnings=plan.warnings, planned_files=len(plan.entries),
                        skipped_folders=[p.relative_to(exp.layout.data).as_posix() for p in exp.skipped])
        try:
            _save(plan, manifest, pending_names)
        except Exception as exc:
            stopped.add(plan.target.id)
            error += f" Cannot save manifest. Check the drive and retry ({exc})."
            if status == "complete":
                status = "partial"
        if exp.skipped:
            error += f" {len(exp.skipped)} skipped folder(s). Repair metadata and refresh."
        if counts["changed-during-copy"]:
            error += " Export again after edits finish."
        summary.append(f"{plan.label} — {status} · {good}/{len(plan.entries)} verified · "
                       f"{counts['conflict']} conflicts · {counts['changed-during-copy']} changed during copy {error}")
    return summary
