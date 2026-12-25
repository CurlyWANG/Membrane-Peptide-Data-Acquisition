"""Synthetic recordings for the Data page: screenshots, tests and measurements. No real data is read."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path

import numpy as np
from nptdms import ChannelObject, GroupObject, RootObject, TdmsWriter

START = datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc)
CONDITIONS = dict(peptide=dict(type="Alamethicin", concentration="0.5", unit="µM"), lipid=dict(type="DPhPC"),
                  electrolyte=dict(concentration="150 mM", composition="KCl"), amplifier=dict(alpha="1"))


def write_recording(path, command, current, *, rate=50_000, trial="Detection", label="", created=START,
                    experiment="SIM-A22", pipette=1, conditions=None, markers=(), voltage=True, chunk=2_000_000,
                    stage=None, measured=None, **root):
    """Write physical arrays (mV, pA), or callables (start, end) -> array with root sample_count, as LDA does.

    measured: the measured voltage. Left out, it is the command with an error, so that a mix-up of both shows.
    """
    n = root.get("sample_count") if callable(current) else len(current)
    part = (lambda a, s, e: a(s, e) if callable(a) else np.asarray(a[s:e], dtype=float))
    metadata = {**(CONDITIONS if conditions is None else conditions),
                "experiment": dict(id=experiment), "pipette": dict(number=pipette),
                "media": dict(experiment=experiment, pipette=pipette)}
    props = dict(schema="LDA-Studio/1", app_version="4.2.0-alpha.22", simulated=True, trial_type=trial,
                 trial_label=label, sample_rate=float(rate), start_sample=0, sample_count=n, end_sample=n,
                 created=created.isoformat(), start_time_estimate=created.isoformat(), integrity="ok",
                 file_status="completed", issues="", markers_json=json.dumps(list(markers)), gaps_json="[]",
                 metadata_json=json.dumps(metadata))
    if stage is not None:
        props["xe_stage_count"] = len(stage[0])
    props.update(root)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    channels = [("Raw", "Current", current, 1000., "Current", "pA")]
    if voltage:
        if measured is None:
            measured = lambda start, end: part(command, start, end) * .98 - 1.5
        channels.insert(0, ("Raw", "Voltage", measured, 100., "Voltage", "mV"))
    if command is not None:
        channels.append(("Command", "Voltage Command", command, 100., "Command", "mV"))
    with TdmsWriter(path) as writer:
        writer.write_segment([RootObject(props), GroupObject("Raw", {})])
        for start in range(0, n, chunk):
            end = min(n, start + chunk)
            writer.write_segment([ChannelObject(group, name, part(values, start, end) / scale, dict(
                channel_id=name, role=role, physical_unit=unit, scale=scale, offset=0., hw_range=10.,
                wf_increment=1 / rate)) for group, name, values, scale, role, unit in channels])
        if stage is not None:
            seconds, height = stage
            writer.write_segment([
                ChannelObject("XE Stage", "Elapsed", np.asarray(seconds, float), dict(unit_string="s")),
                ChannelObject("XE Stage", "Unix time", np.asarray(seconds, float) + created.timestamp(),
                              dict(unit_string="s")),
                ChannelObject("XE Stage", "Z", np.asarray(height, float), dict(unit_string="µm")),
                ChannelObject("XE Stage", "Status", ["ok"] * len(seconds)),
                ChannelObject("XE Stage", "Image", [""] * len(seconds))])
    stamp = created.timestamp() + n / rate
    os.utime(path, (stamp, stamp))
    return path


def staircase(rate=50_000, gohm=2.05, seconds=.2, noise=.5, seed=1):
    """IV staircase -100..100 mV with a decaying 2 nA transient after each step."""
    levels = np.arange(-100, 101, 20.)
    hold = int(rate * seconds)
    command = np.repeat(levels, hold)
    current = command / gohm + np.random.default_rng(seed).normal(0, noise, len(command))
    decay = np.exp(-np.arange(hold) / (rate * .0004))
    for i, step in enumerate(np.diff(np.r_[0., levels])):
        current[i * hold:(i + 1) * hold] += step * 20 * decay
    return command, current


def detection(rate=50_000, seconds=8., level=100., gohm=2.05, seed=2):
    """Constant holding voltage with a start transient and channel openings."""
    n = int(rate * seconds)
    rng = np.random.default_rng(seed)
    command = np.full(n, level)
    command[:int(rate * .02)] = 0
    current = command / gohm + rng.normal(0, 3, n)
    first = int(rate * .02)
    current[first:first + int(rate * .004)] += 2000 * np.exp(-np.arange(int(rate * .004)) / (rate * .0006))
    for start in rng.uniform(1, max(1.1, seconds - .5), int(seconds * 3)):
        a = int(start * rate)
        current[a:a + int(rng.uniform(.01, .15) * rate)] += 100
    return command, current


def build_experiment(root, name="SIM-A22", *, long_seconds=60):
    """Two pipettes with IV, detection, incomplete and zero-sample files. Returns {short name: path}."""
    root = Path(root)
    (root / name).mkdir(parents=True, exist_ok=True)
    (root / name / "experiment.json").write_text(json.dumps(dict(experiment=dict(id=name))), encoding="utf-8")
    paths = {}

    def add(key, pipette, filename, minute, volts, amps, **kw):
        folder = root / name / f"Pipette-{pipette:02d}"
        folder.mkdir(exist_ok=True)
        (folder / "pipette.json").write_text(json.dumps(dict(
            experiment_id=name, pipette=dict(number=pipette))), encoding="utf-8")
        paths[key] = write_recording(folder / filename, volts, amps, created=START + timedelta(minutes=minute),
                                     experiment=name, pipette=pipette, **kw)

    started = [dict(kind="protocol_start", run_id="1", sample=0, file_sample=0)]
    iv, i = staircase()
    seal = CONDITIONS | dict(peptide=dict(type="", concentration=""))
    add("seal", 1, "0000-IV-000-SIM.tdms", 1, *staircase(gohm=5.1, seed=5), trial="IV", conditions=seal,
        markers=started)
    add("short", 1, "0001-Detection-000-SIM.tdms", 3, *detection(seed=7), label="+100 mV")
    add("iv", 2, "0000-IV-000-SIM.tdms", 20, iv, i, trial="IV", markers=started)
    peptide = int(20.5 * 50_000)
    add("long", 2, "0001-Detection-000-SIM.tdms", 25, *detection(seconds=long_seconds), label="+100 mV",
        markers=[dict(kind="event", label="Peptide added", description="0.5 µM", sample=peptide,
                      file_sample=peptide)] if long_seconds > 21 else (),
        stage=(np.arange(0, long_seconds, 1.), 100 + np.arange(0, long_seconds, 1.) * .2))
    volts, amps = detection(seconds=3, seed=9)
    add("incomplete", 2, "0002-Detection-001-SIM.tdms", 30, volts, amps, label="+100 mV",
        file_status="completed_with_issues", integrity="incomplete", issues="DAQ fault")
    volts, amps = staircase(gohm=1.1, seed=11)
    keep = int(50_000 * .4)
    add("step", 2, "0003-IV-001-SIM.tdms", 32, np.repeat([0., 50.], keep),
        np.repeat([0., 50 / 1.1], keep) + np.random.default_rng(4).normal(0, .5, 2 * keep), trial="IV")
    return paths
