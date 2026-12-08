import time


def test_stalled_ui_writes_stacks_and_current_progress(tmp_path):
    from lda.hang_watchdog import HangWatchdog
    path = tmp_path / "hang.log"
    with HangWatchdog(path, lambda: "AI=501 AO_submitted=480 TDMS_samples=450", timeout=.12) as watchdog:
        for _ in range(8):
            watchdog.heartbeat()
            time.sleep(.03)
        assert "UI heartbeat delayed" not in path.read_text()
        deadline = time.monotonic() + 2
        while "test_stalled_ui_writes" not in path.read_text() and time.monotonic() < deadline:
            time.sleep(.02)
        content = path.read_text()
        assert "UI heartbeat delayed" in content
        assert "AI=501 AO_submitted=480 TDMS_samples=450" in content
        assert "test_stalled_ui_writes" in content
