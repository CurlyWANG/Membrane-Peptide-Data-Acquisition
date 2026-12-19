import json
import queue
import socket
import threading
import time
from datetime import datetime, timezone

import numpy as np
import pytest
from nptdms import TdmsFile

from lda.hardware.sicm_link import MAGIC, SicmLink
from lda.storage.tdms_writer import TdmsSessionWriter


@pytest.mark.parametrize("loopback", [False, True], ids=["datagrams", "os-loopback"])
def test_discover_receive_resume_and_save(tmp_path, monkeypatch, loopback):
    if loopback:
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            server.bind(("127.0.0.1", 0))
        except PermissionError:
            server.close()
            pytest.skip("Local UDP sockets restricted by this runner")
        server.settimeout(2)
        port = server.getsockname()[1]
    else:
        port = 48271
        client_address = ("127.0.0.1", 35555)
        server_address = ("127.0.0.1", port)
        requests, replies = queue.Queue(), queue.Queue()

        class Endpoint:
            def __init__(self, address, inbox, outbox):
                self.address, self.inbox, self.outbox = address, inbox, outbox
            def recvfrom(self, size):
                try:
                    return self.inbox.get(timeout=1)
                except queue.Empty:
                    raise socket.timeout()
            def sendto(self, data, address):
                self.outbox.put((data, self.address))
            def close(self): pass
            def settimeout(self, timeout): pass
            def setsockopt(self, *args): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass

        server = Endpoint(server_address, requests, replies)
        client = Endpoint(client_address, replies, requests)
        monkeypatch.setattr(socket, "socket", lambda *args: client)
    session = "a" * 32
    now = time.time()
    def row(i):
        return dict(seq=i, wall_time=datetime.fromtimestamp(now + 0.1*i, timezone.utc).isoformat(),
                    stage_um=27116.2, status="decoded", image="image.png", axes={"Piezo Z": i / 100})
    def respond():
        for batch in [[row(10)], [row(10), row(11)], [row(14)]]:
            raw, client = server.recvfrom(512)
            assert raw.startswith(f"{MAGIC} GET ".encode())
            payload = dict(protocol=MAGIC, computer="SICM-LAB", session=session, rows=batch)
            server.sendto(json.dumps(payload).encode(), client)
    worker = threading.Thread(target=respond)
    worker.start()
    link = SicmLink("127.0.0.1", port)
    try:
        worker.join(5)
        deadline = time.monotonic() + 2
        while link.sequence < 14 and time.monotonic() < deadline:
            time.sleep(.01)
        assert link.peer_name == "SICM-LAB"
        assert link.sequence == 14
        assert link.status()[0] == "27116.2 µm"
        rows, error = link.window(now, now + 2)
        assert [r[6] for r in rows] == [10, 11, 14]
        assert "Missing 2" in error
        path = tmp_path / "sync.tdms"
        writer = TdmsSessionWriter(path, {}, [], [], 10000)
        writer.open()
        writer.write_stage(rows, now)
        writer.finalize({})
        with TdmsFile.open(path) as tdms:
            group = tdms["XE Stage"]
            np.testing.assert_allclose(group["Piezo Z"][:], [.1, .11, .14])
            assert list(group["Sequence"][:]) == [10, 11, 14]
    finally:
        link.close()
        server.close()


def test_clock_corrected_recording_and_position_events(tmp_path, monkeypatch):
    from lda.core.workstation import Workstation
    from lda.hardware.config import default_profile
    from lda.hardware.sicm_link import clock_sample

    # SICM clock is one second fast, paths take 5 ms each, server spends 2 ms on reply.
    timing = clock_sample(100, 101.005, 101.007, 100.012)
    assert timing == pytest.approx((1, .005))
    monkeypatch.setattr(SicmLink, "_start", lambda self: None)
    link = SicmLink(period_ms=100)
    session = "b" * 32
    rows = []
    for i, (motor, piezo) in enumerate([(18398.5, 5), (18398.5, 5), (18398.6, 5),
                                         (None, -1.25), (18398.6, -1.25)]):
        stamp = datetime.fromtimestamp(101.01 + .1*i, timezone.utc)
        rows.append(dict(seq=i+1, wall_time=stamp.isoformat(), stage_um=motor, period_ms=100,
                         status="decoded" if motor is not None else "INVALID", image="", axes={"Piezo Z": piezo}))
    packet = dict(session=session, latest=5, rows=rows)
    link._accept(packet, timing)
    link._accept(packet, timing)
    selected, _ = link.window(100, 100.3)
    assert [row[6] for row in selected] == [1, 2, 3]
    assert link.actual_hz == pytest.approx(10)
    out = tmp_path / "clock.tdms"
    writer = TdmsSessionWriter(out, {}, [], [], 50000)
    writer.open()
    writer.write_stage(selected, 100)
    writer.finalize({})
    with TdmsFile.open(out) as f:
        group = f["XE Stage"]
        np.testing.assert_allclose(group["Elapsed"][:], [.01,.11,.21])
        np.testing.assert_allclose(group["SICM Unix time"][:], [101.01,101.11,101.21])
        np.testing.assert_allclose(group["Clock half delay"][:], .005)
        np.testing.assert_allclose(group["Target capture period"][:], 100)
    ws = Workstation(default_profile(), data_root=tmp_path, library_dir=tmp_path / "lib")
    ws.recording.stage_trace = link
    ws.poll()
    ws.poll()
    events = [e for e in ws.experiment.events if e.get("axis")]
    assert [(e["axis"],e["previous_um"],e["position_um"],e["reader_sequence"]) for e in events] == [
        ("Motor Z",18398.5,18398.6,3), ("Piezo Z",5,-1.25,4)]
    assert datetime.fromisoformat(events[0]["wall_time"]).timestamp() == pytest.approx(100.21, abs=.001)
    # Same local-time notation as every other event (alpha.11 wrote stage events in UTC).
    local = datetime.fromtimestamp(100.21).astimezone().utcoffset()
    assert datetime.fromisoformat(events[0]["wall_time"]).utcoffset() == local
    assert events[0]["sicm_minus_daq_s"] == pytest.approx(1)


