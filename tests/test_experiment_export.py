"""Temporary trees and synthetic recordings only."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
from threading import Event
import time
import tracemalloc
from types import SimpleNamespace

from nptdms import RootObject, TdmsFile, TdmsWriter
import pytest

from lda.storage import experiment_export as export, export_targets
from lda.storage.export_sources import Layout, discover, inventory
from lda.storage.export_targets import MARKER, Target
from lda.storage.file_manager import ExperimentManager
from lda.storage.media_index import register, relative


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(export_targets, "volumes", lambda: [tmp_path])


def drive(tmp_path, name="backup"):
    path = tmp_path / name
    path.mkdir()
    return Target.select(path, name)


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


def manifest(plan):
    return json.loads((plan.base / plan.latest).read_text())


def run(target, exp):
    plans = export.prepare([target], [exp], Event())
    assert not plans[0].error
    export.execute(plans, Event(), "Lee")
    return manifest(plans[0])


@pytest.mark.parametrize("flat", [True, False])
@pytest.mark.parametrize("custom", [True, False])
def test_mirror_and_increment(tmp_path, flat, custom, monkeypatch):
    media = tmp_path / "Experiment/Data-Media" if custom else None
    layout = recording(tmp_path, flat=flat, media=media)
    recording(tmp_path, "other", flat, media)
    exp = next(e for e in discover(layout) if e.name == "样本")
    target = drive(tmp_path)
    dest, photos = layout.preview(target.folder, exp.root, exp.name)
    assert dest == target.folder / "课题/样本"
    for name in (".lda-report-tmp", "stale.lda-part"):
        (exp.root / name).touch()
    report = exp.root / "Reports/样本 Report.html"
    report.parent.mkdir(exist_ok=True)
    report.write_bytes(b"original html")
    exp = next(e for e in discover(layout) if e.name == "样本")
    assert not exp.report and not inventory(exp)[1]
    monkeypatch.setattr(export, "BLOCK", 7)
    data = run(target, exp)
    assert data["status"] == "complete" and data["operator"] == "Lee"
    assert all(len(r["sha256"]) == 64 and r["result"] == "copied" for r in data["files"])
    assert not list(target.folder.rglob("*other*")) and not list(target.folder.rglob("*tmp"))
    assert not list(target.folder.rglob("*.lda-part"))
    assert (dest / "Reports" / report.name).read_bytes() == report.read_bytes()
    copy = next(target.folder.rglob("file.tdms"))
    with TdmsFile.open(copy) as f:
        index = json.loads(f.properties["metadata_json"])["media"]["index"]
    assert (copy.parent / index).samefile(photos / "media_index.sqlite")
    assert copy.read_bytes() == next(layout.data.rglob("*样本*/*tdms") if flat else exp.root.rglob("*.tdms")).read_bytes()
    extra = dest / "extra"
    extra.touch()
    report.write_bytes(b"updated")
    data = run(target, exp)
    assert [r["path"] for r in data["files"] if r["result"] == "copied"] == ["课题/样本/Reports/样本 Report.html"]
    copy.write_bytes(b"external edit")
    data = run(target, exp)
    assert data["status"] == "partial" and any(r["result"] == "conflict" for r in data["files"])
    assert copy.read_bytes() == b"external edit" and extra.exists()


def test_nested_once_cross_volume_and_root(tmp_path):
    media = tmp_path / "Experiment/课题/样本/media"
    exp, = discover(recording(tmp_path, media=media))
    target = drive(tmp_path)
    assert exp.layout.preview(target.folder, exp.root, exp.name) == (target.folder / "样本", target.folder / "样本/media/样本")
    assert len([r for r in run(target, exp)["files"] if r["path"].endswith(".png")]) == 1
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


def test_external_references_are_only_warnings(tmp_path):
    old = tmp_path / "old/样本"
    exp, = discover(recording(tmp_path, link=str(old / "media_index.sqlite")))
    register(exp.media / "media_index.sqlite", "photo", old / "gone.jpg", exp.name, 1, "Cell1")
    files, warnings = inventory(exp)
    assert not old.exists() and all(not p.is_relative_to(old) for p in files.values())
    assert any("Temporarily set Media folder to " + str(old.parent) in w for w in warnings)
    assert any(str(old) in w and "will not be exported" in w for w in warnings)
    assert run(drive(tmp_path), exp)["warnings"] == warnings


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


def test_space_guard_and_redirect(tmp_path, monkeypatch):
    exp, = discover(recording(tmp_path))
    t = drive(tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
    plan, = export.prepare([t], [exp], Event())
    assert "Insufficient space" in plan.error and "Free" in plan.error
    assert "skipped" in export.execute([plan], Event())[0]
    assert list(t.folder.iterdir()) == [t.folder / MARKER]
    (t.folder / "课题").symlink_to(exp.layout.data, target_is_directory=True)
    plan, = export.prepare([t], [exp], Event())
    assert "overlap" in plan.error or "Linked" in plan.error


def test_recheck_after_preview(tmp_path):
    exp, = discover(recording(tmp_path))
    target = drive(tmp_path)
    plans = export.prepare([target], [exp], Event())
    (target.folder / MARKER).unlink()
    assert "failed" in export.execute(plans, Event())[0]
    assert not list(target.folder.iterdir())


def test_two_targets_reuse_hash_and_skip_absent(tmp_path, monkeypatch):
    exp, = discover(recording(tmp_path))
    a, b, c = [drive(tmp_path, k) for k in "abc"]
    shutil.rmtree(b.folder)
    stream, digests = export._stream, []
    def count(src, cancel, out=None, cached=None, progress=None):
        if out and not cached:
            digests.append(src)
        return stream(src, cancel, out, cached, progress)
    monkeypatch.setattr(export, "_stream", count)
    plans = export.prepare([a, b, c], [exp], Event())
    first, second, third = export.execute(plans, Event())
    assert "complete" in first and "Not connected" in second and "complete" in third
    assert len(digests) == len(set(digests)) == len(plans[0].entries)
    assert not b.folder.exists()


@pytest.mark.parametrize("mode", ["unplug", "cancel", "source", "corrupt"])
def test_interrupted_copy(tmp_path, monkeypatch, mode):
    exp, = discover(recording(tmp_path))
    a, b = drive(tmp_path), drive(tmp_path, "second")
    plans = export.prepare([a, b], [exp], Event())
    stream, cancel = export._stream, Event()
    current = plans[0].entries[1]
    def interrupt(src, *args, **kwargs):
        result = stream(src, *args, **kwargs)
        if src == current.src:
            monkeypatch.setattr(export, "_stream", stream)
            if mode == "unplug":
                raise OSError("drive removed")
            if mode == "cancel":
                cancel.set()
            if mode == "source":
                src.write_bytes(b"new")
            if mode == "corrupt":
                return result[0], "wrong"
        return result
    monkeypatch.setattr(export, "_stream", interrupt)
    first, second = export.execute(plans, cancel)
    assert manifest(plans[0])["status"] == ("cancelled" if mode == "cancel" else "partial")
    assert not (a.folder / current.rel).exists()
    if mode == "source":
        assert "1 changed" in first
    else:
        assert list(a.folder.rglob("*.lda-part"))
    if mode in ("unplug", "corrupt"):
        assert "complete" in second
    data = run(a, exp)
    assert data["status"] == "complete" and not list(a.folder.rglob("*.lda-part"))
    assert data["files"][0]["result"] == "unchanged"


@pytest.mark.slow
def test_sparse_2gb(tmp_path):
    exp, = discover(recording(tmp_path))
    path = exp.root / "large.bin"
    with path.open("wb") as f:
        f.truncate(2 * 1024**3)
    tracemalloc.start()
    try:
        start = time.monotonic()
        assert run(drive(tmp_path), exp)["status"] == "complete"
        peak = tracemalloc.get_traced_memory()[1]
        print(f"2 GiB in {time.monotonic()-start:.2f}s, peak Python allocations {peak/2**20:.1f} MiB")
        assert peak < 6 * export.BLOCK
    finally:
        tracemalloc.stop()


def test_export_dialog(tmp_path, monkeypatch):
    from concurrent.futures import Future
    from PySide6.QtCore import QSettings, QTimer, Qt
    from PySide6.QtWidgets import QApplication
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.ui.dialogs import export_dialog
    from lda.ui.dialogs.settings_dialog import SettingsDialog
    from lda.ui.dialogs.export_targets import targets
    from lda.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    layout = recording(tmp_path)
    recording(tmp_path, "B")
    ws = Workstation(default_profile(), data_root=layout.data, library_dir=tmp_path / "lib")
    ws.experiment.metadata["experiment"]["id"] = "样本"
    main = MainWindow(ws, QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    a, b = drive(tmp_path), drive(tmp_path, "second")
    settings = SettingsDialog(ws, main.theme.name, main)
    editor = settings.exports
    assert not editor.rows
    editor.rows = [a, b]
    editor.refresh()
    dest, media = layout.preview(a.folder, layout.data / "样本", "样本")
    assert all(str(p) in editor.list.item(0).text() for p in (dest, media))
    editor.list.item(0).setCheckState(Qt.Unchecked)
    editor.save()
    assert not targets(main.settings, ws.experiment)[0].checked
    assert not targets(main.settings, SimpleNamespace(simulated=False))
    shutil.rmtree(b.folder)
    main.export_button.click()
    dialog = main.export_dialog

    def wait_for(condition):
        deadline = time.monotonic() + 10
        while not condition() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        assert condition(), dialog.results.toPlainText()

    try:
        wait_for(lambda: dialog.future is None)
        assert len(export_dialog._checked(dialog.experiments)) == 2
        assert "Report missing" in dialog.experiments.item(0).text()
        assert "Not connected" in dialog.targets.item(1).text()
        assert export_dialog._checked(dialog.targets) == [b]
        dialog.start.click()
        wait_for(lambda: dialog.future is None)
        assert not dialog.start.isEnabled() and "reselect" in dialog.results.toPlainText()
        selected = []
        def inspect(dlg):
            selected.append((dlg.nav.currentRow(), dlg.exports.list.currentRow()))
            return False
        monkeypatch.setattr(SettingsDialog, "exec", inspect)
        dialog.settings.click()
        assert selected == [(1, 1)]
        dialog.targets.item(0).setCheckState(Qt.Checked)
        for obj, attr, state, expected in (
                (ws, "monitoring", True, "Monitoring"), (main, "report_future", Future(), "report"),
                (main.microscope, "movie", object(), "video"), (main.microscope, "finishing", [1], "video"),
                (ws, "recording", SimpleNamespace(active=True, idle=True), "TDMS"),
                (ws, "recording", SimpleNamespace(active=False, idle=False), "TDMS")):
            with monkeypatch.context() as patch:
                patch.setattr(obj, attr, state)
                dialog.poll()
                assert not dialog.start.isEnabled() and expected in dialog.status.text()
                dialog._start()
                assert not dialog.future
                main._update_export_controls()
                assert not main.export_button.isEnabled()
        main._update_ui()
        dialog.poll()
        assert main.export_button.isEnabled() and dialog.start.isEnabled()
        dialog.generate.click()
        wait_for(lambda: dialog.future is None)
        assert "Report missing" not in dialog.experiments.item(0).text()
        dialog.start.click()
        wait_for(lambda: dialog.future is None)
        assert "Continue" in dialog.start.text()
        release, entered = Event(), Event()
        def delayed(*args):
            entered.set()
            assert release.wait(5)
            return export.execute(*args)
        monkeypatch.setattr(export_dialog, "execute", delayed)
        dialog.start.click()
        assert entered.wait(1)
        main.toggle_monitoring(True)
        assert not ws.monitoring
        QTimer.singleShot(1, release.set)
        wait_for(lambda: dialog.future is None)
        result = dialog.results.toPlainText()
        assert result.count("complete") == result.count("skipped") == 2, result
        assert (dest / "experiment.json").exists() and (media / "media_index.sqlite").exists()
    finally:
        dialog.shutdown()
        main.close()
        app.processEvents()


def test_lost_latest_and_foreign_parts(tmp_path, monkeypatch):
    exp, = discover(recording(tmp_path))
    target = drive(tmp_path)
    run(target, exp)
    src = exp.root / "experiment.json"
    src.write_text('{"experiment":{"id":"样本","notes":"changed"}}')
    with monkeypatch.context() as patch:
        def lost(*args):
            raise OSError("volume removed")
        patch.setattr(export, "_save", lost)
        plans = export.prepare([target], [exp], Event())
        assert "Cannot save manifest" in export.execute(plans, Event())[0]
    assert run(target, exp)["status"] == "complete"
    part = target.folder / "课题/样本/experiment.json.lda-part"
    part.write_bytes(b"unrelated")
    assert run(target, exp)["status"] == "partial" and part.read_bytes() == b"unrelated"


def test_changed_after_preflight(tmp_path):
    exp, = discover(recording(tmp_path))
    target = drive(tmp_path)
    plans = export.prepare([target], [exp], Event())
    dst = target.folder / plans[0].entries[0].rel
    dst.parent.mkdir(parents=True)
    dst.write_bytes(b"new on drive")
    assert "1 conflicts" in export.execute(plans, Event())[0]
    assert dst.read_bytes() == b"new on drive"


def test_nested_media_excludes_other_experiments(tmp_path):
    media = tmp_path / "Experiment/课题/样本/media"
    layout = recording(tmp_path, media=media)
    recording(tmp_path, "other", media=media)
    exp = next(e for e in discover(layout) if e.name == "样本")
    assert not any("other" in p.parts for p in exp.sources())
    assert not any("other" in r["path"] for r in run(drive(tmp_path), exp)["files"])


def test_space_rechecked_after_prompt(tmp_path, monkeypatch):
    exp, = discover(recording(tmp_path))
    target = drive(tmp_path)
    plans = export.prepare([target], [exp], Event())
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
    assert "Insufficient space" in export.execute(plans, Event())[0]
    assert list(target.folder.iterdir()) == [target.folder / MARKER]
