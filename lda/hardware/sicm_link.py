"""Discover an opt-in XE reader on the local network and receive position telemetry."""
import json
import math
import socket
import time
from datetime import datetime

from .xe_stage import StageBuffer

PORT = 48271
MAGIC = "LDA-XE/1"


class SicmLink(StageBuffer):
    def __init__(self, broadcast="255.255.255.255", port=PORT):
        super().__init__()
        self.path = "SICM auto-discovery"
        self.broadcast = broadcast
        self.port = port
        self.host = ""
        self.peer_name = ""
        self.session = ""
        self.sequence = 0
        self.gaps = []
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
            sock.sendto(request.encode("ascii"), (self.host or self.broadcast, self.port))
            try:
                data, (address, port) = sock.recvfrom(65535)
            except socket.timeout:
                missed += 1
                if missed >= 3:
                    self.host = ""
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
                self._accept(packet)
            except (KeyError, ValueError, TypeError, OverflowError, AttributeError) as exc:
                with self._changed:
                    self._error = f"Invalid reply from {address}: {exc}"
                continue
            self.peer_name, self.host = name, address
            self.path = f"{name} ({address}) / {self.session}"
            missed = 0
            self._stop.wait(0.1)

    def _accept(self, packet):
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
            if missing:
                gaps.append((stamp.timestamp(), missing))
            pending.append((stamp.timestamp(), z, status, str(item["image"]), axes, session, index))
            seq = index
        with self._changed:
            self._rows.extend(pending)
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