def test_clock_negotiation_polls_with_matched_nonce_and_selected_period(monkeypatch):
    monkeypatch.setattr(SicmLink, "_start", lambda self: None)
    link = SicmLink("127.0.0.1", period_ms=100)
    address = ("127.0.0.1", link.port)
    class Reader:
        requests = []

        def sendto(self, data, target):
            assert target == address
            self.requests.append(data.decode().split())

        def recvfrom(self, size):
            fields = self.requests[-1]
            remote = time.time() + 1
            stamp = datetime.fromtimestamp(remote, timezone.utc).isoformat()
            packet = dict(protocol=MAGIC, computer="SICM", session="a"*32, timing=1, latest=1,
                          rows=[dict(seq=1, wall_time=stamp, stage_um=5, status="decoded",
                                     image="", axes={}, period_ms=100)])
            if len(self.requests) == 1:
                assert len(fields) == 4  # discovery stays compatible with the original reader
            else:
                assert len(fields[4]) == 16 and fields[5] == "100"
                packet.update(rx=stamp, tx=stamp, nonce=fields[4])
                link.close()
            return json.dumps(packet).encode(), address

    link._poll(Reader())
    assert len(link._rows) == 1
    assert link.latest()[7].offset == pytest.approx(1, abs=.05)
    assert link.latest()[0] == pytest.approx(time.time(), abs=.1)


def test_long_history_releases_observations_without_losing_windows(monkeypatch):
    monkeypatch.setattr(SicmLink, "_start", lambda self: None)
    link = SicmLink(period_ms=100)
    changes = []
    for first in range(1, 4097, 64):
        rows = [dict(seq=i, wall_time=datetime.fromtimestamp(i / 10, timezone.utc).isoformat(),
                     stage_um=10 if i < 513 else 11, status="decoded", image=f"{i}.png",
                     axes={"Piezo Z": 1.5}, period_ms=100) for i in range(first, first + 64)]
        link._accept(dict(session="a" * 32, rows=rows), (.25, .002))
        changes.extend(link.position_changes())
    assert len(link._rows) < 1024
    assert [(row[6], axis, old, new) for row, axis, old, new in changes] == [(513, "Motor Z", 10, 11)]
    assert link.latest()[6] == 4096
    assert link.actual_hz == pytest.approx(10)
    for first, stop in [(510, 516), (1, 4097), (3580, 4097), (1, 2)]:
        saved, error = link.window(first / 10 - .25, stop / 10 - .25)
        assert not error
        assert [r[6] for r in saved] == list(range(first, stop))
        assert saved[0][3:6] == (f"{first}.png", {"Piezo Z": 1.5}, "a" * 32)
        assert saved[0][7].source_time == first / 10
        assert saved[0][7].half_delay == .002


def test_stage_window_repeated_and_out_of_order_timestamps():
    from lda.hardware.xe_stage import StageBuffer

    trace = StageBuffer()
    rows = [(i * 7 % 23, 1.0, "decoded", str(i)) for i in range(1536)]
    for first in range(0, len(rows), 64):
        with trace._changed:
            trace._append_rows(rows[first:first + 64])
        list(trace.position_changes())
    trace.close()
    assert trace._history and trace._rows
    for start, end in [(0, 1), (22, 23), (11, 15), (0, 23), (7, 7), (23, 30)]:
        selected, error = trace.window(start, end)
        assert not error
        assert selected == [row for row in rows if start <= row[0] < end]
