"""Read-only experiment inventory and portable paths. Never follow links from metadata."""
from concurrent.futures import CancelledError
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, datetime
import json
import os
from pathlib import Path, PureWindowsPath
import sqlite3
import stat

from nptdms import TdmsFile

from .recording_paths import pipette_number, recording_paths
from .report_files import safe_name

MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".mp4", ".avi", ".mov", ".bmp", ".nd2"}


def is_link(path):
    # Python 3.11 lacks Path.is_junction. Only name-surrogate links
    # redirect traversal; cloud placeholders and deduplication tags do not.
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    tag = getattr(info, "st_reparse_tag", None)
    if not tag:
        return stat.S_ISLNK(info.st_mode)
    # The constants are Windows-only. Use their Win32 values for simulated tags.
    return tag in (
        getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
        getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
    )


def unsafe_relative(path):
    # Settings can contain Windows syntax even when read on macOS.
    windows = PureWindowsPath(path)
    return bool(path.anchor or windows.anchor or ".." in path.parts or ".." in windows.parts)


@dataclass(frozen=True)
class Layout:
    data: Path
    media: Path

    def offsets(self):
        # Use path components (also works with PureWindowsPath in simulation).
        for base in (self.data, *self.data.parents):
            if self.media.is_relative_to(base):
                return self.data.relative_to(base), self.media.relative_to(base)
        if self.data.name.casefold() == self.media.name.casefold() or not (self.data.name and self.media.name):
            raise ValueError("Data and media paths conflict across drives. Choose distinct folder names in Settings.")
        return Path(self.data.name), Path(self.media.name)

    def preview(self, target, root, name):
        data, media = self.offsets()
        return target / data / root.relative_to(self.data), target / media / safe_name(name)


@dataclass(frozen=True)
class Experiment:
    layout: Layout
    root: Path
    name: str
    siblings: tuple
    today: bool
    report: str
    media_warnings: tuple = ()

    @property
    def media(self):
        return self.layout.media / safe_name(self.name)

    def sources(self, excluded=None):
        # A configured media root under this experiment may also contain
        # other experiments. Traverse it separately and only for this ID.
        seen = set()
        for folder in (self.root, *self.siblings, self.media):
            exclude = self.layout.media if folder != self.media else self.layout.data
            for path in _files(folder, exclude, excluded):
                if path not in seen:
                    seen.add(path)
                    yield path


def _files(folder, exclude, excluded):
    if is_link(folder):
        raise ValueError(f"Linked folder {folder}. Select the original folder in Settings.")
    try:
        entries = sorted(folder.iterdir())
    except FileNotFoundError:
        return
    for p in entries:
        if (p == exclude or p.name in (".lda-export", ".lda-export-target.json")
                or p.name.startswith(".lda-report-") or p.name.endswith(".lda-part")):
            if excluded is not None:
                excluded.add(p)
            continue
        if is_link(p):
            raise ValueError(f"Linked path {p}. Remove the link before exporting.")
        if p.is_dir():
            yield from _files(p, exclude, excluded)
        elif p.is_file():
            yield p
        else:
            raise ValueError(f"Cannot export {p}. Check the file and retry.")


def _metadata(path):
    if is_link(path):
        raise ValueError(f"Linked metadata {path}. Remove the link before exporting.")
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if (not isinstance(obj, dict) or not obj or not isinstance(obj.get("experiment", {}), dict)
            or not isinstance(obj.get("experiment_id", ""), str)):
        raise ValueError("Invalid metadata object")
    return obj


