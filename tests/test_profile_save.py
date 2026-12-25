"""A failed save must never damage the only copy of the hardware profile."""
import os

import pytest

from lda.hardware.config import HardwareProfile, default_profile


@pytest.fixture
def saved(tmp_path):
    path = tmp_path / "current.json"
    default_profile("nidaqmx", "Dev1").save(path)
    return path


def test_save_replaces_the_file_and_leaves_nothing_else(saved):
    default_profile("nidaqmx", "Dev2").save(saved)
    assert HardwareProfile.load(saved).device == "Dev2"
    assert list(saved.parent.iterdir()) == [saved]


def test_new_file_can_be_read_by_others_like_any_other_file(tmp_path):
    ordinary = tmp_path / "ordinary.json"
    ordinary.write_text("{}")
    default_profile().save(tmp_path / "new.json")
    assert (tmp_path / "new.json").stat().st_mode == ordinary.stat().st_mode


def test_disk_error_while_writing_keeps_the_old_profile(saved, monkeypatch):
    before = saved.read_bytes()

    def full(_fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError, match=r"current\.json.*was not saved.*No space left on device"):
        default_profile("nidaqmx", "Dev2").save(saved)
    assert saved.read_bytes() == before and list(saved.parent.iterdir()) == [saved]


def test_file_in_use_on_windows_keeps_the_old_profile(saved, monkeypatch):
    """Windows refuses to replace a file another program holds open (simulated)."""
    before = saved.read_bytes()

    def in_use(_source, _target):
        raise PermissionError(13, "The process cannot access the file")

    monkeypatch.setattr(os, "replace", in_use)
    with pytest.raises(OSError, match=r"current\.json.*was not saved.*cannot access the file"):
        default_profile("nidaqmx", "Dev2").save(saved)
    assert saved.read_bytes() == before and list(saved.parent.iterdir()) == [saved]


def test_unserializable_profile_writes_nothing(saved):
    before = saved.read_bytes()
    broken = default_profile()
    broken.name = object()
    with pytest.raises(TypeError):
        broken.save(saved)
    assert saved.read_bytes() == before and list(saved.parent.iterdir()) == [saved]


def test_two_saves_use_different_temporary_files(saved, monkeypatch):
    seen, replace = [], os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (seen.append(str(a)), replace(a, b)))
    for _ in range(2):
        default_profile().save(saved)
    assert len(set(seen)) == 2 and all(os.path.dirname(name) == str(saved.parent) for name in seen)
