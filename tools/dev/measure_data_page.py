"""Measure the Data page with synthetic files in Simulation. Prints numbers only; no real data or settings are used.

    python tools/dev/measure_data_page.py m1|m2|m3|m4-control|m4-browse [--window] [--seconds N] [--full] [--json FILE]

m1  key press to header and traces while browsing 8 s files, and ten quick presses
m2  a 10 minute, 50 kS/s, 3 channel file: time to show it, time to cancel, memory, redraw after zooming
m3  GUI delay during a CSV export and its duration, unrestricted and throttled (--full: the whole file, once each)
m4  dropped samples and acquisition jitter in a simulated recording, alone (control) or while browsing and exporting

Offscreen by default, so painting on a real screen is not included; m1 --window shows a window for that.
Big files go to a temporary folder that is deleted at the end. Run one measurement at a time.
"""
import argparse
import json
import os
import platform
import resource
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RATE = 50_000
BIG_SECONDS = 600


def parse():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["m1", "m2", "m3", "m4-control", "m4-browse"])
    parser.add_argument("--window", action="store_true", help="m1 in a visible window, timed until it is painted")
    parser.add_argument("--seconds", type=float, default=120, help="length of the m4 recording")
    parser.add_argument("--full", action="store_true", help="m3 exports all 30 million rows")
    parser.add_argument("--json", type=Path, help="append the result to this file")
    return parser.parse_args()


args = parse()
os.environ["LDA_HOME"] = str(ROOT / ".lda-home" / "measure-home")
if not args.window:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(ROOT))

import numpy as np                                                                      # noqa: E402
import pyqtgraph as pg                                                                  # noqa: E402
from PySide6.QtCore import QEventLoop, QSettings, Qt, QTimer                            # noqa: E402
from PySide6.QtTest import QTest                                                        # noqa: E402
from PySide6.QtWidgets import QApplication                                              # noqa: E402

from lda.core.workstation import Workstation                                            # noqa: E402
from lda.hardware.config import default_profile                                         # noqa: E402
from lda.storage.csv_export import CsvExportJob                                         # noqa: E402
from lda.ui.main_window import MainWindow                                               # noqa: E402
from tools.dev.data_page_samples import detection, staircase, write_recording           # noqa: E402

painted = []
if args.window:
    paint = pg.GraphicsView.paintEvent

    def timed_paint(self, event):
        paint(self, event)
        painted.append((self, time.perf_counter()))
    pg.GraphicsView.paintEvent = timed_paint


def spread(values, digits=1):
    values = sorted(values)
    return dict(n=len(values), median=round(statistics.median(values), digits),
                p95=round(values[int(.95 * (len(values) - 1))], digits), max=round(values[-1], digits)) if values else None


def machine():
    def ask(*command):
        try:
            return subprocess.run(command, capture_output=True, text=True).stdout.strip()
        except OSError:
            return ""
    power = ask("pmset", "-g", "batt").splitlines()
    return dict(cpu=ask("sysctl", "-n", "machdep.cpu.brand_string") or platform.processor(), system=platform.platform(),
                python=platform.python_version(), power=power[0] if power else "unknown",
                load=[round(x, 1) for x in os.getloadavg()] if hasattr(os, "getloadavg") else None)


def every(ms, call):
    """A precise timer that lives until stop() and is deleted on this thread, never by a worker's garbage collection."""
    timer = QTimer(QApplication.instance(), interval=ms, timerType=Qt.PreciseTimer)
    timer.timeout.connect(call)
    timer.start()
    return timer


def stop(timer):
    timer.stop()
    timer.timeout.disconnect()
    timer.deleteLater()


def run_for(seconds):
    loop = QEventLoop()
    timer = every(int(seconds * 1000), loop.quit)
    loop.exec()
    stop(timer)


def wait(check, seconds=600):
    """Run the normal event loop until check() is true."""
    if check():
        return
    loop, end = QEventLoop(), time.perf_counter() + seconds
    timer = every(2, lambda: loop.quit() if check() or time.perf_counter() > end else None)
    loop.exec()
    stop(timer)
    if not check():
        raise TimeoutError("Timed out")


def delays(values):
    return {**spread(values), "over_50_ms": sum(v > 50 for v in values)}


