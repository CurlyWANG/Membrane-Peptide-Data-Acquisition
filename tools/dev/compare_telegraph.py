"""One-off D.1: .venv/bin/python tools/dev/compare_telegraph.py (from repo root).

No worktree changes. Export the exact pre-change tree and run each side in
a fresh interpreter. All generated recordings live in a temporary directory.
"""
import datetime
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import uuid

BASE = "2ff7305"
CASES = ("legacy", "mapped", "reclosed", "same_ws", "auto_off")
SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[2]


def generate(candidate, frozen):
    import numpy as np
    from nptdms import TdmsFile
    import lda
    lda.__version__ = "D1"
    import lda.version
    lda.version.build_info = lambda: dict(commit="baseline", dirty=False, describe="fixed", source="fixture")
    from lda.analysis.psd import spectrum
    from lda.core.workstation import Workstation
    from lda.hardware.config import HardwareProfile
    from lda.hardware.simulated_daq import SimulatedDAQ
    from lda.protocols.models import step_trial
    from lda.reports.experiment import generate_report
    from lda.storage.tdms_reader import RecordingFile
    from tools.dev.report_conditions import extract

    clock = 0
    time.time = lambda: 1800000000 + clock/50000

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(time.time(), tz)

    datetime.datetime = Clock
    counters = {}

    def identity():
        purpose = sys._getframe(1).f_code.co_filename.split("/")[-1]
        counter = counters.setdefault(purpose, itertools.count(1))
        return uuid.uuid5(uuid.NAMESPACE_URL, purpose + str(next(counter)))

    uuid.uuid4 = identity
    synthesize = SimulatedDAQ._synthesize
    SimulatedDAQ._elapsed_samples = lambda self: clock
    read = SimulatedDAQ.read

    def tick(self, timeout):
        nonlocal clock
        clock += 1000
        return read(self, timeout)

    SimulatedDAQ.read = tick
    for case in CASES:
        for mode in ("paired", "uncalibrated", "async"):
            folder = Path(case, mode)
            folder.mkdir(parents=True)
            source = Path(lda.__file__).parents[1]/"examples/hardware/pci6281_axopatch200b.json"
            p = HardwareProfile.load(source)
            p.save(folder/"resaved.json")
            p.backend, p.device = "simulated", "SimDev1"
            p.store_calibrated = mode == "paired"
            if case == "auto_off":
                p.amplifier.auto_scale = False
            p.save(folder/"profile.json")
            if candidate and case != "legacy":
                from lda.hardware.config import TelegraphConfig, TelegraphLine
                p.telegraph = TelegraphConfig(TelegraphLine(case == "auto_off", "ai2"), TelegraphLine(False, "ai3"))
                if case == "reclosed":
                    p.telegraph.frequency.enabled = True
                    clock = 0
                    SimulatedDAQ._synthesize = synthesize
                    warm = Workstation(p, Path("warm"), Path("lib"))
                    warm.start_monitoring()
                    warm.shutdown()
                    assert not warm.acquisition.error
                    p.telegraph.frequency.enabled = False
                path = Path("settings.json")
                p.save(path)
                p = HardwareProfile.load(path)
            clock = 0
            w = Workstation(p, folder/"data", Path("lib"))
            w.experiment.metadata["experiment"].update(id="TestExp", date="2027-01-15")
            if case == "same_ws":
                # Both sides monitor once. Only the candidate adds setting rows.
                if candidate:
                    p.telegraph.gain.enabled = p.telegraph.frequency.enabled = True
                SimulatedDAQ._synthesize = synthesize

                def first_block(block):
                    assert block.end == 1000
                    w.acquisition._stop.set()

                w.acquisition.add_sink(first_block)
                w.start_monitoring()
                w.acquisition._thread.join(10)
                assert w.sample_index == 1000 and len(w.backend.inputs) == (4 if candidate else 2)
                w.stop_monitoring()
                assert not w.acquisition.error and w.profile is p
                w.acquisition.sinks.remove(first_block)
                if candidate:
                    p.telegraph.gain.enabled = p.telegraph.frequency.enabled = False
                clock = 0
            w.recording.flush_seconds = 10 if mode == "paired" else .5
            ready, resume = threading.Event(), threading.Event()
            blocks = []
            saturation = []
            w.bus.subscribe("acquisition.saturation", lambda _, names: saturation.append(sorted(names)))
            replay = np.load(frozen/folder/"inputs.npy") if frozen else None

            def signal(device, start, n, ao):
                if start == 0:
                    device.rng = np.random.default_rng(281)
                raw = synthesize(device, start, n, ao)
                if start == 5000:
                    raw[0, :20] = 10.
                blocks.append(raw.copy())
                if replay is not None:
                    assert raw.tobytes() == replay[start//1000].tobytes()
                    return replay[start//1000].copy()
                return raw

            SimulatedDAQ._synthesize = signal

            def barrier(block):
                if block.end == 100000:
                    w.acquisition._stop.set()
                if mode != "async" or block.end in (1000, 7000, 18000, 30000, 35000, 60000,
                                                      80000, 81000, 82000, 90000, 100000):
                    ready.set()
                    assert resume.wait(10)
                    resume.clear()

            w.acquisition.add_sink(barrier)
            w.start_monitoring()
            assert len(w.backend.inputs) == 2
            while True:
                assert ready.wait(10), w.acquisition.error
                ready.clear()
                w.recording._q.join()
                w.poll()
                if clock == 1000:
                    w.arm_output(True)
                    w.set_output("ao_cmd", 40)
                    w.record_options.mode = "timed"
                    w.record_options.duration_s = .2
                    w.record_options.pre_record_s = .02
                    w.start_recording("DT")
                elif clock == 7000:
                    assert saturation == [["Voltage"]], saturation
                    w.add_event("Note", "fixed sample")
                    w.set_amplifier(alpha=2.)
                elif clock == 18000:
                    w.record_options.mode = "segmented"
                    w.record_options.duration_s = .4
                    w.record_options.repeat_count = 2
                    w.start_recording("IV")
                elif clock == 30000:
                    w.set_amplifier(alpha=5.)
                elif clock == 35000:
                    w.set_amplifier(filter_khz=2.)
                elif clock == 60000:
                    w.run_protocol(step_trial("ao_cmd", 75, .05, 0, record=True))
                elif clock == 80000:
                    w.record_options.mode = "continuous"
                    w.start_recording("DT")
                elif clock == 81000:
                    w.recording.byte_budget = 0
                elif clock == 82000:
                    w.recording.byte_budget = 1 << 25
                elif clock == 90000:
                    w.stop_recording()
                if mode != "async":
                    w.recording._q.join()
                resume.set()
                if clock == 100000:
                    break
            w.acquisition._thread.join(10)
            w.shutdown()
            assert not w.acquisition.error and w.recording.dropped_samples == 1000
            np.save(folder/"inputs.npy", blocks)
            files = sorted(folder.rglob("*.tdms"))
            assert len(files) == 5, files
            ids = {event["id"] for event in w.experiment.events}
            series = set()
            for path in files:
                td = TdmsFile.read(path)
                with RecordingFile(path) as rec, path.with_suffix(".reads").open("wb") as out:
                    for marker in rec.markers:
                        if "event_id" in marker:
                            assert marker["event_id"] in ids
                        if "run_id" in marker:
                            assert marker["run_id"] in {r["run_id"] for r in rec.json_prop("protocols_json")}
                    if "series_id" in rec.props:
                        series.add(rec.props["series_id"])
                    stamp = datetime.datetime.fromisoformat
                    assert stamp(rec.props["created"]) <= stamp(rec.props["finalized"])
                    start = stamp(rec.props["start_time_estimate"]).timestamp()
                    assert abs(start - 1800000000 - rec.props["start_sample"]/50000) < 2e-6
                    for ch in rec.channels:
                        if "wf_start_time" in ch.props:
                            assert abs(int(ch.props["wf_start_time"].astype("datetime64[us]").astype(int))/1e6-start) < 2e-6
                        for physical in (False, True):
                            full = rec.read(ch, physical=physical)
                            out.write(full.tobytes())
                            if physical and ch.group == "Raw":
                                hz, power, count = spectrum(full, rec.rate, 1024)
                                out.write(hz.tobytes() + power.tobytes() + count.to_bytes(8, "little"))
                            for lo in (1, 1900, 12000):
                                part = rec.read(ch, lo, lo+2048, physical=physical)
                                assert part.tobytes() == full[lo:lo+2048].tobytes()
                    assert "telegraph" not in str(rec.props).lower()
                    assert int(rec.props["sample_count"]) > 0

                def props(obj):
                    return [(key, type(v).__name__, repr(v)) for key, v in obj.properties.items()]
                tree = [props(td), [(g.name, props(g), [(c.name, str(c.dtype), len(c), props(c))
                                                       for c in g.channels()]) for g in td.groups()]]
                path.with_suffix(".tree").write_text(json.dumps(tree))
            assert len(series) == 1
            page = generate_report(files[0].parent.parent).read_text()
            page = page.replace(Path.cwd().as_uri(), "file:///SIM").replace(str(Path.cwd()), "/SIM")
            assert len(extract(page)["recordings"]) == 5
            for html in folder.rglob("*.html"):
                html.write_text(html.read_text().replace(Path.cwd().as_uri(), "file:///SIM")
                                .replace(str(Path.cwd()), "/SIM"))


def compare():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        old = root/"source"
        old.mkdir()
        with tempfile.TemporaryFile() as archive:
            subprocess.run(["git", "archive", BASE, "lda", "examples", "tools/dev"], cwd=ROOT,
                           check=True, stdout=archive)
            archive.seek(0)
            subprocess.run(["tar", "-xf", "-"], cwd=old, check=True, stdin=archive)
        for label, checkout in (("old", old), ("new", ROOT), ("replay", ROOT)):
            work = root/label
            work.mkdir()
            env = dict(os.environ, PYTHONPATH=str(checkout), LDA_HOME=str(work/"home"), TZ="UTC",
                       PYTHONHASHSEED="0", QT_QPA_PLATFORM="offscreen")
            subprocess.run([sys.executable, str(SCRIPT), label], cwd=work, env=env, check=True)

        def outputs(label):
            return {p.relative_to(root/label): p for p in (root/label).glob("*/*/**/*")
                    if p.is_file() and p.suffix in {".npy", ".tdms", ".reads", ".tree", ".jsonl", ".html", ".json"}
                    and p.parts[len(root.parts)+1] in CASES}

        expected = outputs("old")
        for label in ("new", "replay"):
            actual = outputs(label)
            assert actual.keys() == expected.keys(), actual.keys() ^ expected.keys()
            count = controlled = asynchronous = 0
            for k, a in expected.items():
                b = actual[k]
                if k.suffix == ".tdms":
                    if k.parts[1] == "async":
                        asynchronous += 1
                    else:
                        controlled += 1
                if a.read_bytes() == b.read_bytes():
                    count += k.suffix == ".tdms"
                    continue
                assert k.parts[1] == "async", k
                if k.suffix == ".tdms":
                    # The .tree + .reads comparisons cover every property and channel.
                    print(label, k, "binary layout or writer time differs", a.stat().st_size, b.stat().st_size)
                elif k.suffix == ".tree":
                    x, y = json.loads(a.read_text()), json.loads(b.read_text())
                    assert x[1] == y[1], k
                    for left, right in zip(x[0], y[0], strict=True):
                        if left != right:
                            assert left[:2] == right[:2] and left[0] in ("created", "finalized"), k
                            print(label, k, left[0], left[2], right[2])
                elif k.suffix == ".html":
                    # Only the per-volume writer creation timestamp is scheduling dependent.
                    def report(html):
                        page = html.read_text()
                        for tree in html.parent.parent.rglob("*.tree"):
                            props, _ = json.loads(tree.read_text())
                            stamp = next(v[1:-1] for key, _, v in props if key == "created")
                            page = page.replace('"created": "' + stamp + '"', '"created": "writer time"')
                        return page
                    assert report(a) == report(b), k
                else:
                    raise AssertionError(k)
            assert (controlled, asynchronous) == (len(CASES)*10, len(CASES)*5)
            print(BASE, label, count, f"byte-identical TDMS ({controlled} controlled, {asynchronous} asynchronous total);",
                  len(expected), "artifacts checked")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        compare()
    else:
        generate(sys.argv[1] != "old", Path.cwd().parent/"old" if sys.argv[1] == "replay" else None)
