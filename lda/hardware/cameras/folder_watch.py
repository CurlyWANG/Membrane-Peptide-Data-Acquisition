"""Import images saved by external camera software (e.g. NIS-Elements).

There is no reliable "file complete" signal from NIS-Elements, so a file is imported only
when its size and modification time have not changed for `stable_s` seconds (default 3 s),
and the copy is verified afterwards (source unchanged during the copy, copy size equal).
If a source file changes again after import (e.g. a long ND2 still being written), it is
imported again as a new copy. Failed imports are retried; nothing is marked done until the
copy has been verified. Files already in the folder when watching starts are ignored.
The file modification time is NOT the exposure time; events record which timestamp is used.
"""
from __future__ import annotations

import datetime as _dt
import os
import re
import shutil
import time
from pathlib import Path

PREVIEW_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
IMPORT_EXT = PREVIEW_EXT | {".nd2"}
MAX_RETRIES = 5


class ImportCheckError(OSError):
    pass


def _sig(path: str):
    st = os.stat(path)
    return st.st_size, st.st_mtime


class FolderWatcher:
    def __init__(self, folder: Path | None = None, stable_s: float = 3.0):
        self.folder: Path | None = None
        self.stable_s = stable_s
        self._done: dict[str, tuple] = {}         # path -> signature of the imported version
        self._seen: dict[str, tuple] = {}         # path -> (signature, first time seen with it)
        self._failures: dict[str, int] = {}
        if folder:
            self.set_folder(folder)

    def set_folder(self, folder: Path | None) -> None:
        self.folder = Path(folder) if folder else None
        self._seen.clear()
        self._failures.clear()
        self._done = {}
        for e in self._scan():
            try:
                self._done[e.path] = _sig(e.path)     # pre-existing files are not imported
            except OSError:
                pass

    def _scan(self):
        if not self.folder or not self.folder.is_dir():
            return []
        try:
            return [e for e in os.scandir(self.folder)
                    if e.is_file() and Path(e.name).suffix.lower() in IMPORT_EXT and not e.name.startswith(".")]
        except OSError:
            return []

    def poll(self, now: float | None = None) -> list[Path]:
        """Files that are new (or changed since import) and have been stable for stable_s."""
        now = time.monotonic() if now is None else now
        ready = []
        for e in self._scan():
            try:
                sig = _sig(e.path)
            except OSError:
                continue
            if sig[0] == 0 or self._done.get(e.path) == sig:
                continue
            if self._failures.get(e.path, 0) >= MAX_RETRIES:
                continue
            prev = self._seen.get(e.path)
            if prev is None or prev[0] != sig:
                self._seen[e.path] = (sig, now)
            elif now - prev[1] >= self.stable_s:
                ready.append(Path(e.path))
        return sorted(ready, key=lambda p: p.stat().st_mtime)

    def mark_done(self, path: Path, sig: tuple) -> None:
        self._done[str(path)] = sig
        self._seen.pop(str(path), None)
        self._failures.pop(str(path), None)

    def mark_failed(self, path: Path) -> int:
        n = self._failures.get(str(path), 0) + 1
        self._failures[str(path)] = n
        self._seen.pop(str(path), None)
        return n

    def is_update(self, path: Path) -> bool:
        return str(path) in self._done

    def latest(self) -> Path | None:
        files = [Path(e.path) for e in self._scan()]
        return max(files, key=lambda p: p.stat().st_mtime) if files else None


def microscope_stem(cell: int, lipid: str, pipette: int | None, note: str) -> str:
    parts = [f"Cell{cell}", lipid, f"Pipette{pipette}" if pipette is not None else "", note]
    stem = "_".join(part.strip() for part in parts if part.strip())
    # Metadata can contain fractions and mixtures such as PC/PG or PC:PE.
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", stem)[:180].rstrip(" .")


def photo_stem(value: str) -> str:
    name = value.strip()
    if (not name or len(name) > 180 or name.endswith(".")
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or re.fullmatch(r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?", name, re.I)):
        raise ValueError("Enter a valid Windows file name without a folder path.")
    return name


def reserve_photo(dest_dir: Path, stem: str, suffix: str):
    """Return a unique photo path and its open binary stream."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    i = 1
    while True:
        base = stem if i == 1 else f"{stem}_{i}"
        dest = dest_dir / (base + suffix)
        try:
            out = dest.open("xb")
            return dest, out
        except FileExistsError:
            i += 1


def import_image(src: Path, dest_dir: Path, stem: str | None = None) -> tuple[Path, dict]:
    """Copy and verify, reserving a unique destination for each image."""
    src = Path(src)
    stem = src.stem if stem is None else photo_stem(stem)
    before = _sig(str(src))
    dest, out = reserve_photo(dest_dir, stem, src.suffix)
    try:
        with out, src.open("rb") as source:
            shutil.copyfileobj(source, out)
        shutil.copystat(src, dest)
        after = _sig(str(src))
        if before != after or dest.stat().st_size != after[0]:
            raise ImportCheckError(f"{src.name} changed while it was being copied; will retry.")
    except OSError:
        dest.unlink(missing_ok=True)
        raise
    mtime = _dt.datetime.fromtimestamp(after[1]).astimezone()
    info = {
        "source_path": str(src),
        "source_size": after[0],
        "image_file": str(dest),
        "file_modified": mtime.isoformat(timespec="milliseconds"),
        "imported": _dt.datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "timestamp_source": "file modification time (not camera exposure time)",
        "signature": list(after),
    }
    return dest, info
