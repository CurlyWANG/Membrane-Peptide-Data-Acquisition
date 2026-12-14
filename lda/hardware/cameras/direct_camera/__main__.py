import argparse
import csv
import json
import time
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from .client import DirectCameraClient


def distribution(values):
    if not values:
        return {}
    return dict(zip(("min", "median", "p95", "max"), np.percentile(values, [0, 50, 95, 100]).tolist()),
                mean=float(np.mean(values)))


def statistics(out, records, invalid):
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
                gaps += int(number != previous[0]+1)
                missing += max(0, number-previous[0]-1)
            previous = number, arrival
            reads.append(elapsed/1e6)
            writer.writerow([number, arrival, interval, reads[-1]])
    return dict(frames=len(records), invalid=invalid, gaps=gaps, missing=missing,
                fps=1000*len(intervals)/sum(intervals) if sum(intervals) else 0,
                interval_ms=distribution(intervals), read_ms=distribution(reads))


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--backend", choices=["nikon", "simulated"], default="nikon")
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--exposure-ms", type=float)
    parser.add_argument("--gain", type=float)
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

        try:
            record("initial", camera.connect())
            if args.exposure_ms is not None:
                record("exposure", camera.set_exposure_ms(args.exposure_ms))
            if args.gain is not None:
                record("gain", camera.set_gain(args.gain))
            if args.auto:
                record("auto", camera.set_auto(True))
            for bits in (8, 16):
                pixels = camera.snapshot(bits)
                Image.fromarray(pixels).save(out / f"Y{bits}.tiff")
            camera.start_live()
            deadline = time.monotonic() + args.seconds
            while time.monotonic() < deadline:
                if camera.last_error:
                    raise RuntimeError(camera.last_error)
                time.sleep(.02)
            record("live", statistics(out, **camera.stop_live()))
            if not summary["live"]["frames"]:
                raise RuntimeError("no live frames")
        except Exception as exc:
            record("error", str(exc))
        finally:
            try:
                camera.release()
            except Exception as exc:
                record("release_error", str(exc))
            record("cleanup", camera.cleanup_report)
            (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False,
                                                          default=str), encoding="utf8")
    return int(any(key.endswith("error") for key in summary) or "error" in camera.cleanup_report)


if __name__ == "__main__":
    raise SystemExit(main())
