"""Resistance column of the Data page: the report's numbers, computed one file at a time outside recordings."""
import json
import re
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone

import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from lda.reports.experiment import generate_report
from lda.ui.panels import file_resistance
from lda.ui.panels.data_browser import DataBrowser
from lda.ui.panels.file_resistance import FileResistance, ResistanceCell, computed, resistance_for
from lda.ui.panels.recording_files import FileSummary
from lda.ui.theme import Theme
from test_data_browser import enter, open_window, wait  # noqa: F401
from tools.dev.data_page_samples import build_experiment, staircase, write_recording

RATE = 10_000


def ramp(gohm=2., noise=.2):
    volts = np.linspace(-100, 100, 2 * RATE)
    return volts, volts / gohm + np.random.default_rng(3).normal(0, noise, len(volts))


def final_step(gohm=1.1):
    volts = np.repeat([0., 50.], RATE // 2)
    return volts, volts / gohm + np.random.default_rng(4).normal(0, .2, len(volts))


def flat():
    return np.full(RATE, 50.), np.random.default_rng(5).normal(25, .2, RATE)


KINDS = dict(ramp=ramp, stairs=lambda: staircase(rate=RATE), step=final_step, flat=flat)


def make_iv(folder, index, kind, **kw):
    return write_recording(folder / f"{index:04d}-IV-{index:03d}-SIM.tdms", *KINDS[kind](), rate=RATE, trial="IV",
                           created=datetime(2026, 12, 20, 12, index, tzinfo=timezone.utc), **kw)


def row(path, **kw):
    stat = path.stat()
    return FileSummary(path, "IV", "", 1., stat.st_size, stat.st_mtime, **{"status": "completed", "integrity": "ok", **kw})


@pytest.fixture
def make_queue():
    QApplication.instance() or QApplication([])
    made = []

    def make(paused=lambda: False, shown=set):
        parent = QObject()
        queue = FileResistance(parent, paused, shown)
        queue.parent_kept, queue.done = parent, []
        queue.ready.connect(lambda path, cell: queue.done.append((path, cell)))
        made.append(queue)
        return queue
    yield make
    for queue in made:
        queue.shutdown()


@pytest.fixture
def reads(monkeypatch):
    """Replace the computation; records the order in which files are taken."""
    taken = []

    def compute(path):
        taken.append(path)
        return ResistanceCell("1 GΩ", "Linear I–V fit")
    monkeypatch.setattr(file_resistance, "resistance_for", compute)
    return taken


def test_matches_report_iv_fit(tmp_path):
    root = tmp_path / "SIM-A22"
    folder = root / "Pipette-01"
    paths = [make_iv(folder, i, kind) for i, kind in enumerate(KINDS)]
    (root / "experiment.json").write_text(json.dumps(dict(experiment=dict(id="SIM-A22"))), encoding="utf-8")
    page = generate_report(root).read_text(encoding="utf-8")
    data = json.loads(re.search(r'id="recording-conditions">([^<]+)</script>', page)[1])
    fits = {item["filename"]: item["iv_fit"] for item in data["recordings"]}
    methods = {"linear": "Linear I–V fit", "final_step": "Final step estimate", None: ""}
    found = []
    for path in paths:
        cell, fit = resistance_for(path), fits[path.name]
        found.append(fit["method"])
        assert (cell.resistance_ohm, cell.method, cell.reason) == (
            fit["resistance_ohm"], methods[fit["method"]], fit["reason"] or "")
        assert cell.estimate == (fit["method"] == "final_step")
        if fit["status"] == "ok":
            assert cell.text in page        # rounded as in the report
        else:
            assert cell.text == "—" and cell.reason
    assert found == ["linear", "linear", "final_step", None]


def test_only_iv_completed_ok_files_are_computed(tmp_path, make_queue, reads):
    good = make_iv(tmp_path, 0, "flat")
    base = row(good)
    assert computed(base) and computed(replace(base, status="external", integrity=""))
    others = [replace(base, trial="Detection"), replace(base, status="incomplete"), replace(base, integrity="data_lost"),
              replace(base, status="completed_with_issues"), replace(base, status="", error="broken")]
    assert not any(map(computed, others))
    queue = make_queue()
    queue.request([replace(other, path=tmp_path / f"{i}.tdms") for i, other in enumerate(others)] + [base])
    wait(lambda: queue.done and not queue.timer.isActive())
    assert reads == [good]


def test_final_step_marked_and_named_in_tooltip(tmp_path):
    QApplication.instance() or QApplication([])
    browser = DataBrowser(Theme("light"))
    step, line = make_iv(tmp_path, 0, "step"), make_iv(tmp_path, 1, "ramp")
    browser.show_files(tmp_path, [(tmp_path, [row(step), row(line)])])
    drawn = []
    delegate = browser.itemDelegate()
    text = delegate._text
    delegate._text = lambda p, font, color, box, words, *rest: drawn.append(words) or text(p, font, color, box, words, *rest)
    for path in (step, line):
        browser.set_resistance(path, resistance_for(path))
    assert "Final step estimate" in browser.item_for(step).toolTip()
    assert "Linear I–V fit" in browser.item_for(line).toolTip()
    browser.resize(320, 300)
    browser.grab()
    assert drawn.count("est.") == 1         # visible without hovering, on the estimate only
    browser.close()


def test_failed_shows_dash_with_reason(tmp_path, make_queue):
    path = make_iv(tmp_path, 0, "flat")
    broken = tmp_path / "0001-IV-001.tdms"
    broken.write_bytes(b"not a tdms file" * 4)
    cell = resistance_for(path)
    assert (cell.text, cell.method) == ("—", "") and cell.reason == "no command step in view"
    queue = make_queue()
    queue.request([row(broken), row(path)])
    wait(lambda: len(queue.done) == 2)
    assert queue.done[0][1].text == "—" and "Cannot read" in queue.done[0][1].reason


def test_list_ready_before_resistance(open_window, tmp_path, monkeypatch):  # noqa: F811
    paths = build_experiment(tmp_path / "data", long_seconds=3)
    gate = threading.Event()
    real = file_resistance.resistance_for
    monkeypatch.setattr(file_resistance, "resistance_for", lambda path: gate.wait(10) and real(path))
    w = open_window()
    enter(w)
    assert len(w.data_files.rows) == len(paths) and not w.data_files.resistance
    gate.set()
    wait(lambda: len(w.data_files.resistance) == 3)
    cells = w.data_files.resistance
    assert cells[str(paths["iv"])].text == "2.05 GΩ" and cells[str(paths["step"])].estimate
    assert "2.05 GΩ" in w.data_files.item_for(paths["iv"]).text()
    w._refresh_data_files()                 # known results are there at once after a refresh
    wait(lambda: w.file_catalog.future is None)
    assert len(w.data_files.resistance) == 3 and not w.file_resistance.queue


def test_folder_change_cancels_queue(open_window, tmp_path, monkeypatch):  # noqa: F811
    build_experiment(tmp_path / "data", long_seconds=3)
    gate = threading.Event()
    monkeypatch.setattr(file_resistance, "resistance_for", lambda path: gate.wait(10) and ResistanceCell("1 GΩ"))
    w = open_window()
    enter(w)
    wait(lambda: w.file_resistance.future is not None)
    assert w.file_resistance.queue
    assert not w._release_folder(tmp_path / "data")     # the file being read is still open
    assert not w.file_resistance.queue
    gate.set()
    wait(lambda: w._release_folder(tmp_path / "data"))


def test_cache_hit_skips_read(tmp_path, make_queue, reads):
    item = row(make_iv(tmp_path, 0, "flat"))
    queue = make_queue()
    assert queue.request([item]) == {}
    wait(lambda: queue.done)
    assert queue.request([item])[str(item.path)].text == "1 GΩ"
    assert reads == [item.path] and not queue.queue


def test_cache_invalidated_on_mtime_or_size_change(tmp_path, make_queue, reads):
    item = row(make_iv(tmp_path, 0, "flat"))
    queue = make_queue()
    for changed in (item, replace(item, modified=item.modified + 1), replace(item, size=item.size + 1)):
        count = len(queue.done)
        assert queue.request([changed]) == {}
        wait(lambda: len(queue.done) > count)
    assert len(reads) == 3


def test_visible_pipette_first(tmp_path, make_queue, reads):
    paths = [make_iv(tmp_path / f"Pipette-{n:02d}", i, "flat") for n in (2, 1) for i in range(2)]
    queue = make_queue(shown=lambda: {tmp_path / "Pipette-01"})
    queue.request(map(row, paths))
    wait(lambda: len(queue.done) == 4)
    assert reads == paths[2:] + paths[:2]


def test_paused_while_recording_and_resumes(tmp_path, make_queue, reads):
    recording = [True]
    queue = make_queue(paused=lambda: recording[0])
    queue.request([row(make_iv(tmp_path, 0, "flat"))])
    end = time.monotonic() + .3
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(.01)
    assert not reads and queue.future is None
    recording[0] = False
    wait(lambda: queue.done)
    assert len(reads) == 1


def test_shutdown_cancels_queue(tmp_path, make_queue, reads):
    queue = make_queue()
    queue.request([row(make_iv(tmp_path, i, "flat")) for i in range(3)])
    queue.shutdown()
    assert not queue.queue and not queue.timer.isActive()
    with pytest.raises(RuntimeError):
        queue.worker.submit(int)


def test_truncated_and_empty_files_are_not_computed(tmp_path):
    base = row(make_iv(tmp_path, 0, "flat"))
    assert not computed(replace(base, short="Voltage 10, Current 5 of 10 samples"))
    assert not computed(replace(base, no_samples=True))


def test_waits_until_the_recording_is_written(open_window):  # noqa: F811
    w = open_window()
    recording = type(w.ws.recording)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(recording, "idle", property(lambda self: False))      # stopped, but still writing
        assert w.ws.recording.active is None and w.file_resistance.paused()
    assert not w.file_resistance.paused()
