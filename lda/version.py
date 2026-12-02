"""Version and build identification.

`build_info()` says exactly which code is running: the release version (lda.__version__) and,
when the program runs from a git checkout, the commit and whether files were modified since
that commit. It is written into every TDMS file, the log and the About dialog, so any data file
can be traced back to the code that recorded it.

Where the commit comes from (`source`):
  * "git checkout"       read directly from the .git folder (works without the git program);
  * "downloaded archive" a ZIP/tarball from GitHub (or `git archive`): git fills in
                         lda/_archive_info.txt when the archive is made (export-subst in .gitattributes);
  * "unknown"            neither is available.
Detecting local modifications needs a git checkout and the git program; otherwise `dirty` is None.
"""
from __future__ import annotations

import functools
import re
import subprocess
from pathlib import Path

from . import __version__

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_INFO = Path(__file__).resolve().parent / "_archive_info.txt"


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


def read_archive_info(path: Path = ARCHIVE_INFO) -> tuple[str | None, str]:
    """(commit, tag) written into _archive_info.txt by `git archive`; (None, "") in a checkout."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None, ""
    sha = lines[0].strip() if lines else ""
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha):            # still "$Format:%H$": not an archive
        return None, ""
    refs = lines[1] if len(lines) > 1 else ""
    tags = re.findall(r"tag: ([^,\s]+)", refs)
    return sha, (tags[0] if tags else "")


def _git(root: Path, *args: str) -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=3,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


@functools.lru_cache(maxsize=1)
def build_info(root: Path = ROOT, archive_info: Path = ARCHIVE_INFO) -> dict:
    info = {"version": __version__, "commit": "unknown", "dirty": None, "describe": "", "source": "unknown"}
    try:
        sha = read_git_head(root)
    except OSError:
        sha = None
    if sha and re.fullmatch(r"[0-9a-f]{7,64}", sha):
        info["commit"], info["source"] = sha[:12], "git checkout"
        status = _git(root, "status", "--porcelain", "--untracked-files=no")
        if status is not None:
            info["dirty"] = bool(status)
        info["describe"] = _git(root, "describe", "--tags", "--always", "--dirty") or ""
        return info
    sha, tag = read_archive_info(archive_info)
    if sha:
        info["commit"], info["source"], info["describe"] = sha[:12], "downloaded archive", tag
    return info


def version_string() -> str:
    """Human-readable, e.g. '1.0.0-alpha.5 (commit 1a2b3c4)' or '… (commit 1a2b3c4, modified)'."""
    b = build_info()
    if b["commit"] == "unknown":
        return b["version"]
    mod = ", modified" if b["dirty"] else ""
    return f"{b['version']} (commit {b['commit'][:7]}{mod})"
