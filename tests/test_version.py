"""Version bookkeeping: one version everywhere, and every data file names the code that wrote it."""
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from lda import APP_NAME, __version__, paths
from lda.version import build_info, pep440, read_git_head

ROOT = Path(__file__).resolve().parents[1]


def test_version_is_consistent_across_files():
    import tomllib
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["name"] == APP_NAME.lower()
    assert pyproject["project"]["version"] == pep440(__version__)
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## \[?{re.escape(__version__)}\]?", changelog, re.M), \
        f"CHANGELOG.md has no section for {__version__}"


def test_pep440_spelling():
    assert pep440("1.0.0-alpha.5") == "1.0.0a5"
    assert pep440("1.2.0-beta.1") == "1.2.0b1"
    assert pep440("1.2.0-rc.2") == "1.2.0rc2"
    assert pep440("1.2.0") == "1.2.0"


def test_read_git_head_variants(tmp_path):
    sha = "0123456789abcdef0123456789abcdef01234567"
    git = tmp_path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    assert read_git_head(tmp_path) is None
    (git / "packed-refs").write_text(f"# pack-refs with: peeled\n{sha} refs/heads/main\n")
    assert read_git_head(tmp_path) == sha                       # packed ref
    (git / "refs" / "heads" / "main").write_text(sha[::-1] + "\n")
    assert read_git_head(tmp_path) == sha[::-1]                 # loose ref wins
    (git / "HEAD").write_text(sha + "\n")
    assert read_git_head(tmp_path) == sha                       # detached HEAD


def test_build_info_shape():
    b = build_info()
    assert b["version"] == __version__
    assert b["commit"] == "unknown" or re.fullmatch(r"[0-9a-f]{12}", b["commit"])
    assert b["dirty"] in (None, True, False)


def test_every_recording_names_the_code_version(tmp_path):
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    w = Workstation(default_profile(), data_root=tmp_path, library_dir=tmp_path / "lib")
    props = w._root_props()
    assert props["app"] == APP_NAME
    assert props["app_version"] == __version__
    assert props["app_commit"] == build_info()["commit"]
    assert props["app_commit_dirty"] in ("yes", "no", "unknown")


def test_archive_info_from_github_zip(tmp_path):
    from lda.version import read_archive_info
    sha = "0123456789abcdef0123456789abcdef01234567"
    f = tmp_path / "_archive_info.txt"
    f.write_text("$Format:%H$\n$Format:%D$\n")                    # git checkout: not substituted
    assert read_archive_info(f) == (None, "")
    f.write_text(f"{sha}\nHEAD -> main, tag: v1.0.0-alpha.6, origin/main\n")
    assert read_archive_info(f) == (sha, "v1.0.0-alpha.6")
    info = build_info.__wrapped__(tmp_path / "no-git-here", f)  # no .git folder: falls back to the archive
    assert info["commit"] == sha[:12] and info["source"] == "downloaded archive" and info["dirty"] is None
    assert info["describe"] == "v1.0.0-alpha.6"


def test_archive_info_file_is_marked_for_substitution():
    attrs = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "lda/_archive_info.txt export-subst" in attrs
    assert (ROOT / "lda" / "_archive_info.txt").read_text(encoding="utf-8").startswith("$Format:%H$")


@pytest.mark.parametrize(("platform", "parent", "old", "new"), [
    ("win32", "AppData/Roaming", "LDA Studio", "LDA"),
    ("darwin", "Library/Application Support", "LDA Studio", "LDA"),
    ("linux", ".config", "lda-studio", "lda"),
])
def test_configuration_directory_after_rename(tmp_path, monkeypatch, platform, parent, old, new):
    monkeypatch.setattr(paths, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    for key in ("LDA_HOME", "LDA_STUDIO_HOME", "APPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(key, raising=False)
    parent = tmp_path / parent
    assert paths.config_dir() == parent / new
    old_dir = parent / old
    old_dir.mkdir()
    (old_dir / "settings.ini").write_text("[General]\n")
    assert (paths.config_dir() / "settings.ini").read_text() == "[General]\n"
    monkeypatch.setenv("LDA_STUDIO_HOME", str(tmp_path / "old-override"))
    assert paths.config_dir() == tmp_path / "old-override"
    monkeypatch.setenv("LDA_HOME", str(tmp_path / "override"))
    assert paths.config_dir() == tmp_path / "override"
