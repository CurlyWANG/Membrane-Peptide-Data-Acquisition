"""Identify a selected directory by its marker, never by drive letter alone."""
from dataclasses import dataclass, replace
from datetime import datetime
import json
from pathlib import Path
import sys
from uuid import uuid4

from .export_sources import is_link, unsafe_relative

MARKER = ".lda-export-target.json"


def windows_drives(kernel):
    bits = kernel.GetLogicalDrives()
    for i in range(26):
        root = chr(65 + i) + ":\\"
        if bits & (1 << i) and kernel.GetDriveTypeW(root) in (2, 3):
            yield Path(root)


def volumes(*, mac_root=Path("/Volumes"), mountinfo=Path("/proc/self/mountinfo")):
    if sys.platform == "win32":
        import ctypes
        yield from windows_drives(ctypes.windll.kernel32)
        return
    yield Path("/")
    if sys.platform == "darwin":
        for path in mac_root.glob("*"):
            if not is_link(path) and path.is_dir():
                yield path
    elif mountinfo.exists():
        for line in mountinfo.read_text().splitlines():
            mount, fs = line.split(" - ", 1)
            if fs.split()[1].startswith("/dev/"):
                yield Path(mount.split()[4].replace(r"\040", " "))


def marker(folder):
    path = folder / MARKER
    if any(is_link(p) for p in (folder, *folder.parents, path)):
        raise ValueError("Linked target or marker. Select the original folder in Settings.")
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, dict) or not obj.get("id"):
        raise ValueError("Invalid marker. Choose a different target folder in Settings.")
    return obj


@dataclass(frozen=True)
class Location:
    name: str
    id: str
    volume: str
    relative: str
    suffix: str = "."

    @property
    def folder(self):
        return Path(self.volume) / self.relative

    @classmethod
    def select(cls, folder, name, *, create=True):
        if any(is_link(p) for p in (folder, *folder.parents)):
            raise ValueError("Linked target. Select the original folder in Settings.")
        folder = folder.resolve(strict=True)
        roots = [v for v in volumes() if folder.is_relative_to(v)]
        if not roots:
            raise ValueError("Choose a local fixed or removable drive.")
        volume = max(roots, key=lambda v: len(v.parts))
        try:
            info = marker(folder)
        except FileNotFoundError:
            if not create:
                return cls(name, "", str(volume), folder.relative_to(volume).as_posix())
            info = dict(id=uuid4().hex, name=name, created_at=datetime.now().astimezone().isoformat())
            with (folder / MARKER).open("x", encoding="utf-8") as f:
                json.dump(info, f, ensure_ascii=False)
        return cls(name, info["id"], str(volume), folder.relative_to(volume).as_posix())

    def locate(self):
        roots = sorted(dict.fromkeys(volumes()), key=lambda v: str(v) != self.volume)
        matches, present = [], False
        if unsafe_relative(Path(self.relative)) or unsafe_relative(Path(self.suffix)):
            raise ValueError("Invalid target path. Select the folder again in Settings.")
        for root in roots:
            p = root / self.relative
            try:
                if not p.is_dir():
                    continue
                present = True
                if marker(p)["id"] == self.id and p.resolve() == p:
                    matches.append(p)
            except (OSError, ValueError):
                continue
        if len(matches) > 1:
            raise ValueError("Duplicate marker ID. Disconnect the cloned drive and retry.")
        if not matches:
            reason = "Marker missing or changed" if present else "Not connected"
            raise ValueError(f"{reason}. Connect the drive or reselect its folder in Settings.")
        return matches[0]

    @property
    def path(self):
        return self.folder / self.suffix

    def relocated(self):
        root = self.locate()
        for _ in Path(self.relative).parts:
            root = root.parent
        return replace(self, volume=str(root))


class InvalidTarget(ValueError):
    """A folder choice needs attention even when the drive is available."""


@dataclass(frozen=True)
class Target:
    name: str
    id: str
    data: Location
    photos: Location
    checked: bool = True
    needs_selection: bool = False

    @classmethod
    def load(cls, row, layout):
        if "data" in row:
            return cls(**{**row, "data": Location(**row["data"]), "photos": Location(**row["photos"])})
        # Keep the original marker even when neither final folder exists yet.
        try:
            data, photos = layout.offsets()
        except ValueError:
            # The old preview could not resolve these roots. Keep both fields
            # editable, but block export until the user chooses distinct paths.
            data = photos = Path(".")
        base = Location(row["name"], row["id"], row["volume"], row["relative"])
        return cls(row["name"], row["id"], replace(base, suffix=str(data)),
                   replace(base, suffix=str(photos)), row.get("checked", True), data == photos)

    def relocated(self):
        if self.needs_selection:
            raise InvalidTarget("Could not convert automatically. Select both folders again in Settings.")
        if self.data.path == self.photos.path:
            raise InvalidTarget("Choose distinct data and photo folders in Settings.")
        current = replace(self, data=self.data.relocated(), photos=self.photos.relocated())
        if current.data.path == current.photos.path:
            raise InvalidTarget("Choose distinct data and photo folders in Settings.")
        return current
