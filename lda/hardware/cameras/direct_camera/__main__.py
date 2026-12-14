import argparse
import csv
import json
import time
import sys
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from .client import DirectCameraClient
from .values import nis_gain_candidate


def distribution(values):
    if not values:
        return {}
    return dict(zip(("min", "median", "p95", "max"), np.percentile(values, [0, 50, 95, 100]).tolist()),
                mean=float(np.mean(values)))


def statistics(out, records, invalid, **details):
    event_numbers = details.get("frame_number_source") == "event"
    intervals, reads = [], []
    gaps = missing = 0
    previous = None
    with (out / "intervals.csv").open("w", newline="", encoding="utf8") as file:
        writer = csv.writer(file)
        writer.writerow(["number", "arrival_ns", "interval_ms", "read_ms"])
        for number, arrival, elapsed in records:
            interval = None
            if previous:
                interval = (arrival-previous[1])/1e6
                intervals.append(interval)
                if event_numbers:
                    gaps += int(number != previous[0]+1)
                    missing += max(0, number-previous[0]-1)
            previous = number, arrival
            reads.append(elapsed/1e6)
            writer.writerow([number, arrival, interval, reads[-1]])
    return dict(frames=len(records), invalid=invalid, **details,
                gaps=gaps if event_numbers else None, missing=missing if event_numbers else None,
                fps=1000*len(intervals)/sum(intervals) if sum(intervals) else 0,
                interval_ms=distribution(intervals), read_ms=distribution(reads))


def gain_table(camera, info):
    original = info["gain"]
    if original is None:
        raise RuntimeError("gain unsupported")
    if "gain_range" in info:
        lo, hi = info["gain_range"]
        steps = range(int(lo), int(hi) + 1)
    else:
        steps = sorted(raw for _, raw in info["gain_options"])
    rows = []
    try:
        for step in steps:
            current = camera.set_gain(step)
            candidate = nis_gain_candidate(dict(info, gain=step))
            multiplier = current.get("gain_multiplier")
            matches = None
            if candidate is not None:
                if current["gain"] != step:
                    matches = False
                elif multiplier is not None:
                    matches = multiplier == candidate
            rows.append(dict(requested=step, gain_step=current["gain"],
                             gain_display=current.get("gain_display"),
                             DetailedGain=current.get("DetailedGain"),
                             DetailedTime=current.get("DetailedTime"),
                             nis_candidate=candidate, nis_match=matches))
    finally:
        try:
            restored = camera.set_gain(original)
        except Exception as exc:
            raise RuntimeError(f"gain restore failed for step {original}: {exc}") from exc
        if restored["gain"] != original:
            raise RuntimeError(f"gain restore failed: expected {original}, got {restored['gain']}")
    return rows


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--backend", choices=["nikon", "simulated"], default="nikon")
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--exposure-ms", type=float)
    parser.add_argument("--gain", type=int)
    parser.add_argument("--gain-table", action="store_true")
    parser.add_argument("--auto", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    out = args.out or Path("direct_camera_check") / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out.mkdir(parents=True, exist_ok=True)
    camera = DirectCameraClient(args.backend, diagnostics=True)
    summary = {"backend": args.backend, "seconds": args.seconds}
    with (out / "log.txt").open("w", encoding="utf8") as log:
        def record(key, value):
            summary[key] = value
            line = f"{key} = {json.dumps(value, ensure_ascii=False, default=str)}"
            print(line, file=log, flush=True)
            print(line, flush=True)
            return value

        def failure(step, exc):
            detail = str(exc).strip() or repr(exc)
            if "error" not in summary:
                summary.update(error_step=step, error=detail)
            else:
                summary["release_error"] = detail
            print(f"error_step = {step}", file=log)
            traceback.print_exc(file=log)
            print(f"{step} failed: {detail.splitlines()[-1]}", flush=True)
            print(f"Log: {(out / 'log.txt').resolve()}", flush=True)

        step = "connect"
        try:
            info = camera.connect()
            record("sdk_properties", info.pop("sdk_properties", {}))
            record("contrast_candidates", info.pop("contrast_candidates", {}))
            record("probe_params", info.pop("probe_params", {}))
            record("initial", info)
            if args.gain_table:
                step = "gain_table"
                rows = record("gain_table", gain_table(camera, info))
                matches = [row["nis_match"] for row in rows]
                record("gain_table_matches_nis", False if False in matches else
                       True if matches and all(matches) else None)
            if args.exposure_ms is not None:
                step = "set_exposure"
                info = record("exposure", camera.set_exposure_ms(args.exposure_ms))
            if args.gain is not None:
                step = "set_gain"
                info = record("gain", camera.set_gain(args.gain))
            if args.auto:
                step = "set_auto"
                info = record("auto", camera.set_auto(True))
            metadata = {key: info.get(key) for key in ("exposure_display", "exposure_raw", "exposure_ms", "contrast")}
            metadata.update({k: info[k] for k in ("gain", "gain_step", "gain_display", "gain_multiplier")
                             if k in info})
            for bits in (8, 16):
                step = f"snapshot_y{bits}"
                pixels = camera.snapshot(bits)
                Image.fromarray(pixels).save(out / f"Y{bits}.tiff", description=json.dumps(metadata))
            step = "live"
            camera.start_live()
            deadline = time.monotonic() + args.seconds
            while time.monotonic() < deadline:
                if camera.last_error:
                    raise RuntimeError(camera.last_error)
                time.sleep(.02)
            live = record("live", statistics(out, **camera.stop_live()))
            frames, invalid = live["frames"], live["invalid"]
            if not frames or invalid * 10 > frames + invalid:
                reason = live["first_invalid_reason"] or "no image events"
                raise RuntimeError(f"Live frames={frames}, invalid={invalid}, "
                                   f"reasons={live['invalid_reasons']}, first={reason}")
        except Exception as exc:
            if step == "live" and camera.failed_live_stats is not None:
                record("live", statistics(out, **camera.failed_live_stats))
            failure(step, exc)
        finally:
            try:
                camera.release()
                if "error" in camera.cleanup_report:
                    raise RuntimeError(camera.cleanup_report["error"])
            except Exception as exc:
                failure("release", exc)
            record("connect_timing", camera.connect_timing)
            record("cleanup", camera.cleanup_report)
            record("event_errors", camera.event_errors)
            record("first_event_error", camera.first_event_error)
            (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False,
                                                          default=str), encoding="utf8")
    return int("error" in summary or "error" in camera.cleanup_report)


if __name__ == "__main__":
    raise SystemExit(main())