class Lateness:
    """How late a 10 ms GUI timer fires: the time the event loop was held up."""

    def __init__(self):
        self.values, self.last = [], time.perf_counter()
        self.timer = every(10, self._tick)

    def _tick(self):
        now = time.perf_counter()
        self.values.append(max(0., (now - self.last) * 1000 - 10))
        self.last = now

    def result(self):
        stop(self.timer)
        return delays(self.values)


def write_files(folder, big):
    """20 detection files of 8 s and 3 IV files, the newest first in the list; optionally the 10 minute file on top."""
    folder.mkdir(parents=True)
    (folder.parent / "experiment.json").write_text(json.dumps(dict(experiment=dict(id="SIM-A22"))))
    (folder / "pipette.json").write_text(json.dumps(dict(experiment_id="SIM-A22", pipette=dict(number=1))))
    start = [dict(kind="protocol_start", run_id="1", sample=0, file_sample=0)]
    paths = []
    for i in range(23):
        iv = i in (5, 12, 19)
        kind = "IV" if iv else "Detection"
        volts, amps = staircase(seed=i) if iv else detection(seed=i)
        paths.append(write_recording(folder / f"{i:04d}-{kind}-{i:03d}-SIM.tdms", volts, amps, trial=kind,
                                     markers=start if iv else ()))
        os.utime(paths[-1], (time.time() - 3600 + i,) * 2)
    if big:
        path = folder / "0023-Detection-023-SIM.tdms"
        samples = BIG_SECONDS * RATE
        noise = np.random.default_rng(0).normal(0, 3, 2_000_000)

        def current(a, b):
            return 50 + noise[:b - a] + 100 * ((np.arange(a, b) // 9000) % 7 == 0)

        write_recording(path, lambda a, b: np.where(np.arange(a, b) < 1000, 0., 100.), current, sample_count=samples)
        os.utime(path, (time.time() - 3500,) * 2)
        paths.append(path)
    return paths


class Page:
    def __init__(self, tmp, big):
        self.paths = write_files(tmp / "data" / "SIM-A22" / "Pipette-01", big)
        self.app = QApplication.instance() or QApplication([])
        self.ws = Workstation(default_profile(), data_root=tmp / "data", library_dir=tmp / "lib")
        metadata = self.ws.experiment.snapshot()
        metadata["experiment"]["id"], metadata["pipette"]["number"] = "SIM-A22", 1
        self.ws.experiment.update(metadata)
        self.w = MainWindow(self.ws, QSettings(str(tmp / "settings.ini"), QSettings.IniFormat))
        self.w.setAttribute(Qt.WA_ShowWithoutActivating)
        self.w.show()
        run_for(.2)
        self.w.resize(1536, 824)
        self.viewer, self.files = self.w.viewer, self.w.data_files
        self.applied, self.drawn = [], []       # when the traces of a file / of any read were updated
        apply = self.viewer._apply

        def timed(kind, result):
            apply(kind, result)
            (self.applied if kind == "open" else self.drawn).append(time.perf_counter())
        self.viewer._apply = timed

    def enter(self):
        self.w.navigate("data")
        self.settle()

    def settle(self):
        wait(lambda: self.w.file_catalog.future is None and not self.viewer.busy and self.viewer.path is not None)

    def down(self):
        QTest.keyClick(self.files, Qt.Key_Down)

    def open(self, path):
        self.w.open_in_viewer(path)

    def close(self):
        self.ws.shutdown()
        self.ws.poll()
        self.w.close()


def m1(tmp):
    page = Page(tmp, big=False)
    page.enter()
    wait(lambda: page.w.file_resistance.future is None and not page.w.file_resistance.queue)
    header, traces, paints = [], [], []
    for _ in range(22):
        run_for(.8)
        before, title, count = page.viewer.path, page.viewer.info.text(), len(page.applied)
        t = time.perf_counter()
        page.down()
        assert page.viewer.path != before, title
        header.append((time.perf_counter() - t) * 1000)
        wait(lambda: len(page.applied) > count)
        traces.append((page.applied[-1] - t) * 1000)
        if args.window:
            done = page.applied[-1]
            wait(lambda: any(at > done for view, at in painted if view is page.viewer.gw), 5)
            paints.append((next(at for view, at in painted if view is page.viewer.gw and at > done) - t) * 1000)
    bursts, last = [], []
    for _ in range(5):
        page.open(page.paths[-1])
        page.settle()
        run_for(.2)
        count = len(page.applied)
        for _ in range(10):
            page.down()
            t = time.perf_counter()
            run_for(.03)
        page.settle()
        run_for(.3)
        bursts.append(len(page.applied) - count)
        last.append((page.applied[-1] - t) * 1000)
    page.close()
    return dict(header_ms=spread(header), traces_ms=spread(traces), painted_ms=spread(paints),
                draws_per_10_quick_presses=bursts, last_press_to_traces_ms=spread(last))


def m2(tmp):
    page = Page(tmp, big=True)
    big, small = page.paths[-1], page.paths[-2]
    page.w.stack.setCurrentWidget(page.w.data_page)
    page.w._refresh_data_files()
    wait(lambda: page.w.file_catalog.future is None)
    page.open(small)
    page.settle()
    wait(lambda: page.w.file_resistance.future is None and not page.w.file_resistance.queue)
    unit = 1 if sys.platform == "darwin" else 1024
    rss = lambda: resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit / 1e6
    before = rss()
    shown, zoomed, cancelled = [], [], []
    for _ in range(5):
        t, count = time.perf_counter(), len(page.applied)
        page.open(big)
        wait(lambda: len(page.applied) > count)
        shown.append((page.applied[-1] - t) * 1000)
        page.settle()
        count, t = len(page.drawn), time.perf_counter()
        page.viewer.charts.main.setXRange(300, 301, padding=0)
        wait(lambda: len(page.drawn) > count)
        zoomed.append((page.drawn[-1] - t) * 1000)
        page.settle()
        page.open(small)
        page.settle()
    peak = rss()
    half = statistics.median(shown) / 2000
    for _ in range(5):
        page.open(big)
        run_for(half)
        running = page.viewer.future
        assert running and not running.done()
        finished = []
        running.add_done_callback(lambda _: finished.append(time.perf_counter()))
        t = time.perf_counter()
        page.down()
        wait(lambda: finished)
        cancelled.append((finished[0] - t) * 1000)
        page.settle()
        assert page.viewer.path == small
    size = big.stat().st_size / 1e6
    page.close()
    return dict(file_mb=round(size), open_to_traces_ms=spread(shown), each_ms=[round(x) for x in shown],
                zoom_to_1_s_ms=spread(zoomed), cancel_to_reader_free_ms=spread(cancelled),
                rss_before_mb=round(before), rss_peak_mb=round(peak))


def m3(tmp):
    page = Page(tmp, big=True)
    page.enter()
    page.open(page.paths[-1])
    page.settle()
    wait(lambda: page.w.file_resistance.future is None and not page.w.file_resistance.queue)
    refs = [ref for ref in page.viewer.view.file.channels]
    rows = BIG_SECONDS * RATE if args.full else 1_000_000
    late = Lateness()
    run_for(10)
    result = dict(rows=rows, channels=len(refs), quiet=late.result())
    for name, acquiring in (("unrestricted", False), ("throttled", True)):
        delay, seconds = [], []
        for _ in range(1 if args.full else 5):
            job = CsvExportJob(page.paths[-1], tmp / "out.csv", refs, 0, rows, lambda: acquiring)
            late, t = Lateness(), time.perf_counter()
            page.viewer.start_export(job)
            wait(lambda: page.viewer.csv is None, 3600)
            seconds.append(time.perf_counter() - t)
            late.result()
            delay += late.values
            job.future.result()
        result[name] = dict(seconds=spread(seconds, 2), csv_mb=round((tmp / "out.csv").stat().st_size / 1e6),
                            gui_late_ms=delays(delay))
        (tmp / "out.csv").unlink()
        cancelled = []
        for _ in range(5):
            job = CsvExportJob(page.paths[-1], tmp / "out.csv", refs, 0, BIG_SECONDS * RATE, lambda: acquiring)
            page.viewer.start_export(job)
            run_for(.5)
            assert list(tmp.glob("out.csv.*.part"))
            t = time.perf_counter()
            page.viewer.cancel_export()
            wait(lambda: job.future.done())
            cancelled.append((time.perf_counter() - t) * 1000)
            wait(lambda: page.viewer.csv is None)
            assert not list(tmp.glob("out.csv*")), "temporary file left"
        result[name]["cancel_ms"] = spread(cancelled)
    page.close()
    return result


def m4(tmp, browse):
    page = Page(tmp, big=True)
    ws, w, viewer = page.ws, page.w, page.viewer
    page.enter()
    ws.start_monitoring()
    run_for(1)
    ws.start_recording("Detection")
    recording = ws.recording.active.path
    w.file_resistance.cache.clear()
    w._refresh_data_files()             # queues the resistances, which have to wait for the end of the recording
    page.settle()
    run_for(1)
    phase, gaps, last = ["quiet"], {}, [None]

    def sink(block):
        now = time.perf_counter()
        if last[0] is not None:
            gaps.setdefault(phase[0], []).append((now - last[0]) * 1000)
        last[0] = now
    acquisition = ws.acquisition
    acquisition.stats["max_gap_ms"] = 0.
    acquisition.stats["min_ao_backlog_ms"] = float("inf")
    dropped = ws.recording.dropped_samples
    acquisition.sinks.append(sink)
    running = [0]
    watch = every(20, lambda: running.__setitem__(0, running[0] + (w.file_resistance.future is not None)))
    waiting = len(w.file_resistance.queue)
    late, start = Lateness(), time.perf_counter()
    done = lambda: (time.perf_counter() - start) / args.seconds
    presses, bigs, current, csv_rows = 0, [], [], None

    def step():
        nonlocal presses
        if page.files.currentRow() >= page.files.count() - 1 or viewer.path == recording:
            page.open(page.paths[-2])
        else:
            page.down()
        presses += 1
        run_for(.2)

    def timed_open(path, results):
        page.open(page.paths[-2])           # a file that is already open is not read again
        page.settle()
        t, count = time.perf_counter(), len(page.applied)
        page.open(path)
        wait(lambda: len(page.applied) > count or viewer.error, 20)
        assert not viewer.error, viewer.error
        results.append(round((page.applied[-1] - t) * 1000))
        run_for(.5)

    if not browse:
        run_for(args.seconds)
    else:
        def section(name, until):
            phase[0] = name
            timed_open(page.paths[-1], bigs)
            timed_open(recording, current)
            assert viewer.partial
            while done() < until:
                step()
        section("browsing", .4)
        # All channels, as long as this phase lasts; then it is cancelled.
        page.open(page.paths[-1])
        page.settle()
        refs = viewer.view.file.channels
        assert viewer.acquiring()
        job = CsvExportJob(page.paths[-1], tmp / "out.csv", refs, 0, BIG_SECONDS * RATE, viewer.acquiring)
        viewer.start_export(job)
        section("browsing and CSV export", 1.)
        csv_rows = round(job.fraction * BIG_SECONDS * RATE)
        viewer.cancel_export()
        wait(lambda: viewer.csv is None)
        assert not list(tmp.glob("out.csv*"))
    acquisition.sinks.remove(sink)
    result = dict(seconds=args.seconds, dropped_start=dropped, dropped_end=ws.recording.dropped_samples,
                  acquisition_error=acquisition.error, still_recording=ws.recording.active is not None,
                  block_interval_ms={name: {**spread(v), "p99": round(sorted(v)[int(.99 * (len(v) - 1))], 1)}
                                     for name, v in gaps.items()},
                  max_loop_gap_ms=round(acquisition.stats["max_gap_ms"], 1),
                  min_ao_backlog_ms=round(acquisition.stats["min_ao_backlog_ms"], 1),
                  ao_lead_ms=acquisition.profile.ao_lead_ms, gui_late_ms=late.result(),
                  presses=presses, big_file_open_ms=bigs, recording_file_open_ms=current, csv_rows=csv_rows,
                  resistances_waiting=waiting, resistances_run_while_recording=running[0])
    stop(watch)
    session = ws.recording.active
    ws.stop_recording()
    wait(lambda: ws.recording.idle, 60)
    result["integrity"], result["gaps"] = session.integrity, len(session.gaps)
    page.close()
    return result


def main():
    free = shutil.disk_usage(tempfile.gettempdir()).free
    if free < 15e9:
        raise SystemExit(f"Only {free / 1e9:.0f} GB free in {tempfile.gettempdir()}; 15 GB are needed.")
    with tempfile.TemporaryDirectory(prefix="lda-measure-") as tmp:
        tmp, run = Path(tmp), dict(m1=m1, m2=m2, m3=m3)
        machine_before = machine()
        result = m4(tmp, args.what == "m4-browse") if args.what.startswith("m4") else run[args.what](tmp)
    result = dict(what=args.what + (" window" if args.window else "") + (" full" if args.full else ""), **result,
                  machine=machine_before)
    print(json.dumps(result, indent=1))
    if args.json:
        with args.json.open("a", encoding="utf-8") as out:
            out.write(json.dumps(result) + "\n")


if __name__ == "__main__":
    main()
