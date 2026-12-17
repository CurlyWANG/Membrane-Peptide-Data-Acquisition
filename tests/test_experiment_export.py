"""Temporary trees and synthetic recordings only."""
from dataclasses import replace
from datetime import datetime, timedelta
import errno
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import stat
from threading import Event
import time
import tracemalloc
from types import SimpleNamespace

from nptdms import RootObject, TdmsFile, TdmsWriter
import pytest

from lda.storage import experiment_export as export, export_targets
from lda.storage.export_sources import Layout, discover, inventory
from lda.storage.export_targets import MARKER, Target, volumes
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
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QLabel, QPushButton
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
    with monkeypatch.context() as patch:
        names = iter(["one", "two"])
        folders = iter([a.folder, b.folder])
        patch.setattr(QInputDialog, "getText", lambda *args, **kw: (next(names), True))
        patch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(next(folders)))
        editor.add()
        assert editor.rows == [replace(a, name="one")]
        editor.rename()
        assert editor.rows == [replace(a, name="two")]
        editor.browse()
        assert editor.rows == [replace(b, name="two")]
        editor.remove()
        assert not editor.rows and not editor.original_ids and (b.folder / MARKER).exists()
    editor.rows = [a, b]
    editor.original_ids = [a.id, b.id]
    editor.refresh()
    dest, media = layout.preview(a.folder, layout.data / "样本", "样本")
    assert all(str(p) in editor.list.item(0).text() for p in (dest, media))
    editor.list.item(0).setCheckState(Qt.Unchecked)
    editor.save()
    assert not targets(main.settings, ws.experiment)[0].checked
    assert not targets(main.settings, SimpleNamespace(simulated=False))
    shutil.rmtree(b.folder)
    bad = layout.data / "broken"
    bad.mkdir()
    (bad / "experiment.json").write_text("[]")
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
        assert "Skipped" in dialog.results.toPlainText() and "broken" in dialog.results.toPlainText()
        assert len(export_dialog._checked(dialog.experiments)) == 2
        assert "Report missing" in dialog.experiments.item(0).text()
        assert "Not connected" in dialog.targets.item(1).text()
        assert export_dialog._checked(dialog.targets) == [b]
        dialog.start.click()
        wait_for(lambda: dialog.future is None)
        assert not dialog.start.isEnabled()
        assert "reselect" in dialog.issues.widget().findChild(QLabel).text()
        selected = []
        def inspect(dlg):
            selected.append((dlg.nav.currentRow(), dlg.exports.list.currentRow()))
            return False
        monkeypatch.setattr(SettingsDialog, "exec", inspect)
        dialog.settings.click()
        assert selected == [(1, 1)]
        dialog.targets.item(0).setCheckState(Qt.Checked)
        dialog.start.click()
        wait_for(lambda: dialog.future is None)
        buttons = dialog.issues.widget().findChildren(QPushButton)
        assert len(buttons) == 2
        for button in buttons:
            button.click()
        assert selected[-2:] == [(1, 0), (1, 1)]
        new = tmp_path / "replacement"
        new.mkdir()
        with monkeypatch.context() as patch:
            def reselect(dlg):
                dlg.exports.browse()
                dlg._accept()
                return True
            patch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(new))
            patch.setattr(SettingsDialog, "exec", reselect)
            buttons[1].click()
            wait_for(lambda: dialog.future is None)
        current = export_dialog._checked(dialog.targets)
        assert current[0] == replace(a, checked=False) and current[1].id != b.id and current[1].folder == new
        shutil.rmtree(new)
        for obj, attr, state, expected in (
                (ws, "monitoring", True, "Monitoring"), (main, "report_future", Future(), "report"),
                (main.microscope, "photo_job", object(), "photo"),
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


def test_twice_interrupted_before_save(tmp_path, monkeypatch):
    exp, = discover(recording(tmp_path))
    target = drive(tmp_path)
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError("unplugged before manifest")
        patch.setattr(export, "_save", fail)
        for action in ("copy", "unchanged"):
            plans = export.prepare([target], [exp], Event())
            assert all(e.action == action for e in plans[0].entries)
            assert "Cannot save manifest" in export.execute(plans, Event())[0]
            pending = (target.folder / plans[0].latest).with_name("pending.json")
            assert set(json.loads(pending.read_text())) == {e.rel.as_posix() for e in plans[0].entries}
    data = run(target, exp)
    assert data["status"] == "complete" and not pending.exists()
    assert all(r["result"] == "unchanged" for r in data["files"])


def test_adopt_manual_copy_clock_shift_and_reinsert(tmp_path, monkeypatch):
    exp, = discover(recording(tmp_path))
    target = drive(tmp_path)
    files, _ = inventory(exp)
    for rel, src in files.items():
        dst = target.folder / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    stream = export._stream
    reads = set()
    def count(path, *args, **kwargs):
        if path.is_relative_to(target.folder):
            reads.add(path.relative_to(target.folder))
        return stream(path, *args, **kwargs)
    monkeypatch.setattr(export, "_stream", count)
    for phase in ("manual", "shift", "incremental", "reinsert"):
        if phase == "shift":
            for rel in files:
                path = target.folder / rel
                shifted = path.stat().st_mtime_ns + 3600 * 10**9
                os.utime(path, ns=(shifted, shifted))
        if phase == "reinsert":
            latest = next(target.folder.rglob("latest.json"))
            latest.rename(latest.with_name("prior.json"))
        reads.clear()
        before = {rel: export._stamp(target.folder / rel) for rel in files}
        data = run(target, exp)
        assert data["status"] == "complete"
        assert reads == (set() if phase == "incremental" else set(files))
        assert all(r["result"] == "unchanged" for r in data["files"])
        for rel, stamp in before.items():
            assert export._stamp(target.folder / rel) == stamp
            assert data["verified"][rel.as_posix()][:2] == list(stamp)


def test_all_different_same_size_files_are_conflicts(tmp_path):
    exp, = discover(recording(tmp_path))
    target = drive(tmp_path)
    files, _ = inventory(exp)
    for rel, src in files.items():
        dst = target.folder / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"X" * src.stat().st_size)
    data = run(target, exp)
    assert data["status"] == "partial" and not data["verified"]
    assert all(r["result"] == "conflict" for r in data["files"])
    assert all((target.folder / rel).read_bytes() == b"X" * src.stat().st_size for rel, src in files.items())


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
    target = drive(tmp_path)
    data = run(target, exp)
    assert data["status"] == "complete" and not data["skipped_folders"]
    assert any("pipette.json" in w for w in data["warnings"])
    for name in ("file.tdms", "pipette.json"):
        copy = target.folder / "课题/样本/Pipette-01" / name
        assert copy.read_bytes() == (path / name).read_bytes()


