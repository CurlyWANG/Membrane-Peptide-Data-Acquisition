"""Protocol library: one JSON file per protocol in a folder."""
from __future__ import annotations

import datetime as _dt
import json
import re
import shutil
from pathlib import Path

from .models import Protocol


def _slug(name: str) -> str:
    s = re.sub(r"[^\w\-. ]+", "_", name, flags=re.UNICODE).strip() or "protocol"
    return s[:80]


class ProtocolLibrary:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def _index(self) -> dict[str, tuple[Path, dict]]:
        """Protocol name -> (file, data). The name inside the file is authoritative."""
        idx = {}
        for p in sorted(self.folder.glob("*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                idx.setdefault(d.get("name", p.stem), (p, d))
            except Exception:
                continue
        return idx

    def path_for(self, name: str) -> Path:
        hit = self._index().get(name)
        return hit[0] if hit else self.folder / f"{_slug(name)}.json"

    def names(self, *, kind: str | None = None) -> list[str]:
        items = [(not d.get("favorite", False), n.lower(), n) for n, (_p, d) in self._index().items()
                 if kind is None or d.get("kind") == kind]
        return [n for _, _, n in sorted(items)]

    def favorites(self) -> set[str]:
        return {n for n, (_p, d) in self._index().items() if d.get("favorite")}

    def list(self) -> list[Protocol]:
        return [self.load(n) for n in self.names()]

    def exists(self, name: str) -> bool:
        return name in self._index()

    def load(self, name: str) -> Protocol:
        return Protocol.from_dict(json.loads(self.path_for(name).read_text(encoding="utf-8")))

    def save(self, protocol: Protocol, overwrite: bool = True) -> Path:
        path = self.path_for(protocol.name)
        if path.exists():
            if not overwrite:
                raise FileExistsError(f"A protocol named '{protocol.name}' already exists.")
            try:
                old = Protocol.from_dict(json.loads(path.read_text(encoding="utf-8")))
                protocol.version = max(protocol.version, old.version + 1)
            except Exception:
                pass
        protocol.modified = _dt.datetime.now().astimezone().isoformat(timespec="seconds")
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(protocol.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
        return path

    def delete(self, name: str) -> None:
        self.path_for(name).unlink(missing_ok=True)

    def rename(self, old: str, new: str) -> None:
        if self.exists(new):
            raise FileExistsError(f"A protocol named '{new}' already exists.")
        p = self.load(old)
        p.name = new
        self.save(p, overwrite=False)
        self.delete(old)

    def duplicate(self, name: str) -> str:
        p = self.load(name)
        base, i = f"{name} copy", 1
        new = base
        while self.exists(new):
            i += 1
            new = f"{base} {i}"
        p.name, p.version, p.favorite = new, 1, False
        p.id = Protocol().id
        self.save(p, overwrite=False)
        return new

    def set_favorite(self, name: str, favorite: bool) -> None:
        p = self.load(name)
        p.favorite = favorite
        self.save(p)

    def import_file(self, path: Path) -> str:
        p = Protocol.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
        name, i = p.name, 1
        while self.exists(p.name):
            i += 1
            p.name = f"{name} ({i})"
        self.save(p, overwrite=False)
        return p.name

    def export_file(self, name: str, dest: Path) -> None:
        shutil.copyfile(self.path_for(name), dest)

    def install_examples(self, example_dir: Path, *, empty_only: bool = True) -> int:
        """Install bundled protocols without replacing a user file or an existing name."""
        example_dir = Path(example_dir)
        if (empty_only and any(self.folder.glob("*.json"))) or not example_dir.exists():
            return 0
        n = 0
        names = set(self.names())
        for p in example_dir.glob("*.json"):
            name = json.loads(p.read_text(encoding="utf-8"))["name"]
            dest = self.folder / p.name
            if dest.exists() or name in names:
                continue
            shutil.copyfile(p, dest)
            names.add(name)
            n += 1
        return n
