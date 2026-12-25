"""Startup must never replace the saved hardware profile with a simulated one."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from lda.hardware import startup_profile
from lda.hardware.config import HardwareProfile, default_profile
from lda.hardware.startup_profile import load_startup_profile

ROOT = Path(__file__).resolve().parents[1]
BACKUP = re.compile(r"current\.unreadable-\d{8}-\d{6}\.json")


def write_real_profile(path):
    default_profile("nidaqmx", "Dev1").save(path)
    return path.read_bytes()


def test_simulation_start_leaves_the_saved_profile_alone(tmp_path):
    current = tmp_path / "current.json"
    before = write_real_profile(current)
    os.utime(current, (1_000_000_000, 1_000_000_000))
    start = load_startup_profile(tmp_path, None, simulation=True)
    assert start.profile.simulated and not start.persist and not start.problem
    assert current.read_bytes() == before
    assert current.stat().st_mtime == 1_000_000_000
    assert list(tmp_path.iterdir()) == [current]


def test_first_start_does_not_write_a_profile(tmp_path):
    start = load_startup_profile(tmp_path, None, simulation=False)
    assert start.profile.simulated and not start.persist and not start.problem
    assert list(tmp_path.iterdir()) == []


def test_valid_profile_is_loaded_migrated_and_saved(tmp_path):
    current = tmp_path / "current.json"
    old = default_profile("nidaqmx", "Dev1")
    old.channels[0].name, old.channels[0].color = "Membrane Voltage", "#2563A8"
    old.channels[1].name, old.channels[1].color = "Membrane Current", "#c2410c"
    old.save(current)
    start = load_startup_profile(tmp_path, None, simulation=False)
    assert start.persist and not start.problem and start.backup is None
    for profile in (start.profile, HardwareProfile.load(current)):
        assert not profile.simulated and profile.device == "Dev1"
        assert [(c.name, c.color) for c in profile.channels[:2]] == [("Voltage", "#1F5FC8"), ("Current", "#8E35CF")]


@pytest.mark.parametrize("content", [b'{"name": ', b"[1, 2]", b"\xff\xfe\x00broken", b""])
def test_unreadable_profile_is_kept_and_copied(tmp_path, content):
    current = tmp_path / "current.json"
    current.write_bytes(content)
    start = load_startup_profile(tmp_path, None, simulation=False)
    assert start.profile.simulated and not start.persist
    assert current.read_bytes() == content
    assert BACKUP.fullmatch(start.backup.name)
    assert start.backup.parent == tmp_path and start.backup.read_bytes() == content
    assert str(current) in start.problem and str(start.backup) in start.problem
    assert "The saved profile was not changed." in start.problem


def test_failures_in_the_same_second_keep_every_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(startup_profile.time, "strftime", lambda _format: "20261224-120000")
    current = tmp_path / "current.json"
    names = []
    for content in (b"first", b"second", b"third"):
        current.write_bytes(content)
        backup = load_startup_profile(tmp_path, None, simulation=False).backup
        assert backup.read_bytes() == content
        names.append(backup.name)
    stem = "current.unreadable-20261224-120000"
    assert names == [f"{stem}.json", f"{stem}-2.json", f"{stem}-3.json"]
    assert (tmp_path / names[0]).read_bytes() == b"first"


@pytest.mark.parametrize("failure", ["error", "short copy"])
def test_failed_backup_still_leaves_the_original(tmp_path, monkeypatch, failure):
    def copy(source, target):
        Path(target).write_bytes(b"{")
        if failure == "error":
            raise OSError("No space left on device")

    monkeypatch.setattr(shutil, "copy2", copy)
    current = tmp_path / "current.json"
    current.write_bytes(b"{broken")
    start = load_startup_profile(tmp_path, None, simulation=False)
    assert start.profile.simulated and not start.persist and start.backup is None
    assert "A backup copy could not be made" in start.problem
    assert "A copy was saved as" not in start.problem
    assert current.read_bytes() == b"{broken"
    assert list(tmp_path.iterdir()) == [current], "a partial copy must not look like a backup"


def test_unreadable_profile_argument_does_not_touch_the_saved_one(tmp_path):
    hardware = tmp_path / "hardware"
    hardware.mkdir()
    before = write_real_profile(hardware / "current.json")
    chosen = tmp_path / "chosen.json"
    chosen.write_text("{broken")
    start = load_startup_profile(hardware, chosen, simulation=False)
    assert start.profile.simulated and not start.persist and start.backup is None
    assert str(chosen) in start.problem and "copy" not in start.problem
    assert "The saved profile was not changed." in start.problem
    assert [p.name for p in hardware.iterdir()] == ["current.json"]
    assert (hardware / "current.json").read_bytes() == before


def test_readable_profile_argument_becomes_the_saved_one(tmp_path):
    hardware = tmp_path / "hardware"
    hardware.mkdir()
    chosen = tmp_path / "chosen.json"
    default_profile("nidaqmx", "Dev7").save(chosen)
    start = load_startup_profile(hardware, chosen, simulation=False)
    assert start.persist and not start.problem
    assert HardwareProfile.load(hardware / "current.json").device == "Dev7"


def test_problem_is_shown_once_with_both_paths(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    import main
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: shown.append((title, text)))
    main.show_profile_problem(load_startup_profile(tmp_path, None, simulation=False))
    assert not shown
    (tmp_path / "current.json").write_text("{broken")
    start = load_startup_profile(tmp_path, None, simulation=False)
    main.show_profile_problem(start)
    (title, text), = shown
    assert title == "Hardware profile could not be read"
    assert str(tmp_path / "current.json") in text and str(start.backup) in text
    assert "running in Simulation for this session" in text


def test_simulation_program_start_keeps_the_saved_profile(tmp_path):
    """Run the actual entry point with --simulation in an isolated home folder."""
    pytest.importorskip("PySide6")
    hardware = tmp_path / "hardware"
    hardware.mkdir()
    before = write_real_profile(hardware / "current.json")
    script = ("import sys; from PySide6.QtCore import QTimer; from PySide6.QtWidgets import QApplication; import main; "
              "run = QApplication.exec; "
              "QApplication.exec = lambda *a: (QTimer.singleShot(300, QApplication.closeAllWindows), run())[1]; "
              "sys.exit(main.main(['--simulation']))")
    env = {**os.environ, "LDA_HOME": str(tmp_path), "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
           "QT_QPA_PLATFORM": "offscreen"}
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert (hardware / "current.json").read_bytes() == before
    assert [p.name for p in hardware.iterdir()] == ["current.json"]


@pytest.fixture
def make_window(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from lda.core.workstation import Workstation
    from lda.ui.main_window import MainWindow
    monkeypatch.setenv("LDA_HOME", str(tmp_path / "home"))
    app = QApplication.instance() or QApplication([])
    opened = []

    def make(**options):
        ws = Workstation(default_profile(), data_root=tmp_path / "data", library_dir=tmp_path / "lib")
        w = MainWindow(ws, QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat), **options)
        w.ui_timer.stop()
        opened.append(w)
        return w, tmp_path / "home" / "hardware" / "current.json"

    yield make
    for w in opened:
        w.ws.shutdown()
        w.ws.poll()
        w.close()
    app.processEvents()


def change_gain_and_rate(w):
    w._set_amp("alpha", 5.0)
    rate = next(w.rate_combo.itemData(i) for i in range(w.rate_combo.count())
                if w.rate_combo.itemData(i) != w.ws.profile.sample_rate)
    w.rate_combo.setCurrentIndex(w.rate_combo.findData(rate))
    w._rate_changed(0)
    return rate


def confirm_hardware(w, monkeypatch, profile):
    """Confirm the hardware dialog with this profile, without opening it or any device."""
    from lda.ui import main_window

    class Dialog:
        result_profile = profile

        def __init__(self, ws, parent):
            pass

        def exec(self):
            return True

    monkeypatch.setattr(main_window, "HardwareDialog", Dialog)
    w.configure_hardware()


def test_temporary_simulation_never_saves_its_profile(make_window, monkeypatch):
    w, current = make_window(persist_profile=False)
    current.parent.mkdir(parents=True, exist_ok=True)
    before = write_real_profile(current)
    change_gain_and_rate(w)
    confirm_hardware(w, monkeypatch, default_profile())
    assert current.read_bytes() == before


def test_real_profile_confirmed_in_the_dialog_is_saved(make_window, monkeypatch):
    w, current = make_window(persist_profile=False)
    confirm_hardware(w, monkeypatch, default_profile("nidaqmx", "Dev3"))
    assert HardwareProfile.load(current).device == "Dev3"
    w._set_amp("alpha", 5.0)
    assert HardwareProfile.load(current).amplifier.alpha == 5.0
    confirm_hardware(w, monkeypatch, default_profile())
    assert HardwareProfile.load(current).simulated, "leaving real hardware in the dialog is an explicit choice"


def test_normal_session_still_saves_gain_and_rate(make_window):
    w, current = make_window()
    rate = change_gain_and_rate(w)
    saved = json.loads(current.read_text())
    assert saved["sample_rate"] == rate and saved["amplifier"]["alpha"] == 5.0
