"""Build Notebook's public, synthetic report without accessing acquisition settings."""
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from nptdms import ChannelObject, RootObject, TdmsWriter

from lda.reports.experiment import generate_report

DEST = Path(__file__).resolve().parents[2] / "tests/fixtures/report-conditions-v1"
NAME = "SIM-042"
PIP = "Pipette-01-SimA"
VERSION = "4.2.0-alpha.13"


def write_tdms(path, volts, trial="DT", *, start=0, second=0, label="", markers=(), gaps=(),
               rate=1000, version=VERSION, metadata=None, **extra):
    stamp = f"2026-12-10T12:00:{second:02d}+00:00"
    props = dict(schema="LDA-Studio/1", app_version=version, simulated=True, trial_type=trial,
                 trial_label=label, sample_rate=rate, start_sample=start, created=stamp,
                 end_sample=start + len(volts) + sum(g[1] for g in gaps), start_time_estimate=stamp,
                 recording_mode="protocol" if trial in ("IV", "EP") else "continuous",
                 integrity="data_lost" if gaps else "ok", file_status="completed_with_issues" if gaps else "completed",
                 markers_json=json.dumps(markers), gaps_json=json.dumps(gaps), metadata_json=json.dumps(metadata))
    props.update(extra)
    with TdmsWriter(path) as writer:
        writer.write_segment([RootObject(props),
                              ChannelObject("Command", "Bias", np.asarray(volts, dtype=float),
                                            dict(channel_id="ao0", role="Command", physical_unit="mV")),
                              ChannelObject("Raw", "Current", np.nan_to_num(volts, posinf=0, neginf=0)/100,
                                            dict(role="Current", physical_unit="pA", hw_range=10., scale=1000.))])


def protocol(start, a, b, aborted=False):
    return [dict(kind=kind, run_id="sim-run", sample=start+row, file_sample=row)
            for kind, row in [("protocol_start", a), ("protocol_aborted" if aborted else "protocol_end", b)]]


def create_experiment(parent):
    root = parent / NAME
    folder = root / PIP
    journal = root / "Reports" / "Logs" / PIP
    journal.mkdir(parents=True)
    folder.mkdir()
    (root / "Reports/curation.json").write_text(json.dumps(dict(experiment=NAME, timezone="UTC")))
    (root / "experiment.json").write_text(json.dumps(dict(experiment=dict(id=NAME, date="2026-12-10"))))
    (folder / "pipette.json").write_text(json.dumps(dict(experiment_id=NAME, pipette=dict(number=1, program="Sim"))))
    names = ["0001-DT-000-pulse.tdms", "0002-IV-000.tdms", "0003-EP-000.tdms",
             "0004-IV-001.tdms", "0005-DT-001.tdms", "0005-IV-002.tdms"]
    for i, (trial, start, volts, marks, gaps) in enumerate([
        ("DT", 1000, np.repeat([0., 40., -30., 0.], 50),
         [dict(kind="output_change", channel="ao0", value=40., sample=1052, file_sample=52)], []),
        ("IV", 3000, np.r_[np.zeros(40), np.linspace(-50, 50, 640), np.zeros(40)], protocol(3000, 40, 680), []),
        ("EP", 5000, np.repeat([0., -20., -40., -60.], 50), protocol(5000, 0, 200), []),
        ("IV", 0, np.repeat([0., 20.], 100), protocol(0, 0, 200), []),
        ("DT", 2000, np.repeat([-10., np.nan, 10.], 50), [], []),
        ("IV", 4000, np.repeat([0., 10., 30., 0.], 50), protocol(4000, 60, 160, True), [[4010, 10]]),
    ]):
        label = "pulse" if not i else ""
        md = dict(trial_type=trial, trial_label=label, media=dict(cell="Cell1" if i < 3 else "Cell2"),
                  acquisition=dict(sampling_rate=1000), amplifier=dict(alpha=1), custom=dict(batch="SIM"),
                  peptide=dict(type="SimA", concentration="") if i < 3 else dict(type="SimB"))
        write_tdms(folder / names[i], volts, trial, start=start, second=1+2*i, label=label,
                   markers=marks, gaps=gaps, metadata=md)
    legacy = folder / "old.tdms"
    with TdmsWriter(legacy) as writer:
        writer.write_segment([RootObject({"04_Electrolyte": "SIM salt", "15_Trial Type": "DT"}),
                              ChannelObject("Data", "Voltage", np.arange(60.))])
    os.utime(legacy, (1796904000, 1796904000))
    events = []
    for i, (kind, file, sample) in enumerate([("Membrane formed", 0, 1010), ("Membrane breakdown", 2, 5150),
                                             ("Cell changed", None, 5500), ("Metadata changed", None, 5600),
                                             ("Acquisition file note", 4, 2050), ("Note", 4, 2060)]):
        events.append(dict(id=f"sim-{i}", type=kind, experiment=NAME, pipette=1,
                           wall_time=f"2026-12-10T12:00:0{[1,5,6,6,9,9][i]}+00:00", sample_index=sample,
                           recording=names[file] if file is not None else None, description=f"SIM {kind}",
                           cell="Cell1" if i < 2 else "Cell2", custom_field=i))
    events[4]["note_kind"] = "acquisition"
    events[5]["note_kind"] = "analysis"
    (journal / "events.jsonl").write_text("".join(json.dumps(e)+"\n" for e in events + events[:1]))
    return root


def render(parent):
    root = create_experiment(parent.resolve() / "SIM")
    # Keep this published interoperability fixture stable across app releases.
    with patch("lda.reports.conditions.__version__", VERSION):
        page = generate_report(root).read_text(encoding="utf-8")
    page = page.replace(parent.resolve().as_uri(), "file:///Volumes").replace(parent.resolve().as_posix(), "/Volumes")
    return re.sub(r'<svg class="spark".*?</svg>', "", page, flags=re.S)


def extract(page):
    return json.loads(re.search(r'id="recording-conditions">([^<]+)</script>', page)[1])


def build(dest):
    with TemporaryDirectory() as tmp:
        page = render(Path(tmp))
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "report.html").write_text(page, encoding="utf-8", newline="\n")
    data = json.dumps(extract(page), indent=2, ensure_ascii=False)
    (dest / "recording-conditions.json").write_text(data+"\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    build(DEST)