def test_bad_flat_pipette_is_reported_as_partial(tmp_path):
    layout = recording(tmp_path, flat=True)
    broken = layout.data / "样本-P1"
    (broken / "pipette.json").write_text("[]")
    warnings = []
    exp, = discover(layout, warnings=warnings)
    assert any("Skipped" in w and broken.name in w for w in warnings)
    target = drive(tmp_path)
    data = run(target, exp)
    assert data["status"] == "partial"
    assert data["skipped_folders"] == [broken.name]
    assert any(broken.name in w for w in data["warnings"])
    assert not (target.folder / "课题" / broken.name).exists()
    assert (target.folder / "课题/样本/experiment.json").exists()


@pytest.mark.parametrize("mode", ["vanished", "locked", "read", "preflight"])
def test_bad_source_does_not_stop_experiment(tmp_path, monkeypatch, mode):
    exp, = discover(recording(tmp_path))
    target = drive(tmp_path)
    src = next(exp.sources())
    real_open = Path.open
    def open_file(path, *args, **kw):
        if path == src:
            if mode == "read":
                from contextlib import nullcontext
                def fail_read(size):
                    raise OSError("cannot read source")
                return nullcontext(SimpleNamespace(read=fail_read))
            raise PermissionError("locked source")
        return real_open(path, *args, **kw)
    if mode == "preflight":
        run(target, exp)
        monkeypatch.setattr(Path, "open", open_file)
    plans = export.prepare([target], [exp], Event())
    assert not plans[0].error
    if mode == "vanished":
        src.unlink()
    else:
        monkeypatch.setattr(Path, "open", open_file)
    export.execute(plans, Event())
    data = manifest(plans[0])
    assert data["status"] == "partial"
    assert data["files"][0]["result"] == "failed"
    assert len(data["files"]) == data["planned_files"] > 1
    assert all(row["result"] in ("copied", "unchanged") for row in data["files"][1:])


