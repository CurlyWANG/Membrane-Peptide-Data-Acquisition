"""Welch spectra from calibrated samples and hardware-timed noise checks."""
import json
import tempfile
from pathlib import Path

import numpy as np
from scipy.signal import welch

from ..protocols.models import Protocol, Segment
from ..storage.tdms_reader import RecordingFile


def spectrum(samples, rate, segment):
    if samples.size < 64 or not np.isfinite(samples).all():
        raise ValueError("Need at least 64 continuous, finite samples.")
    segment = min(segment, samples.size)
    overlap = segment // 2
    if np.all(samples == samples[0]):
        freq = np.fft.rfftfreq(segment, 1 / rate)
        power = np.zeros_like(freq)
    else:
        freq, power = welch(samples, fs=rate, window="hann", nperseg=segment,
                            noverlap=overlap, detrend="constant", scaling="density")
    count = 1 + (samples.size - segment) // (segment - overlap)
    return freq, power, count


def noise_protocol(channel, groups, settle):
    segments = []
    for voltage, seconds in groups:
        if settle:
            segments.append(Segment("hold", {"level": voltage, "duration": settle}))
        segments.append(Segment("hold", {"level": voltage, "duration": seconds}))
    return Protocol(name="PSD noise check", output_channel=channel, segments=segments,
                    record=True, trial_type="PSD", end_behavior="zero")


def export_check(path, run, channel_id, groups, settle, stage="Membrane baseline"):
    """Publish the entire set together, after the raw file has closed."""
    folder = path.parent / "PSD"
    folder.mkdir(exist_ok=True)
    target = folder / path.stem
    with RecordingFile(path) as rec, tempfile.TemporaryDirectory(dir=folder) as tmp:
        if rec.status != "completed" or run.program.aborted or run.start_sample is None:
            raise ValueError("Interrupted or incomplete noise check.")
        channel = next(c for c in rec.channels if c.group == "Raw" and c.props["channel_id"] == channel_id)
        recording_metadata = rec.json_prop("metadata_json", {})
        amp = recording_metadata.get("amplifier", {})
        monitor = next((c for c in rec.channels if c.group == "Raw" and
                        c.props["channel_id"] == amp.get("vmon_channel") and c.unit == "mV"), None)
        pos = run.start_sample - rec.start_sample
        files = []
        for index, (voltage, seconds) in enumerate(groups, 1):
            pos += round(settle * rec.rate)
            end = pos + round(seconds * rec.rate)
            if pos < 0 or end > channel.length:
                raise ValueError("Recording does not cover every noise group.")
            # Average contiguous batches of Welch segments, retaining the same
            # half-segment overlap across batch boundaries as a single Welch call.
            length = end - pos
            segment = min(16384, length)
            hop = segment - segment // 2
            count = 1 + (length - segment) // hop
            power = np.zeros(segment // 2 + 1)
            for first in range(0, count, 32):
                n = min(32, count - first)
                begin = pos + first * hop
                samples = rec.read(channel, begin, begin + segment + (n - 1) * hop)
                freq, batch, _ = spectrum(samples, rec.rate, segment)
                power += batch * (n / count)
            used = (count - 1) * hop + segment
            if used < length and not np.isfinite(rec.read(channel, pos + used, end)).all():
                raise ValueError("Non-finite samples in recording window.")
            vm = None
            if monitor:
                total = sum(rec.read(monitor, s, min(s + 500000, end)).sum()
                            for s in range(pos, end, 500000))
                vm = float(total / length) if np.isfinite(total) else None
            name = f"{index:02d}_{voltage:+g}mV.csv"
            np.savetxt(Path(tmp) / name, np.column_stack((freq, power)), delimiter=",",
                       header=f"frequency_Hz,PSD_{channel.unit}^2_per_Hz", comments="")
            files.append(dict(file=name, voltage_mV=voltage, duration_s=seconds,
                              first_sample=pos + rec.start_sample, samples=length, monitor_mean_mV=vm,
                              df_Hz=freq[1], averages=count))
            pos = end
        acquisition = recording_metadata.get("acquisition", {})
        metadata = dict(experiment=recording_metadata.get("experiment", {}).get("id"), stage=stage, simulated=rec.simulated, time=rec.props.get("finalized", ""),
                        filter_khz=acquisition.get("filter_khz"), source=path.name, channel=channel_id, unit=channel.unit,
                        rate_Hz=rec.rate, settle_s=settle, window="hann", overlap="50%",
                        groups=files)
        (Path(tmp) / "groups.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        Path(tmp).rename(target)
    return target
