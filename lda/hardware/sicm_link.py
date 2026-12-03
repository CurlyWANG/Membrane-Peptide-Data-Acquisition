"""Discover an opt-in XE reader on the local network and receive position telemetry."""
import json
import math
import secrets
import socket
import time
from collections import deque
from datetime import datetime
from typing import NamedTuple

from .xe_stage import StageBuffer

PORT = 48271
MAGIC = "LDA-XE/1"


CAPTURE_PERIODS = (1000, 400, 200, 100)


class CaptureTiming(NamedTuple):
    source_time: float
    offset: float        # SICM clock minus acquisition clock (seconds)
    half_delay: float    # timestamp-exchange uncertainty estimate, excludes display latency
    period_ms: int


def clock_sample(sent, remote_rx, remote_tx, received):
    processing = remote_tx - remote_rx
    delay = received - sent - processing
    if processing < 0 or delay < -0.002 or received < sent:
        raise ValueError("Clock changed during timing exchange")
    offset = ((remote_rx - sent) + (remote_tx - received)) / 2
    return offset, max(delay, 0) / 2


class SicmLink(StageBuffer):
    alignment = "DAQ wall-clock estimate; per-row SICM offset subtracted where finite"

    def __init__(self, broadcast="255.255.255.255", port=PORT, period_ms=200):
        super().__init__()
        self.path = "SICM auto-discovery"
        self.broadcast = broadcast
        self.port = port
        self.host = ""
        self.peer_name = ""
        self.session = ""
        self.sequence = 0
        self.gaps = []
        self.period_ms = period_ms if period_ms in CAPTURE_PERIODS else 200
        self._clock_samples = deque()
        self._timing_peer = None
        self.clock_detail = "Waiting for reader clock"
        self.actual_hz = None
        self.direct = broadcast != "255.255.255.255"
        self._error = f"Connecting to {broadcast}" if self.direct else "Searching for SICM reader"
        self._start()

    def status(self):
        with self._changed:
            if self._error:
                return self._error, self.path
        return super().status()

    def _run(self):
        while not self._stop.is_set():
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    sock.settimeout(1.3)
                    self._poll(sock)
            except OSError as exc:
                with self._changed:
                    self._error = f"Network error: {exc}"
                self._stop.wait(1)

    def _poll(self, sock):
        missed = 0
        while not self._stop.is_set():
            request = f"{MAGIC} GET {self.session or '-'} {self.sequence}"
            nonce = secrets.token_hex(8) if self._timing_peer == self.host and self.host else ""
            if nonce:
                request += f" {nonce} {self.period_ms}"
            sent = time.time()
            tick = time.monotonic()
            sock.sendto(request.encode("ascii"), (self.host or self.broadcast, self.port))
            try:
                data, (address, port) = sock.recvfrom(65535)
                received = time.time()
                elapsed = time.monotonic() - tick
            except socket.timeout:
                missed += 1
                if missed >= 3:
                    self.host = ""
                    self._timing_peer = None
                    self._clock_samples.clear()
                    with self._changed:
                        if self.direct:
                            self._error = f"No reply from {self.broadcast}:{self.port}"
                        else:
                            self._error = "Reconnecting" if self.peer_name else "Searching"
                continue
            if port != self.port or (self.direct and address != self.broadcast) or (self.host and address != self.host):
                continue
            try:
                packet = json.loads(data)
                if not isinstance(packet, dict) or packet.get("protocol") != MAGIC:
                    continue
                name = packet["computer"]
                if not isinstance(name, str) or not name or (self.peer_name and self.peer_name != name):
                    continue
                timing = None
                if packet.get("timing") == 1:
                    if not nonce:
                        self.host = self._timing_peer = address
                        self.peer_name = name
                        continue
                    if packet.get("nonce") != nonce:
                        continue
                    if abs(received - sent - elapsed) > .02:
                        self._clock_samples.clear()
                        raise ValueError("Acquisition clock changed; retrying")
                    rx = datetime.fromisoformat(packet["rx"]).timestamp()
                    tx = datetime.fromisoformat(packet["tx"]).timestamp()
                    estimate = clock_sample(sent, rx, tx, received)
                    timing = self._select_clock(packet["session"], estimate)
                self._accept(packet, timing)
            except (KeyError, ValueError, TypeError, OverflowError, AttributeError) as exc:
                with self._changed:
                    self._error = f"Invalid reply from {address}: {exc}"
                continue
            self.peer_name, self.host = name, address
            self.path = f"{name} ({address}) / {self.session}"
            missed = 0
            self._stop.wait(0.1)

    def _select_clock(self, session, estimate):
        # Prefer recent low-delay exchanges; discard estimates from before a clock step.
        now = time.monotonic()
        history = self._clock_samples
        if history:
            _, old, uncertainty = min(history, key=lambda s: s[2])
            if session != self.session or abs(estimate[0] - old) > uncertainty + estimate[1] + .02:
                history.clear()
        while history and history[0][0] < now - 15:
            history.popleft()
        history.append((now, *estimate))
        return min(history, key=lambda s: s[2])[1:]

    def _accept(self, packet, timing=None):
        session = packet["session"]
        if not isinstance(session, str) or len(session) != 32 or not all(c in "0123456789abcdef" for c in session):
            raise ValueError("Unknown reader session")
        seq = self.sequence if session == self.session else 0
        pending = []
        gaps = []
        for item in packet["rows"]:
            index = int(item["seq"])
            if index <= seq:
                continue
            missing = index - seq - 1 if seq else 0
            stamp = datetime.fromisoformat(item["wall_time"])
            if stamp.tzinfo is None:
                raise ValueError("Missing time zone")
            status = str(item["status"])
            z = float(item["stage_um"]) if status == "decoded" else math.nan
            if status == "decoded" and not math.isfinite(z):
                raise ValueError("Invalid Z")
            axes = {}
            for axis, value in item.get("axes", {}).items():
                if axis == "Piezo Z" and value is not None and math.isfinite(float(value)):
                    axes[axis] = float(value)
            raw = stamp.timestamp()
            offset, uncertainty = timing if timing is not None else (math.nan, math.nan)
            aligned = raw - offset if timing is not None else raw
            if missing:
                gaps.append((aligned, missing))
            info = CaptureTiming(raw, offset, uncertainty, int(item.get("period_ms", 0)))
            pending.append((aligned, z, status, str(item["image"]), axes, session, index, info))
            seq = index
        with self._changed:
            self._rows.extend(pending)
            recent = self._rows[-11:]
            first, last = (recent[0], recent[-1]) if recent else (None, None)
            self.actual_hz = None
            if len(recent) >= 2 and first[5] == last[5] and last[7].source_time > first[7].source_time:
                self.actual_hz = (last[6] - first[6]) / (last[7].source_time - first[7].source_time)
            self.clock_detail = ("Legacy reader: clocks uncorrected" if timing is None else
                                 f"SICM minus DAQ: {1000 * timing[0]:+.1f} ms, "
                                 f"half round trip: {1000 * timing[1]:.1f} ms")
            self.session, self.sequence = session, seq
            self.gaps.extend(gaps)
            self._error = ""
            if seq >= int(packet.get("latest", seq)):
                self._checked = time.time()
            self._changed.notify_all()

    def window(self, start, end):
        rows, error = super().window(start, end)
        with self._changed:
            missing = sum(count for stamp, count in self.gaps if start <= stamp < end)
        if missing:
            error = f"{error} Missing {missing} network observation(s) before recovery.".strip()
        return rows, error