def test_destination_failure_stops_drive_only(tmp_path, monkeypatch):
    layout = recording(tmp_path)
    recording(tmp_path, "other")
    a, b = drive(tmp_path), drive(tmp_path, "B")
    plans = export.prepare([a, b], discover(layout), Event())
    real_open = Path.open
    def open_file(path, *args, **kw):
        if path.is_relative_to(a.folder) and path.name.endswith(".tdms.lda-part"):
            raise OSError("disk full")
        return real_open(path, *args, **kw)
    monkeypatch.setattr(Path, "open", open_file)
    result = export.execute(plans, Event())
    assert "disk full" in result[0] and "skipped" in result[1]
    assert not (a.folder / plans[1].latest).exists()
    assert all("complete" in line for line in result[2:])


def test_late_cancel_keeps_complete(tmp_path, monkeypatch):
    exp, = discover(recording(tmp_path))
    plans = export.prepare([drive(tmp_path)], [exp], Event())
    transfer, cancel = export._transfer, Event()
    def late(plan, entry, *args):
        result = transfer(plan, entry, *args)
        if entry is plan.entries[-1]:
            cancel.set()
        return result
    monkeypatch.setattr(export, "_transfer", late)
    assert "complete" in export.execute(plans, cancel)[0]
    assert manifest(plans[0])["status"] == "complete"


@pytest.mark.parametrize("invalid", ["../outside", "/abs", r"C:\abs", r"\\server\share\data", r"..\outside"])
def test_unsafe_relative_paths(tmp_path, invalid):
    target = drive(tmp_path)
    with pytest.raises(ValueError, match="Invalid target path"):
        replace(target, relative=invalid).locate()
    with pytest.raises(ValueError, match="Unsafe export path"):
        export._destination(target.folder, Path(invalid), create=True)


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
    plan, = export.prepare([target], [exp], Event())
    if linked:
        assert "Linked path" in plan.error
        assert "skipped" in export.execute([plan], Event())[0]
        assert not list(junction.iterdir())
    else:
        assert "complete" in export.execute([plan], Event())[0]
        assert (junction / "file.tdms").is_file()


def test_photo_only_and_missing_source_text(tmp_path):
    layout = Layout(tmp_path / "D", tmp_path / "M")
    index = layout.media / "Photo#1/media_index.sqlite"
    index.parent.mkdir(parents=True)
    image = index.parent / "photo.png"
    image.write_bytes(b"photo")
    register(index, "photo", image, "Photo#1", 1, "Cell1")
    exp, = discover(layout)
    assert exp.today and exp.name == "Photo#1"
    target = drive(tmp_path)
    data = run(target, exp)
    assert data["status"] == "complete" and len(data["files"]) == 2
    assert (target.folder / "M/Photo#1/photo.png").read_bytes() == b"photo"
    shutil.rmtree(layout.media)
    plan, = export.prepare([target], [exp], Event())
    assert plan.error == "No source files found. Check the data folder in Settings."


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


