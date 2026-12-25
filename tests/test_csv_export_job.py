"""CSV export: one formatter, byte-identical to the format of 4.2.0-alpha.21."""
import ctypes
import io
import json
import os
import re
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from lda.storage import csv_export
from lda.storage.csv_export import CsvExportJob
from lda.storage.tdms_reader import ExportCancelled, RecordingFile
from tests.test_data_browser import open_window, wait      # noqa: F401 (open_window is a fixture)
from tests.test_data_viewer_quick import show, viewer     # noqa: F401 (fixtures)
from tools.dev.data_page_samples import write_recording


def alpha21_csv(rec, path, refs, start, end, chunk=500_000):
    """The alpha.21 export loop, kept verbatim as the reference for the file format."""
    end = min([end] + [r.length for r in refs])
    formats = ["%.15g"] + ["%.9g"] * len(refs)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("time_s," + ",".join(f"{r.name} ({r.unit})" for r in refs) + "\n")
        for s in range(start, end, chunk):
            e = min(end, s + chunk)
            cols = [rec.session_samples(s, e) / rec.rate] + [rec.read(r, s, e) for r in refs]
            np.savetxt(fh, np.column_stack(cols), delimiter=",", fmt=formats)


def make(tmp_path, kind="plain", count=2500):
    extra = {}
    if kind == "gap":
        extra = dict(start_sample=10_000_000, end_sample=10_000_000 + count + 300,
                     gaps_json=json.dumps([[10_000_700, 300]]))
    elif kind == "calibration":
        extra = dict(calibration_json=json.dumps([[None, {"Current": [1000., 0.]}], [1200, {"Current": [500., 2.]}]]))
    rng = np.random.default_rng(3)
    return write_recording(tmp_path / f"{kind}.tdms", np.repeat([0., 50.], count // 2),
                           rng.normal(0, 123.456, count), **extra)


@pytest.mark.parametrize("kind", ["plain", "gap", "calibration"])
@pytest.mark.parametrize(("start", "end"), [(0, 2500), (0, 9999), (311, 1777), (699, 1201), (40, 40)])
def test_bytes_identical_to_export_csv(tmp_path, kind, start, end):
    old, new = tmp_path / "old.csv", tmp_path / "new.csv"
    with RecordingFile(make(tmp_path, kind)) as rec:
        alpha21_csv(rec, old, rec.channels, start, end)
        rows = rec.export_csv(new, rec.channels, start, end)
        assert new.read_bytes() == old.read_bytes()
        assert rows == len(old.read_bytes().splitlines()) - 1
        for chunk in (1, 97, 700, 500_000):
            with open(new, "w", encoding="utf-8", newline="") as fh:
                assert rec.write_csv(fh, rec.channels, start, end, chunk=chunk) == rows
            assert new.read_bytes() == old.read_bytes(), f"chunk {chunk}"


def test_write_csv_reports_progress_and_stops_between_chunks(tmp_path):
    seen = []
    with RecordingFile(make(tmp_path)) as rec:
        rec.write_csv(io.StringIO(), rec.channels, 0, 2500, chunk=1000, progress=lambda *a: seen.append(a))
        assert seen == [(1000, 2500), (2000, 2500), (2500, 2500)]
        seen.clear()
        with pytest.raises(ExportCancelled):
            rec.write_csv(io.StringIO(), rec.channels, 0, 2500, chunk=1000,
                          should_stop=lambda: bool(seen), progress=lambda *a: seen.append(a))
    assert seen == [(1000, 2500)]


def job(tmp_path, target="out.csv", start=0, end=2500, **kw):
    source = make(tmp_path)
    with RecordingFile(source) as rec:
        refs = rec.channels
    return CsvExportJob(source, tmp_path / target, refs, start, end, **kw)


def leftovers(folder):
    return [p.name for p in folder.iterdir() if p.suffix in (".part", ".csv")]


@pytest.fixture
def small_chunks(monkeypatch):
    monkeypatch.setattr(csv_export, "CHUNK_ROWS", 500)


def stop_after(work, monkeypatch, action):
    """Call `action` once the first chunk is in the temporary file."""
    progress = work._progress

    def report(rows, total):
        progress(rows, total)
        action()
    monkeypatch.setattr(work, "_progress", report)


def test_time_column_has_15_digits(tmp_path):
    """Time has to stay exact to one sample late in a long session."""
    work = job(tmp_path)
    source = make(tmp_path, "gap")
    work.source = source
    work.run()
    rows = work.target.read_text().splitlines()
    with RecordingFile(source) as rec:
        times = rec.session_samples(0, 2500) / rec.rate
    assert [float(row.split(",")[0]) for row in rows[1:]] == [float("%.15g" % t) for t in times]
    assert float(rows[2].split(",")[0]) - float(rows[1].split(",")[0]) == pytest.approx(times[1] - times[0], rel=1e-6)


def test_job_output_is_identical_to_alpha21(tmp_path, small_chunks):
    work = job(tmp_path, start=311, end=1777, acquiring=lambda: True)
    assert work.run() == 1466
    with RecordingFile(work.source) as rec:
        alpha21_csv(rec, tmp_path / "old.csv", rec.channels, 311, 1777)
    assert work.target.read_bytes() == (tmp_path / "old.csv").read_bytes()


def test_writes_temp_then_renames(tmp_path, monkeypatch):
    work, seen = job(tmp_path), []
    replace = os.replace

    def check(part, target):
        assert re.fullmatch(r"out\.csv\.[0-9a-f]{8}\.part", part.name) and part.parent == target.parent
        assert not target.exists() and len(part.read_text().splitlines()) == 2501
        seen.append(part)
        replace(part, target)
    monkeypatch.setattr(csv_export.os, "replace", check)
    assert work.run() == 2500
    assert seen and leftovers(tmp_path) == ["out.csv"]


def test_cancel_leaves_no_csv_and_no_temp(tmp_path, monkeypatch, small_chunks):
    work = job(tmp_path)

    def cancel():
        assert len(leftovers(tmp_path)) == 1
        work.cancel()
    stop_after(work, monkeypatch, cancel)
    with pytest.raises(ExportCancelled):
        work.run()
    assert work.fraction == .2 and leftovers(tmp_path) == []


def test_cancel_in_the_last_chunk_still_cancels(tmp_path, monkeypatch):
    work = job(tmp_path)
    stop_after(work, monkeypatch, work.cancel)
    with pytest.raises(ExportCancelled):
        work.run()
    assert leftovers(tmp_path) == []


def disk_full():
    raise OSError(28, "No space left on device")


def test_error_leaves_no_csv_and_no_temp(tmp_path, monkeypatch, small_chunks):
    work = job(tmp_path)
    stop_after(work, monkeypatch, disk_full)
    with pytest.raises(OSError, match="No space left"):
        work.run()
    assert leftovers(tmp_path) == []


@pytest.mark.parametrize("fail", [False, True])
def test_existing_file_untouched_on_cancel_and_error(tmp_path, monkeypatch, small_chunks, fail):
    work = job(tmp_path)
    work.target.write_text("mine")
    stop_after(work, monkeypatch, disk_full if fail else work.cancel)
    with pytest.raises(OSError if fail else ExportCancelled):
        work.run()
    assert work.target.read_text() == "mine" and leftovers(tmp_path) == ["out.csv"]


def test_existing_file_replaced_only_on_success(tmp_path, monkeypatch, small_chunks):
    work = job(tmp_path)
    work.target.write_text("mine")
    stop_after(work, monkeypatch, lambda: work.target.read_text() == "mine" or pytest.fail("target touched early"))
    work.run()
    assert work.target.read_text().startswith("time_s,") and leftovers(tmp_path) == ["out.csv"]


def test_replace_failure_reports_and_keeps_old_file(tmp_path, monkeypatch):
    work = job(tmp_path)
    work.target.write_text("mine")

    def busy(*_):
        raise PermissionError(13, "Access is denied")
    monkeypatch.setattr(csv_export.os, "replace", busy)
    with pytest.raises(OSError, match="Close the file in other programs and export again"):
        work.run()
    assert work.target.read_text() == "mine" and leftovers(tmp_path) == ["out.csv"]


def test_the_recording_cannot_be_the_target(tmp_path):
    work = job(tmp_path, target="plain.tdms")
    before = work.source.read_bytes()
    with pytest.raises(OSError, match="recording itself"):
        work.run()
    assert work.source.read_bytes() == before


def test_progress_monotonic_and_reaches_total(tmp_path, monkeypatch, small_chunks):
    work, seen = job(tmp_path), []
    stop_after(work, monkeypatch, lambda: seen.append(work.fraction))
    work.run()
    assert seen == [.2, .4, .6, .8, 1.]


def test_throttle_enabled_only_while_acquiring(tmp_path, monkeypatch, small_chunks):
    """The state is asked before every chunk: monitoring may start or stop during an export."""
    monkeypatch.setattr(csv_export, "ACQUIRING_CHUNK_ROWS", 100)
    switched, steps, rests = [], [], []
    monkeypatch.setattr(csv_export, "_background_thread", switched.append)
    answers = iter([False, True, True, False, True])
    work = job(tmp_path, end=1300, acquiring=lambda: next(answers))
    monkeypatch.setattr(work._stop, "wait", rests.append)
    stop_after(work, monkeypatch, lambda: steps.append(round(work.fraction * 1300)))
    work.run()
    assert steps == [500, 600, 700, 1200, 1300]
    assert len(rests) == 3 and all(r > 0 for r in rests)
    assert switched == [True, False, True, False]


@pytest.mark.parametrize("fails", ["load", "call", "refused"])
@pytest.mark.parametrize("cancelled", [False, True])
def test_priority_problems_on_windows_change_nothing(tmp_path, monkeypatch, small_chunks, fails, cancelled):
    """A simulated Windows: lowering the priority is a courtesy, the export and its clean-up do not depend on it."""
    calls = []

    def set_priority(*args):
        calls.append(args)
        if fails == "call":
            raise ctypes.ArgumentError("wrong type")
        return 0

    def load(*args, **kwargs):
        if fails == "load":
            calls.append(args)
            raise OSError("no kernel32")
        return SimpleNamespace(GetCurrentThread=lambda: 1, SetThreadPriority=set_priority)
    monkeypatch.setattr(csv_export, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(ctypes, "WinDLL", load, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    work = job(tmp_path, acquiring=lambda: True)
    if cancelled:
        stop_after(work, monkeypatch, work.cancel)
        with pytest.raises(ExportCancelled):
            work.run()
        assert leftovers(tmp_path) == []
    else:
        assert work.run() == 2500
        assert leftovers(tmp_path) == ["out.csv"]
    assert len(calls) == 2                  # lowered and restored


# The Data page

@pytest.fixture
def held(monkeypatch):
    """Exports stop after their first chunk until the returned event is set or they are cancelled."""
    go, progress = threading.Event(), CsvExportJob._progress

    def report(self, rows, total):
        progress(self, rows, total)
        while not go.wait(.005) and not self.cancelled:
            pass
    monkeypatch.setattr(csv_export, "CHUNK_ROWS", 500)
    monkeypatch.setattr(CsvExportJob, "_progress", report)
    yield go
    go.set()


@pytest.fixture
def save_as(monkeypatch):
    from lda.ui.dialogs import data_viewer

    def answer(path):
        monkeypatch.setattr(data_viewer.QFileDialog, "getSaveFileName", lambda *a: (str(path or ""), ""))
    return answer


def test_visible_range_maps_to_expected_rows(tmp_path, viewer, show, save_as):
    source = make(tmp_path)
    show(source)
    viewer.charts.main.setXRange(.011, .022, padding=0)
    x0, x1 = viewer.charts.visible()
    rate = viewer.plots[0][1].rate
    start, end = int(x0 * rate), int(x1 * rate)
    save_as(tmp_path / "part.csv")
    viewer._export(visible=True)
    wait(lambda: viewer.csv is None)
    with RecordingFile(source) as rec:
        alpha21_csv(rec, tmp_path / "old.csv", [ref for _, ref, _ in viewer.plots], start, end)
    assert (tmp_path / "part.csv").read_bytes() == (tmp_path / "old.csv").read_bytes()
    assert len((tmp_path / "part.csv").read_text().splitlines()) == end - start + 1


@pytest.mark.parametrize("view", [(-.02, -.01), (.06, .08), (.0101, .01011)])
def test_nothing_in_view_writes_nothing(tmp_path, viewer, show, save_as, view):
    show(make(tmp_path))
    save_as(tmp_path / "out.csv")
    viewer.charts.main.setXRange(*view, padding=0)
    viewer._export(visible=True)
    assert viewer.csv is None and leftovers(tmp_path) == []
    assert viewer.export_bar.isVisible() and viewer.export_problem.toolTip() == "Nothing in view to export"
    viewer.fit()
    viewer._export(visible=True)
    assert not viewer.export_bar.isVisible()
    wait(lambda: viewer.csv is None)
    assert leftovers(tmp_path) == ["out.csv"]


def test_progress_replaces_the_export_button(tmp_path, viewer, show, save_as, held):
    said = []
    viewer.message.connect(said.append)
    show(make(tmp_path))
    save_as(tmp_path / "out.csv")
    viewer._export(visible=False)
    wait(lambda: "20%" in viewer.export_text.text())
    assert viewer.export_running.isVisible() and not viewer.export_b.isVisible()
    assert viewer.export_progress.value() == 20
    held.set()
    wait(lambda: viewer.csv is None)
    assert viewer.export_b.isVisible() and not viewer.export_running.isVisible()
    assert said == [f"Wrote 2,500 rows to {tmp_path / 'out.csv'}"]


def test_only_one_export_at_a_time(tmp_path, viewer, show, save_as, held):
    third = job(tmp_path, target="third.csv")
    show(third.source)
    save_as(tmp_path / "out.csv")
    viewer._export(visible=False)
    first = viewer.csv
    save_as(tmp_path / "second.csv")
    viewer._export(visible=False)
    viewer.start_export(third)
    assert viewer.csv is first
    held.set()
    wait(lambda: viewer.csv is None)
    assert leftovers(tmp_path) == ["out.csv"]


def test_cancel_button(tmp_path, viewer, show, save_as, held):
    said = []
    viewer.message.connect(said.append)
    show(make(tmp_path))
    save_as(tmp_path / "out.csv")
    viewer._export(visible=False)
    wait(lambda: viewer.csv.fraction > 0)
    viewer.export_cancel.click()
    wait(lambda: viewer.csv is None)
    assert leftovers(tmp_path) == [] and said == ["CSV export cancelled. out.csv was not written."]
    assert viewer.export_b.isVisible() and not viewer.export_bar.isVisible()


def test_failure_is_shown_without_a_dialog(tmp_path, viewer, show, save_as, monkeypatch):
    show(make(tmp_path))
    save_as(tmp_path / "missing" / "out.csv")
    viewer._export(visible=False)
    wait(lambda: viewer.csv is None)
    assert viewer.export_bar.isVisible() and "CSV export failed · out.csv" in viewer.export_problem.toolTip()
    save_as(tmp_path / "out.csv")
    viewer._export(visible=False)
    assert not viewer.export_bar.isVisible()
    wait(lambda: viewer.csv is None)
    assert (tmp_path / "out.csv").exists()


def test_no_file_name_no_export(tmp_path, viewer, show, save_as):
    show(make(tmp_path))
    save_as(None)
    viewer._export(visible=False)
    assert viewer.csv is None


def test_export_goes_on_while_another_file_is_opened(tmp_path, viewer, show, save_as, held):
    first = make(tmp_path)
    show(first)
    refs = [ref for _, ref, _ in viewer.plots]
    save_as(tmp_path / "out.csv")
    viewer._export(visible=False)
    show(make(tmp_path, "calibration"))
    assert viewer.csv and "plain" in viewer.export_text.text()
    held.set()
    wait(lambda: viewer.csv is None)
    with RecordingFile(first) as rec:
        alpha21_csv(rec, tmp_path / "old.csv", refs, 0, 2500)
    assert (tmp_path / "out.csv").read_bytes() == (tmp_path / "old.csv").read_bytes()


def test_shutdown_cancels_and_cleans(tmp_path, open_window, held, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    w = open_window()
    w.viewer.start_export(job(tmp_path))
    wait(lambda: w.viewer.csv.fraction > 0)
    asked = []
    answer = [QMessageBox.No]
    monkeypatch.setattr(QMessageBox, "question", lambda *a: asked.append(a[2]) or answer[0])
    assert not w.close() and w.viewer.csv and not w.viewer.csv.cancelled
    assert "CSV export: out.csv" in asked[0]
    answer[0] = QMessageBox.Yes
    assert w.close()
    assert leftovers(tmp_path) == []


def test_quit_does_not_announce_a_finished_export_as_cancelled(tmp_path, open_window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    w = open_window()
    w.viewer.csv_poll.setInterval(60_000)       # finished, but the window has not noticed yet
    w.viewer.start_export(job(tmp_path))
    w.viewer.csv.future.result(10)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a: asked.append(a[2]) or QMessageBox.Yes)
    assert w.close() and asked == [] and leftovers(tmp_path) == ["out.csv"]


def test_window_reports_acquisition_to_the_export(open_window):
    w = open_window()
    assert not w.viewer.acquiring()
    w.ws.monitoring = True
    try:
        assert w.viewer.acquiring()
    finally:
        w.ws.monitoring = False
