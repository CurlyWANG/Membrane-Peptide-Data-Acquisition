"""Read the XE preview's append-only CSV without blocking UI or DAQ threads."""
import csv
import math
import threading
import time
from datetime import datetime
from pathlib import Path


class StageBuffer:
    def __init__(self):
        self._rows = []
        self._changed = threading.Condition()
        self._stop = threading.Event()
        self._checked = 0.0
        self._error = ""

    def _start(self):
        self._thread = threading.Thread(target=self._run, name="XE stage trace", daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()

    def status(self):
        with self._changed:
            if self._error:
                return "Read error", self._error
            if not self._rows:
                return "Waiting", str(self.path)
            stamp, value, status = self._rows[-1][:3]
        age = time.time() - stamp
        if abs(age) > 3:
            return "Stale / check clocks", str(self.path)
        return (f"{value:.1f} µm" if status == "decoded" else "Invalid"), status

    def window(self, start, end):
        # Allow the preview to finish decoding and appending its last capture.
        with self._changed:
            self._changed.wait_for(lambda: self._checked >= end + 0.5 or self._stop.is_set(), timeout=0.8)
            return [row for row in self._rows if start <= row[0] < end], self._error

    def latest(self):
        with self._changed:
            return self._rows[-1] if self._rows else None


class StageTrace(StageBuffer):
    def __init__(self, path):
        super().__init__()
        self.path = Path(path)
        self._start()

    def _run(self):
        offset = 0
        fields = None
        while not self._stop.is_set():
            try:
                with self.path.open("rb") as stream:
                    if stream.seek(0, 2) < offset:
                        raise ValueError("Trace was replaced. Reconnect to the new file.")
                    stream.seek(offset)
                    while not self._stop.is_set():
                        line = stream.readline()
                        if not line.endswith(b"\n"):
                            break
                        values = next(csv.reader([line.decode("utf-8-sig")]))
                        if fields is None:
                            if not {"wall_time", "stage_um", "status", "image"}.issubset(values):
                                raise ValueError("Select trace.csv created by XE Stage preview.")
                            fields = values
                        else:
                            row = dict(zip(fields, values, strict=True))
                            stamp = datetime.fromisoformat(row["wall_time"])
                            if stamp.tzinfo is None:
                                raise ValueError("Missing capture time zone")
                            value = math.nan
                            if row["status"] == "decoded":
                                value = float(row["stage_um"])
                                if not math.isfinite(value):
                                    raise ValueError("Invalid decoded position")
                            axes = {"Piezo Z": float(row["Piezo Z"])} if row.get("Piezo Z") else {}
                            with self._changed:
                                self._rows.append((stamp.timestamp(), value, row["status"], row["image"], axes))
                        offset = stream.tell()
                error = ""
            except (OSError, ValueError, csv.Error) as exc:
                error = str(exc)
            with self._changed:
                self._error = error
                self._checked = time.time()
                self._changed.notify_all()
            self._stop.wait(0.1)
