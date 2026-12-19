"""Temporary trees and synthetic recordings only."""
from dataclasses import replace
from datetime import datetime, timedelta
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import stat
from threading import get_ident
from types import SimpleNamespace

from nptdms import RootObject, TdmsWriter
import pytest

from lda.storage import experiment_export as export, export_targets
from lda.storage.export_sources import Layout, discover, inventory
from lda.storage.export_targets import MARKER, Location, Target, volumes
from lda.storage.file_manager import ExperimentManager
from lda.storage.media_index import register, relative


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(export_targets, "volumes", lambda: [tmp_path])


def drive(tmp_path, name="backup"):
    path = tmp_path / name
    path.mkdir()
    return Location.select(path, name)


def recording(tmp_path, name="样本", flat=False, media=None, link=None):
    em = ExperimentManager(tmp_path / "Experiment/课题", simulated=True)
    em.metadata["experiment"]["id"] = name
    if flat:
        em.folder_pattern = "{experiment}-P{pipette}"
    if media:
        em.set_media_root(str(media))
    em.save()
    index = em.media_index()
    image = index.parent / "Cell1/Pipette-01/photo.png"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"photo")
    register(index, "photo", image, name, 1, "Cell1")
    with TdmsWriter(em.folder() / "file.tdms") as writer:
        md = {"media": {"index": link or relative(index, em.folder())}}
        writer.write_segment([RootObject({"metadata_json": json.dumps(md)})])
    return Layout(em.data_root, index.parent.parent)


def test_nested_once_cross_volume_and_root(tmp_path):
    media = tmp_path / "Experiment/课题/样本/media"
    exp, = discover(recording(tmp_path, media=media))
    target = drive(tmp_path)
    assert exp.layout.preview(target.folder, exp.root, exp.name) == (target.folder / "样本", target.folder / "样本/media/样本")
    win = PureWindowsPath
    assert Layout(win("C:/D"), win("C:/M")).offsets() == (win("D"), win("M"))
    assert Layout(win("C:/D"), win("E:/M")).offsets() == (Path("D"), Path("M"))
    with pytest.raises(ValueError, match="distinct folder names"):
        Layout(win("C:/D"), win("E:/d")).offsets()


def test_midnight_multiple_and_report(tmp_path):
    layout = recording(tmp_path)
    recording(tmp_path, "B")
    before = datetime(2026, 12, 16, 23, 59, 59)
    after = before + timedelta(seconds=2)
    for exp in discover(layout):
        assert exp.report == "missing"
        report = exp.root / "Reports" / (exp.name + " Report.html")
        report.parent.mkdir(exist_ok=True)
        report.touch()
        for p in exp.sources():
            stamp = after if (exp.name == "B" and p.suffix == ".png") or (exp.name != "B" and p.suffix == ".tdms") else before
            os.utime(p, (stamp.timestamp(), stamp.timestamp()))
    assert all(e.today for e in discover(layout, after.date()))
    assert all(e.today for e in discover(layout, before.date()))
    assert not any(e.today for e in discover(layout, (after + timedelta(days=1)).date()))
    assert {e.name: e.report for e in discover(layout)} == {"B": "", "样本": "outdated"}


def test_drives_and_markers(tmp_path, monkeypatch):
    drives = [tmp_path / k for k in "EF"]
    for d in drives:
        d.mkdir()
    monkeypatch.setattr(export_targets, "volumes", lambda: drives)
    t = drive(drives[0])
    moved = drives[1] / "backup"
    t.folder.rename(moved)
    assert t.locate() == moved
    shutil.copytree(moved, t.folder)
    with pytest.raises(ValueError, match="Duplicate"):
        t.locate()
    (moved / MARKER).unlink()
    (t.folder / MARKER).write_text('{"id":"different"}')
    with pytest.raises(ValueError, match="Marker missing"):
        t.locate()
    shutil.rmtree(moved)
    shutil.rmtree(t.folder)
    with pytest.raises(ValueError, match="Not connected"):
        t.locate()
    assert not t.folder.exists()
    kernel = SimpleNamespace(GetLogicalDrives=lambda: 15, GetDriveTypeW=lambda p: [2, 3, 4, 5][ord(p[0])-65])
    assert [str(p)[0] for p in export_targets.windows_drives(kernel)] == ["A", "B"]


