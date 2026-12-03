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
