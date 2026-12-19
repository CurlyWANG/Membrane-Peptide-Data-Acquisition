"""Read the XE preview's append-only CSV without blocking UI or DAQ threads."""
import csv
import math
import pickle
import threading
import time
import zlib
from datetime import datetime
from pathlib import Path


class StageBuffer:
    def __init__(self):
        self._history = []
        self._rows = []
        self._event_cursor = 0
        self._event_session = None
        self._positions = {}
        self._connected_at = time.time()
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

    def _append_rows(self, rows):
        """Producer holds _changed. Keep unseen events and the 11-point rate window live."""
        self._rows.extend(rows)
        # Recordings (including pre-record and delayed finalization) can still
        # request old observations. Pack consumed batches on the reader thread
        # so the cyclic collector needn't traverse every row and timing object.
        batch = 512
        while self._event_cursor >= batch and len(self._rows) >= batch + 11:
            block = self._rows[:batch]
            stamps = [row[0] for row in block]
            data = zlib.compress(pickle.dumps(block), level=1)
            self._history.append((min(stamps), max(stamps), data))
            del self._rows[:batch]
            self._event_cursor -= batch

    def window(self, start, end):
        # Allow the preview to finish decoding and appending its last capture.
        with self._changed:
            self._changed.wait_for(lambda: self._checked >= end + 0.5 or self._stop.is_set(), timeout=0.8)
            blocks = [data for lo, hi, data in self._history if lo < end and hi >= start]
            recent, error = self._rows.copy(), self._error
        # Decode outside the producer lock. Only our own in-memory batches
        # reach loads, never bytes from the network or a file.
        rows = []
        for data in blocks:
            rows.extend(row for row in pickle.loads(zlib.decompress(data)) if start <= row[0] < end)
        rows.extend(row for row in recent if start <= row[0] < end)
        return rows, error

    def position_changes(self):
        with self._changed:
            rows = self._rows[self._event_cursor:]
            self._event_cursor = len(self._rows)
        for row in rows:
            session = row[5] if len(row) >= 7 else None
            if session != self._event_session:
                self._positions.clear()
                self._event_session = session
            values = {}
            if row[2] == "decoded":
                values["Motor Z"] = row[1]
            if len(row) > 4:
                values.update(row[4])
            for axis, value in values.items():
                if not math.isfinite(value):
                    continue
                old = self._positions.get(axis)
                self._positions[axis] = value
                if old is not None and old != value and (session or row[0] >= self._connected_at):
                    yield row, axis, old, value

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
                                self._append_rows([(stamp.timestamp(), value, row["status"], row["image"], axes)])
                        offset = stream.tell()
                error = ""
            except (OSError, ValueError, csv.Error) as exc:
                error = str(exc)
            with self._changed:
                self._error = error
                self._checked = time.time()
                self._changed.notify_all()
            self._stop.wait(0.1)