def test_nested_media_excludes_other_experiments(tmp_path):
    media = tmp_path / "Experiment/课题/样本/media"
    layout = recording(tmp_path, media=media)
    recording(tmp_path, "other", media=media)
    exp = next(e for e in discover(layout) if e.name == "样本")
    assert not any("other" in p.parts for p in exp.sources())
    data, photos = inventory(exp)
    assert exp.root not in data and media not in data and list(photos) == [exp.media]


@pytest.mark.parametrize("filename", ["experiment.json", "pipette.json"])


@pytest.mark.parametrize("bad", ["", "{", "null", "[]", "{}", '{"experiment": []}'])
def test_bad_metadata_skips_only_affected_folder(tmp_path, filename, bad):
    layout = recording(tmp_path)
    recording(tmp_path, "broken")
    folder = layout.data / "broken"
    (folder / filename).write_text(bad)
    warnings = []
    exp, = discover(layout, warnings=warnings)
    assert exp.name == "样本"
    assert len(warnings) == 1 and filename in warnings[0] and str(folder) in warnings[0]


def test_bad_nested_pipette_metadata(tmp_path):
    layout = recording(tmp_path)
    path = layout.data / "样本/Pipette-01"
    (path / "pipette.json").write_text("[]")
    warnings = []
    exp, = discover(layout, warnings=warnings)
    assert any("Invalid" in w and "pipette.json" in w for w in warnings)


@pytest.mark.parametrize("invalid", ["../outside", "/abs", r"C:\abs", r"\\server\share\data", r"..\outside"])
def test_unsafe_relative_paths(tmp_path, invalid):
    target = drive(tmp_path)
    with pytest.raises(ValueError, match="Invalid target path"):
        replace(target, relative=invalid).locate()


@pytest.mark.parametrize("tag,linked", [(0xA0000003, True), (0xA000000C, True),
                                          (0x9000001A, False), (0x80000013, False)])
def test_windows_reparse_tags(tmp_path, monkeypatch, tag, linked):
    exp, = discover(recording(tmp_path))
    target = drive(tmp_path)
    junction = target.folder / "课题/样本/Pipette-01"
    junction.mkdir(parents=True)
    original = os.lstat
    def lstat(path, *args, **kwargs):
        info = original(path, *args, **kwargs)
        if path == junction:
            return SimpleNamespace(st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT,
                                   st_reparse_tag=tag, st_mode=info.st_mode)
        return info
    monkeypatch.setattr(os, "lstat", lstat)
    data, _ = inventory(exp)
    if linked:
        with pytest.raises(ValueError, match="Linked path"):
            export._items(data, target.folder / "课题")
    else:
        assert export._items(data, target.folder / "课题")



def test_photo_only_and_missing_source_text(tmp_path):
    layout = Layout(tmp_path / "D", tmp_path / "M")
    index = layout.media / "Photo#1/media_index.sqlite"
    index.parent.mkdir(parents=True)
    image = index.parent / "photo.png"
    image.write_bytes(b"photo")
    register(index, "photo", image, "Photo#1", 1, "Cell1")
    exp, = discover(layout)
    assert exp.today and exp.name == "Photo#1"
    data, photos = inventory(exp)
    assert not data and list(photos) == [index.parent]
    shutil.rmtree(layout.media)
    with pytest.raises(ValueError, match="No source"):
        inventory(exp)


def test_mounted_volumes(tmp_path, monkeypatch):
    mac = tmp_path / "Volumes"
    disk = mac / "T7"
    disk.mkdir(parents=True)
    (mac / "alias").symlink_to(disk, target_is_directory=True)
    (mac / "file").touch()
    monkeypatch.setattr(export_targets, "sys", SimpleNamespace(platform="darwin"))
    assert list(volumes(mac_root=mac)) == [Path("/"), disk]
    info = tmp_path / "mountinfo"
    info.write_text("1 0 8:0 / /media/USB\\0403 rw - exfat /dev/sdb1 rw\n"
                    "2 0 0:1 / /proc rw - proc proc rw\n"
                    "3 0 0:2 / /share rw - nfs host:/x rw\n")
    monkeypatch.setattr(export_targets, "sys", SimpleNamespace(platform="linux"))
    assert list(volumes(mountinfo=info)) == [Path("/"), Path("/media/USB 3")]


