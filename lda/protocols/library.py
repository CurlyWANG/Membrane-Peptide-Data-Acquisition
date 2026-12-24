"""Protocol library: one JSON file per protocol in a folder."""
from __future__ import annotations

import datetime as _dt
import json
import re
import shutil
from pathlib import Path

from .models import Protocol

# User order of the cycling protocols in the Voltage Cycling options window: one protocol id per
# line. Not a .json file, so older LDA versions (which read every *.json here as a protocol and
# use "any *.json" to decide whether the library is empty) never see it.
CYCLE_ORDER_FILE = "cycle-order.txt"
MAX_NAME_LENGTH = 60
# Windows refuses these as file names, with or without an extension.
_RESERVED_STEMS = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def _slug(name: str) -> str:
    s = re.sub(r"[^\w\-. ]+", "_", name, flags=re.UNICODE).strip() or "protocol"
    return s[:80]


def _protocol_id(data: dict) -> str:
    value = data.get("id")
    return value if isinstance(value, str) else ""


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

    def cycle_order(self) -> list[tuple[str, dict]]:
        """kind=cycle protocols as (name, raw data) in the order of CYCLE_ORDER_FILE.

        Protocols the file does not list follow in names() order; ids no longer in the library are
        ignored. Several protocols can share an id (an imported copy keeps it): the k-th line with
        that id places the k-th of them in names() order, so their relative order is always names()
        order. A missing or unreadable file gives plain names() order.
        """
        index = self._index()
        # Same order as names(kind="cycle"), but a file whose name is not text is left out
        # instead of breaking the whole list.
        names = [n for _, _, n in sorted((not d.get("favorite", False), n.lower(), n) for n, (_p, d) in index.items()
                                         if isinstance(n, str) and d.get("kind") == "cycle")]
        pending: dict[str, list[str]] = {}
        for name in names:
            pending.setdefault(_protocol_id(index[name][1]), []).append(name)
        ordered = []
        for line in self._read_cycle_order():
            group = pending.get(line)
            if line and group:
                ordered.append(group.pop(0))
        placed = set(ordered)
        ordered += [n for n in names if n not in placed]
        return [(n, index[n][1]) for n in ordered]

    def _read_cycle_order(self) -> list[str]:
        try:
            text = (self.folder / CYCLE_ORDER_FILE).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return []
        return [line.strip() for line in text.splitlines()]

    def save_cycle_order(self, names: list[str]) -> None:
        """Write the cycling-protocol order (names in display order) as protocol ids."""
        index = self._index()
        ids = [_protocol_id(index[n][1]) for n in names if n in index]
        path = self.folder / CYCLE_ORDER_FILE
        tmp = path.with_name(CYCLE_ORDER_FILE + ".tmp")
        tmp.write_text("".join(f"{i}\n" for i in ids if i), encoding="utf-8")
        tmp.replace(path)

    def name_problem(self, name: str, current: str | None = None) -> str:
        """Why `name` cannot be used for a new or renamed protocol ("" if it can).

        `current` is the protocol being renamed; it does not count as a clash with itself.
        Names are compared without case against every protocol kind, and two names that map to
        the same file name are refused, because one file holds one protocol.
        """
        if not name.strip():
            return "Enter a name."
        if name != name.strip():
            return "Remove the spaces at the start or end of the name."
        if len(name) > MAX_NAME_LENGTH:
            return f"Use at most {MAX_NAME_LENGTH} characters."
        if current is not None and name != current and name.casefold() == str(current).casefold():
            # On Windows and macOS the new file name is the old file: refuse instead of guessing.
            return "Changing only the letter case is not supported. Choose a different name."
        index = self._index()
        own = index.get(current)
        for other, (path, _data) in index.items():
            if other == current:
                continue
            if str(other).casefold() == name.casefold():
                return f"A protocol named “{other}” already exists."
        slug = _slug(name)
        if slug.split(".")[0].strip().upper() in _RESERVED_STEMS:
            return "This name cannot be used. Choose a different name."
        target = f"{slug}.json".casefold()
        for path in self.folder.glob("*.json"):
            if path.name.casefold() == target and not (own and path == own[0] and name == current):
                return "This name cannot be used. Choose a different name."
        return ""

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
