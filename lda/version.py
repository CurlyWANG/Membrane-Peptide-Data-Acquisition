"""Version and build identification.

`build_info()` says exactly which code is running: the release version (lda.__version__) and,
when the program runs from a git checkout, the commit and whether files were modified since
that commit. It is written into every TDMS file, the log and the About dialog, so any data file
can be traced back to the code that recorded it.

The commit is read directly from the .git folder, so it also works on a computer without git
installed (e.g. a folder copied to the lab PC together with its .git folder). Detecting local
modifications needs the git program; without it `dirty` is None ("unknown").
"""
from __future__ import annotations

import functools
import re
import subprocess
from pathlib import Path

from . import __version__

ROOT = Path(__file__).resolve().parents[1]


def pep440(version: str) -> str:
    """'1.0.0-alpha.5' -> '1.0.0a5' (the spelling used in pyproject.toml)."""
    v = version.strip().lower()
    v = re.sub(r"[-_.]?(alpha|a)[-_.]?(\d+)", r"a\2", v)
    v = re.sub(r"[-_.]?(beta|b)[-_.]?(\d+)", r"b\2", v)
    v = re.sub(r"[-_.]?(rc|c)[-_.]?(\d+)", r"rc\2", v)
    return v


def read_git_head(root: Path) -> str | None:
    """Full commit hash of HEAD, read from the files in .git (no git program needed)."""
    git = Path(root) / ".git"
    if git.is_file():                                   # worktree / submodule: "gitdir: <path>"
        text = git.read_text(encoding="utf-8").strip()
        if not text.startswith("gitdir:"):
            return None
        git = (Path(root) / text[len("gitdir:"):].strip()).resolve()
    head = git / "HEAD"
    if not head.is_file():
        return None
    ref = head.read_text(encoding="utf-8").strip()
    if not ref.startswith("ref:"):
        return ref or None                              # detached HEAD holds the hash itself
    name = ref[len("ref:"):].strip()
    loose = git / name
    if loose.is_file():
        return loose.read_text(encoding="utf-8").strip() or None
    packed = git / "packed-refs"
    if packed.is_file():
        for line in packed.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == name:
                return parts[0]
    return None


def _git(root: Path, *args: str) -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=3,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


@functools.lru_cache(maxsize=1)
def build_info(root: Path = ROOT) -> dict:
    info = {"version": __version__, "commit": "unknown", "dirty": None, "describe": ""}
    try:
        sha = read_git_head(root)
    except OSError:
        sha = None
    if sha and re.fullmatch(r"[0-9a-f]{7,64}", sha):
        info["commit"] = sha[:12]
    status = _git(root, "status", "--porcelain", "--untracked-files=no")
    if status is not None:
        info["dirty"] = bool(status)
    info["describe"] = _git(root, "describe", "--tags", "--always", "--dirty") or ""
    return info


def version_string() -> str:
    """Human-readable, e.g. '1.0.0-alpha.5 (commit 1a2b3c4)' or '… (commit 1a2b3c4, modified)'."""
    b = build_info()
    if b["commit"] == "unknown":
        return b["version"]
    mod = ", modified" if b["dirty"] else ""
    return f"{b['version']} (commit {b['commit'][:7]}{mod})"