def target(tmp_path, name):
    return Target(name, name, drive(tmp_path, name + "-data"), drive(tmp_path, name + "-photos"))


@pytest.mark.parametrize("flat", [True, False])
def test_reports_then_shell_in_target_order(tmp_path, monkeypatch, flat):
    exp, = discover(recording(tmp_path, flat=flat))
    a, b, missing = [target(tmp_path, s) for s in "ABC"]
    shutil.rmtree(missing.photos.path)
    calls = []
    def copy(items):
        assert (exp.root / "Reports/样本 Report.html").is_file()
        calls.append(items)
        return True
    monkeypatch.setattr(export.windows_copy, "copy_items", copy)
    plan = export.prepare([a, missing, b], [exp], calls.append)
    assert export.execute(plan) == "Copied to A, B. Skipped unavailable locations: C."
    assert calls == ["Updating report 1 / 1 …",
                     [(p, a.data.path) for p in (exp.root, *exp.siblings)], [(exp.media, a.photos.path)],
                     [(p, b.data.path) for p in (exp.root, *exp.siblings)], [(exp.media, b.photos.path)]]
    assert not list(tmp_path.rglob(".lda-export"))
    assert not missing.photos.path.exists()


def test_exclusions_and_old_names(tmp_path, monkeypatch):
    exp, = discover(recording(tmp_path))
    a = target(tmp_path, "A")
    old = a.data.path / exp.name / "P01-old"
    for name in ("P01-old", "Pipette-01", "P10-other", "Notes"):
        (old.parent / name).mkdir(parents=True)
    (a.data.path / "Other/P01-old").mkdir(parents=True)
    for name in (".lda-export", ".lda-export-target.json", "stale.lda-part", ".lda-report-temp"):
        (exp.root / name).touch()
    plan = export.prepare([a], [exp], lambda _: None)
    assert plan.old_names == [old]
    data, _ = plan.sources[0]
    assert exp.root not in data
    assert {p.name for p in data} == {"Pipette-01", "Reports", "experiment.json"}
    assert old.exists()


