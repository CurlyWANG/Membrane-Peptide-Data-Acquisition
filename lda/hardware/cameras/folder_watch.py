"""Import images saved by external camera software (e.g. NIS-Elements).

A file counts as finished when its size and modification time are unchanged over two
consecutive polls. Files already in the folder when watching starts are ignored.
Imported files are copied (never moved or modified) and never overwrite existing files.
The file modification time is NOT the exposure time; events record which timestamp is used.
"""
from __future__ import annotations

import datetime as _dt
import os
import shutil
from pathlib import Path

PREVIEW_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
IMPORT_EXT = PREVIEW_EXT | {".nd2"}


class FolderWatcher:
    def __init__(self, folder: Path | None = None):
        self.folder: Path | None = None
        self._known: set[str] = set()
        self._pending: dict[str, tuple[int, float]] = {}
        if folder:
            self.set_folder(folder)

    def set_folder(self, folder: Path | None) -> None:
        self.folder = Path(folder) if folder else None
        self._pending.clear()
        self._known = {e.path for e in self._scan()}

    def _scan(self):
        if not self.folder or not self.folder.is_dir():
            return []
        try:
            return [e for e in os.scandir(self.folder)
                    if e.is_file() and Path(e.name).suffix.lower() in IMPORT_EXT and not e.name.startswith(".")]
        except OSError:
            return []

    def poll(self) -> list[Path]:
        done = []
        for e in self._scan():
            if e.path in self._known:
                continue
            try:
                st = e.stat()
            except OSError:
                continue
            sig = (st.st_size, st.st_mtime)
            if st.st_size > 0 and self._pending.get(e.path) == sig:
                self._known.add(e.path)
                self._pending.pop(e.path, None)
                done.append(Path(e.path))
            else:
                self._pending[e.path] = sig
        return sorted(done, key=lambda p: p.stat().st_mtime)

    def latest(self) -> Path | None:
        files = [Path(e.path) for e in self._scan()]
        return max(files, key=lambda p: p.stat().st_mtime) if files else None


def import_image(src: Path, dest_dir: Path) -> tuple[Path, dict]:
    src = Path(src)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    i = 1
    while dest.exists():
        i += 1
        dest = dest_dir / f"{src.stem}_{i}{src.suffix}"
    shutil.copy2(src, dest)
    mtime = _dt.datetime.fromtimestamp(src.stat().st_mtime).astimezone()
    info = {
        "source_path": str(src),
        "image_file": str(dest),
        "file_modified": mtime.isoformat(timespec="milliseconds"),
        "imported": _dt.datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "timestamp_source": "file modification time (not camera exposure time)",
    }
    return dest, info