def test_pending_keeps_cancelled_update_while_source_locked(tmp_path, monkeypatch):
    exp, = discover(recording(tmp_path))
    target = drive(tmp_path)
    src = exp.root / "experiment.json"
    rel = "课题/样本/experiment.json"
    old = run(target, exp)["verified"][rel]
    src.write_bytes(src.read_bytes() + b"  ")
    cancel = Event()
    plans = export.prepare([target], [exp], cancel)
    pending = (target.folder / plans[0].latest).with_name("pending.json")
    part = target.folder / (rel + ".lda-part")

    def stop_during_update(percent, label):
        if percent and label.endswith(rel):
            cancel.set()
    export.execute(plans, cancel, progress=stop_during_update)
    assert manifest(plans[0])["status"] == "cancelled"
    assert part.exists() and json.loads(pending.read_text()) == [rel]
    original = Path.open
    def locked(path, *args, **kwargs):
        if path == src:
            raise PermissionError("locked")
        return original(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", locked)
        data = run(target, exp)
    assert data["status"] == "partial" and data["verified"][rel] == old
    assert part.exists() and json.loads(pending.read_text()) == [rel]
    assert run(target, exp)["status"] == "complete"
    assert (target.folder / rel).read_bytes() == src.read_bytes()
    assert not pending.exists() and not part.exists()


@pytest.mark.parametrize("external", [True, False])
def test_shifted_timestamp_then_source_grows(tmp_path, external):
    exp, = discover(recording(tmp_path))
    target = drive(tmp_path)
    run(target, exp)
    src = exp.root / "experiment.json"
    dst = target.folder / "课题/样本/experiment.json"
    src.write_bytes(src.read_bytes() + b"\n")
    if external:
        dst.write_bytes(b"X" * dst.stat().st_size)
    before = dst.read_bytes()
    shifted = dst.stat().st_mtime_ns + 3600 * 10**9
    os.utime(dst, ns=(shifted, shifted))
    data = run(target, exp)
    row = next(r for r in data["files"] if r["path"].endswith("experiment.json"))
    if external:
        assert data["status"] == "partial" and row["result"] == "conflict"
        assert dst.read_bytes() == before
    else:
        assert data["status"] == "complete" and row["result"] == "copied"
        assert dst.read_bytes() == src.read_bytes()


@pytest.mark.parametrize("phase", ["prepare", "execute"])
@pytest.mark.parametrize("problem", ["file", "windows", "posix"])
def test_path_failure_keeps_rest_of_drive(tmp_path, monkeypatch, phase, problem):
    layout = recording(tmp_path, "A")
    recording(tmp_path, "B")
    a, b = discover(layout)
    target = drive(tmp_path)
    folder = target.folder / "课题/A/Pipette-01"
    def obstruct():
        if problem == "file":
            folder.parent.mkdir(parents=True, exist_ok=True)
            folder.write_bytes(b"keep me")
        else:
            original = os.lstat
            def fail(path, *args, **kwargs):
                if path == folder / "file.tdms":
                    if problem == "posix":
                        raise OSError(errno.ENAMETOOLONG, "long path")
                    exc = OSError("long path")
                    exc.winerror = 206
                    raise exc
                return original(path, *args, **kwargs)
            monkeypatch.setattr(os, "lstat", fail)
    if phase == "prepare":
        obstruct()
    plans = export.prepare([target], [a, b], Event())
    assert all(not p.error for p in plans)
    if phase == "execute":
        obstruct()
    result = export.execute(plans, Event())
    assert "partial" in result[0] and "complete" in result[1]
    data = manifest(plans[0])
    assert len(data["files"]) == data["planned_files"]
    failed = next(r for r in data["files"] if r["path"].endswith("file.tdms"))
    assert failed["result"] == "failed" and failed["error"]
    assert (target.folder / "课题/A/experiment.json").is_file()
    assert (target.folder / "课题/B/Pipette-01/file.tdms").is_file()
    if problem == "file":
        assert folder.read_bytes() == b"keep me"


def test_target_readback_failure_blocks_affected_drive(tmp_path, monkeypatch):
    layout = recording(tmp_path, "A")
    recording(tmp_path, "B")
    recording(tmp_path, "C")
    experiments = discover(layout)
    targets = [drive(tmp_path), drive(tmp_path, "second")]
    path = targets[0].folder / "课题/B/experiment.json"
    path.parent.mkdir(parents=True)
    shutil.copyfile(layout.data / "B/experiment.json", path)
    original = export._stream
    def unreadable(src, *args, **kwargs):
        if src == path:
            raise OSError("read-back error")
        return original(src, *args, **kwargs)
    monkeypatch.setattr(export, "_stream", unreadable)
    plans = export.prepare(targets, experiments, Event())
    results = export.execute(plans, Event())
    assert all("skipped" in s and "read-back error" in s for s in results[:3])
    assert not list(targets[0].folder.rglob("latest.json"))
    assert all("complete" in s for s in results[3:])