def discover(layout, today=None, cancel=None, warnings=None):
    warnings = [] if warnings is None else warnings
    invalid = set()

    def metadata(folder, filename):
        try:
            return _metadata(folder / filename)
        except (OSError, ValueError):
            invalid.add(folder)
            warnings.append(f"Skipped {folder}. Repair {filename} and refresh.")
            return {}

    today = today or date.today()
    roots, flat = {}, {}
    if layout.data.is_dir():
        for folder in sorted(layout.data.iterdir()):
            if is_link(folder) or not folder.is_dir() or folder.name.startswith("."):
                continue
            pip = metadata(folder, "pipette.json").get("experiment_id")
            meta = metadata(folder, "experiment.json")
            if folder in invalid:
                continue
            if pip:
                flat.setdefault(pip, []).append(folder)
            if meta:
                roots[folder] = str(meta.get("experiment", {}).get("id") or folder.name)
            elif not pip and folder != layout.media and any(
                    not is_link(p) and pipette_number(p) is not None and next(recording_paths(p), None)
                    for p in folder.glob("P*")):
                roots[folder] = folder.name
    for name in flat:
        if name not in roots.values():
            roots.setdefault(layout.data / safe_name(name), name)
    # A photo can precede the first recording.
    if layout.media.is_dir():
        known = {safe_name(name) for name in roots.values()}
        for p in sorted(layout.media.iterdir()):
            if not is_link(p) and p.name not in known and (p / "media_index.sqlite").is_file():
                roots.setdefault(layout.data / p.name, p.name)
    grouped = {}
    for root, name in roots.items():
        if root not in invalid:
            grouped.setdefault(name, []).append(root)
    items = []
    for name, (root, *others) in sorted(grouped.items()):
        for parent in (root, *others):
            for path in parent.glob("*/pipette.json"):
                if is_link(path.parent):
                    continue
                try:
                    _metadata(path)
                except (OSError, ValueError):
                    # Membership follows from the parent, regardless of metadata.
                    msg = f"Invalid {path}. Its folder will be copied. Check the metadata."
                    warnings.append(msg)
        exp = Experiment(layout, root, name, (*others, *flat.get(name, ())), False, "")
        latest, recent = 0, False
        for path in exp.sources():
            if cancel and cancel.is_set():
                raise CancelledError
            suffix = path.suffix.lower()
            # Folder corrections leave TDMS mtimes intact but invalidate report origins.
            journal = path.name == "events.jsonl" and path.is_relative_to(root / "Reports" / "Logs")
            if journal or suffix == ".tdms" or (suffix in MEDIA_SUFFIXES and path.is_relative_to(exp.media)):
                try:
                    stamp = path.stat()
                except OSError:
                    warnings.append(f"Cannot check {path}. Check source access and refresh.")
                    continue
                if not journal:
                    recent |= datetime.fromtimestamp(stamp.st_mtime).date() == today
                if journal or suffix == ".tdms":
                    latest = max(latest, stamp.st_mtime_ns)
        state = _report_state(exp, latest)
        items.append(replace(exp, today=recent, report=state))
    return items


def _media_warnings(exp, files, cancel):
    """Inspect stored references lexically. Never open a path read from metadata."""
    groups = {}

    def warn(category, message):
        groups.setdefault(category, set()).add(message)

    if exp.layout.data.anchor.casefold() != exp.layout.media.anchor.casefold():
        warn("cross-drive warnings", "Different drives use absolute media links. Keep the original drive available.")

    def check(src, link, *, index=False):
        if not link:
            return
        windows = PureWindowsPath(link)
        original = Path(os.path.normpath(src.parent / link))
        foreign = windows.drive and not Path(link).drive
        if foreign or not original.is_relative_to(exp.media):
            folder = windows.parent if foreign else original.parent
            experiment = next((p for p in (folder, *folder.parents) if p.name == exp.media.name), None)
            old_root = folder.parent if index else experiment.parent if experiment else folder
            warn("external media folders", f"Media at {folder} will not be exported. Temporarily set Media folder to {old_root} and retry.")
        elif Path(link).is_absolute() or windows.drive:
            warn("absolute media links", f"Absolute link to {original} will not follow the copy. Keep the original drive available.")
        elif original not in files:
            warn("missing media links", f"Broken media link to {original}. Restore the missing file or check Media folder in Settings.")

    for src in files:
        if cancel and cancel.is_set():
            raise CancelledError
        if src.suffix.lower() == ".tdms":
            try:
                with TdmsFile.open(src) as tdms:
                    md = json.loads(tdms.properties.get("metadata_json") or "{}")
                    check(src, md.get("media", {}).get("index"), index=True)
            except Exception:
                warn("unreadable TDMS files", f"Cannot verify links in {src.name}. Check the TDMS before relying on the copy.")
        elif src.name == "media_index.sqlite":
            try:
                with closing(sqlite3.connect(src.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                    query = "SELECT path FROM files WHERE experiment=? AND kind != 'tdms'"
                    for (path,) in db.execute(query, (exp.name,)):
                        check(src, path)
            except (sqlite3.Error, TypeError, ValueError, OSError):
                warn("unreadable media indexes", f"Cannot check {src}. Verify the media index before relying on the copy.")
    for category, messages in sorted(groups.items()):
        example = min(messages)
        yield example if len(messages) == 1 else f"{len(messages)} {category}. Example: {example}"


def _report_state(exp, latest):
    report = exp.root / "Reports" / (safe_name(exp.name) + " Report.html")
    if not exp.root.is_dir():
        return "media-only"
    if not report.is_file():
        return "missing"
    return "outdated" if report.stat().st_mtime_ns < latest else ""


def inventory(exp, *, warnings=None, cancel=None):
    """Use whole Shell folders when possible. Split branches with exclusions."""
    excluded = set()
    files = list(exp.sources(excluded))
    if not files:
        raise ValueError("No source files found. Check the data folder in Settings.")
    if warnings is not None:
        warnings.extend(_media_warnings(exp, set(files), cancel))
    split = {parent for path in excluded for parent in path.parents}
    data, photos = {}, {}
    for path in files:
        if path.is_relative_to(exp.media):
            group, base = photos, exp.layout.media
        else:
            group, base = data, exp.layout.data
        item = path
        path.relative_to(base)  # Never ascend beyond the configured root.
        while item.parent != base and item.parent not in split:
            item = item.parent
        group[item] = item.parent.relative_to(base)
    return data, photos