@pytest.fixture
def window(tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    layout = recording(tmp_path)
    ws = Workstation(default_profile(), data_root=layout.data, library_dir=tmp_path / "lib")
    ws.experiment.metadata["experiment"]["id"] = "样本"
    main = MainWindow(ws, QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    yield main
    main.close()
    app.processEvents()


def test_old_settings_and_review(tmp_path, window):
    from lda.ui.dialogs.settings_dialog import SettingsDialog
    from lda.ui.dialogs.export_targets import key, targets
    em = window.ws.experiment
    old = drive(tmp_path)
    row = dict(name="USB", relative=old.relative, volume=old.volume, id=old.id, checked=False)
    window.settings.setValue(key(em), json.dumps([row]))
    settings = SettingsDialog(window.ws, window.theme.name, window)
    editor = settings.exports
    editor.focus_target(old.id, None)
    assert settings.nav.currentItem().text() == "Export"
    assert not editor.review.isHidden()
    card, = editor.cards
    assert not card.name.isChecked()
    assert [f.text() for f in card.fields] == [str(old.folder / name) for name in ("课题", "课题-Media")]
    assert "样本" in card.example.text()
    editor.dismiss()
    editor.save()
    assert not (old.folder / "课题").exists()
    em.set_media_root(str(tmp_path / "another"))
    assert targets(window.settings, em)[0].photos.path == old.folder / "课题-Media"
    reopened = SettingsDialog(window.ws, window.theme.name, window).exports
    assert reopened.review.isHidden()


@pytest.mark.parametrize("outcome", ["cancel", "error", "success", "mac"])
def test_export_dialog(tmp_path, monkeypatch, window, outcome):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox
    from lda.ui.dialogs import export_dialog as ui
    from lda.ui.dialogs.export_targets import save_targets
    monkeypatch.setattr(ui, "WINDOWS", outcome != "mac")
    a, b = target(tmp_path, "A"), target(tmp_path, "B")
    shutil.rmtree(b.data.path)
    old = a.data.path / "样本/Pipette-01-old"
    old.mkdir(parents=True)
    save_targets(window.settings, window.ws.experiment, [a, b])
    events = []
    def copy(items):
        events.append(get_ident())
        if outcome == "error":
            raise OSError("shell")
        return outcome == "success"
    monkeypatch.setattr(export.windows_copy, "copy_items", copy)
    monkeypatch.setattr(QMessageBox, "information", lambda parent, title, text: events.append(text))
    dlg = ui.ExportDialog(window)
    def finish():
        dlg.future.result(timeout=10)
        dlg.poll()
    try:
        finish()
        item = dlg.experiments.item(0)
        assert "missing — will be created first" in item.text()
        item.setCheckState(Qt.Unchecked)
        assert dlg.targets.item(0).isHidden()
        assert dlg.targets.item(2).text() == "Tick at least one experiment above first."
        item.setCheckState(Qt.Checked)
        assert not dlg.targets.item(0).isHidden()
        assert "Not connected" in dlg.targets.item(1).text()
        if outcome == "mac":
            assert not dlg.start.isEnabled() and ui.WINDOWS_ONLY in dlg.status.text()
            return
        dlg.start.click()
        finish()
        assert all(not w.isEnabled() for w in (dlg.start, dlg.stop, dlg.reload, dlg.settings))
        finish()
        assert str(old) in events[0] and old.exists()
        assert len(events) == (3 if outcome == "success" else 2)
        assert get_ident() not in events
        assert "up to date" in item.text()
        dlg.poll()
        assert dlg.status.text() == ("Copied to A." if outcome == "success" else export.FAILED)
    finally:
        dlg.shutdown()


def test_new_paths_and_moved_drive(tmp_path, monkeypatch, window):
    from lda.ui.dialogs.settings_dialog import SettingsDialog
    from lda.ui.dialogs.export_targets import targets
    roots = [tmp_path / letter for letter in "EFG"]
    for root in roots:
        root.mkdir()
    monkeypatch.setattr(export_targets, "volumes", lambda: roots)
    settings = SettingsDialog(window.ws, window.theme.name, window)
    card = settings.exports._insert(None, "A")
    for field, path in zip(card.fields, [roots[0] / "Data", roots[1] / "Photos"]):
        path.mkdir()
        field.setText(str(path))
    settings.exports.save()
    (roots[0] / "Data").rename(roots[2] / "Data")
    saved, = targets(window.settings, window.ws.experiment)
    moved = saved.relocated()
    assert moved.data.path == roots[2] / "Data"
    assert moved.photos.path == roots[1] / "Photos"


def test_recheck_outdated_before_copy(tmp_path, monkeypatch):
    layout = recording(tmp_path, name="A")
    recording(tmp_path, name="B")
    a = target(tmp_path, "drive")
    calls = []
    export.prepare([a], discover(layout), calls.append)
    selected = discover(layout)
    assert all(not e.report for e in selected)
    report = selected[0].root / "Reports/A Report.html"
    os.utime(report, (1, 1))
    assert discover(layout)[0].report == "outdated"
    calls.clear()
    monkeypatch.setattr(export, "generate_report", lambda root, **kw: calls.append(root))
    monkeypatch.setattr(export.windows_copy, "copy_items", lambda items: calls.append(items) or True)
    export.execute(export.prepare([a], selected, calls.append))
    assert calls[:2] == ["Updating report 1 / 1 …", selected[0].root]
    assert calls[2:] == [[(src, dst)] for exp in selected for src, dst in
                         ((exp.root, a.data.path), (exp.media, a.photos.path))]


def test_unresolvable_legacy_layout_can_be_edited(tmp_path):
    old = drive(tmp_path)
    row = dict(name="USB", relative=old.relative, volume=old.volume, id=old.id)
    layout = Layout(PureWindowsPath("C:/Data"), PureWindowsPath("D:/Data"))
    backup = Target.load(row, layout)
    with pytest.raises(ValueError, match="distinct"):
        backup.relocated()


def test_unplug_after_prepare_skips_location(tmp_path, monkeypatch):
    exp, = discover(recording(tmp_path))
    a, b = target(tmp_path, "A"), target(tmp_path, "B")
    plan = export.prepare([a, b], [exp], lambda _: None)
    shutil.rmtree(a.data.path)
    calls = []
    monkeypatch.setattr(export.windows_copy, "copy_items", lambda items: calls.append(items) or True)
    assert export.execute(plan) == "Copied to B. Skipped unavailable locations: A."
    assert calls == [[(exp.root, b.data.path)], [(exp.media, b.photos.path)]]
