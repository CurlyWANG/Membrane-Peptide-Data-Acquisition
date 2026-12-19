"""Exercise the real root logging setup, isolated from pytest's capture handlers."""
import io
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from lda import paths
from lda.hang_watchdog import HangWatchdog


@pytest.fixture
def console(tmp_path, monkeypatch):
    root = logging.getLogger()
    level = root.level
    stream = io.StringIO()
    monkeypatch.setenv("LDA_HOME", str(tmp_path))
    try:
        yield stream
    finally:
        paths.shutdown_logging()
        root.setLevel(level)


def test_matches_synchronous_logging_and_does_not_duplicate(tmp_path, console, monkeypatch):
    root = logging.getLogger()
    log = logging.getLogger("lda.test")
    # Hold the timestamps fixed to compare the complete files byte for byte.
    def fixed_record(*args, **kwargs):
        record = logging.LogRecord(*args, **kwargs)
        record.created, record.msecs = 1700000000.125, 125
        return record

    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(sys, "stderr", console)
    monkeypatch.setattr(logging, "_logRecordFactory", fixed_record)

    def worker():
        log.warning("Low AO buffer margin %.1f ms", 1.25)
        try:
            raise ValueError("中文错误")
        except ValueError:
            log.exception("采集 %s", "失败")
            log.critical("Uncaught exception in thread %s", threading.current_thread().name,
                         exc_info=sys.exc_info(), stack_info=True)

    reference = tmp_path / "before.log"
    for queued in (False, True):
        if queued:
            path = paths.setup_logging()
            handlers = root.handlers[:]
            threads = threading.enumerate()
            assert paths.setup_logging(logging.DEBUG) == path
            assert root.handlers == handlers and root.level == logging.DEBUG
            assert threading.enumerate() == threads
        else:
            old = logging.FileHandler(reference, encoding="utf-8")
            old.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(threadName)-12s %(name)s: %(message)s"))
            root.addHandler(old)
            root.setLevel(logging.DEBUG)
        log.debug("开始 %d", 1)
        thread = threading.Thread(target=worker, name="DAQ")
        thread.start()
        thread.join()
        log.info("结束", stack_info=True)
        if queued:
            paths.shutdown_logging()
        else:
            root.removeHandler(old)
            old.close()
    assert path.read_bytes() == reference.read_bytes()
    assert console.getvalue() == reference.read_text(encoding="utf-8")
    assert console.getvalue().count("Traceback (most recent call last)") == 2


def wait_for(read, text):
    deadline = time.monotonic() + 2
    while text not in read():
        assert time.monotonic() < deadline, text
        time.sleep(.01)


def test_blocked_console_keeps_ui_acquisition_file_and_watchdog_live(tmp_path, console, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    write = console.write

    def blocked(text):
        entered.set()
        release.wait(8)
        return write(text)

    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    monkeypatch.setattr(sys, "stderr", console)
    monkeypatch.setattr(console, "write", blocked)
    monkeypatch.setattr(paths, "_CONSOLE_LIMIT", 2)
    path = paths.setup_logging()
    log = logging.getLogger("lda")
    try:
        log.info("first")
        assert entered.wait(1)
        assert threading.current_thread() is threading.main_thread()
        start = time.monotonic()
        log.info("UI")
        thread = threading.Thread(target=log.warning, args=("Low AO buffer margin",), name="DAQ")
        thread.start()
        thread.join(.5)
        assert not thread.is_alive() and time.monotonic() - start < .5
        for i in range(100):
            log.info("overflow %d", i)
        wait_for(lambda: path.read_text(encoding="utf-8"), "overflow 99")
        hang = tmp_path / "hang.log"
        with HangWatchdog(hang, lambda: "AI=501", timeout=.1):
            wait_for(lambda: hang.read_text(encoding="utf-8"), "test_blocked_console_keeps_ui")
            assert "AI=501" in hang.read_text()
    finally:
        release.set()
    wait_for(console.getvalue, "Low AO buffer margin")
    wait_for(lambda: path.read_text(encoding="utf-8"), "Console recovered after dropping 100 log records")
    log.info("recovered")
    paths.shutdown_logging(exit_code=0)
    text = path.read_text(encoding="utf-8")
    assert "UI" in text and "Low AO buffer margin" in text
    assert text.count("overflow ") == 100
    assert "Console dropped 100 log records" in text and "unconfirmed" not in text
    assert text.endswith("LDA exited normally (code 0)\n")
    assert "overflow" not in console.getvalue() and "recovered" in console.getvalue()


def test_blocked_file_does_not_delay_console_and_drains_on_exit(console, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    emit = logging.FileHandler.emit

    def blocked(handler, record):
        entered.set()
        release.wait(8)
        emit(handler, record)

    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    monkeypatch.setattr(sys, "stderr", console)
    monkeypatch.setattr(logging.FileHandler, "emit", blocked)
    path = paths.setup_logging()
    log = logging.getLogger("lda")
    try:
        log.info("first")
        assert entered.wait(1)
        for i in range(500):
            log.info("queued %d", i)
        wait_for(console.getvalue, "queued 499")
        assert path.stat().st_size == 0
    finally:
        release.set()
    paths.shutdown_logging(exit_code=0)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [line.split("lda: ")[1] for line in lines[1:-1]] == [f"queued {i}" for i in range(500)]
    assert lines[-1].endswith("LDA exited normally (code 0)")


@pytest.mark.parametrize("normal", [False, True])
def test_process_exits_and_drains_file_with_unread_stderr_pipe(tmp_path, normal):
    # Leave the pipe full through logging.shutdown and interpreter finalization.
    script = """
import logging, sys
from lda import paths
paths.setup_logging()
log = logging.getLogger("lda")
log.info("x" * 2000000)
for i in range(2000):
    log.info("message %d", i)
if sys.argv[1] == "True":
    paths.shutdown_logging(exit_code=0)
else:
    def uncaught(kind, exc, tb):
        log.critical("Uncaught exception", exc_info=(kind, exc, tb))
    sys.excepthook = uncaught
    raise RuntimeError("boom")
"""
    with subprocess.Popen([sys.executable, "-c", script, str(normal)], stderr=subprocess.PIPE,
                          cwd=Path(__file__).resolve().parents[1], env=dict(os.environ, LDA_HOME=str(tmp_path))) as proc:
        try:
            assert proc.wait(timeout=5) == (0 if normal else 1)
        finally:
            if proc.poll() is None:
                proc.kill()
    path, = (tmp_path / "logs").glob("*.log")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [line.split("lda: ")[1] for line in lines[1:2001]] == [f"message {i}" for i in range(2000)]
    summary = lines[-1 - int(normal)].split("Console dropped ")[1]
    assert int(summary.split()[0]) + int(summary.split(", ")[1].split()[0]) == 2002
    if normal:
        assert lines[-2][:23] <= lines[-1][:23]
        assert lines[-1].endswith("LDA exited normally (code 0)")
    else:
        assert lines[-2] == "RuntimeError: boom"


@pytest.mark.parametrize("error", [UnicodeEncodeError("ascii", "测", 0, 1, "non-ASCII"), ValueError("bad record")])
def test_console_bad_record_does_not_disable_later_output(console, monkeypatch, error):
    write = console.write

    def reject_one(text):
        if "测试" in text:
            raise error
        return write(text)

    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    monkeypatch.setattr(sys, "stderr", console)
    monkeypatch.setattr(console, "write", reject_one)
    path = paths.setup_logging()
    logging.info("测试")
    logging.info("still working")
    paths.shutdown_logging(exit_code=0)
    assert "still working" in console.getvalue()
    text = path.read_text(encoding="utf-8")
    assert "测试" in text and "unconfirmed" not in text
    assert "dropped 1 log record" in text


@pytest.mark.parametrize("unavailable", ["missing", "closed", "broken"])
def test_unavailable_console_does_not_count_pending(console, monkeypatch, unavailable):
    def fail(text):
        raise OSError("disconnected")

    if unavailable == "broken":
        monkeypatch.setattr(console, "write", fail)
    elif unavailable == "closed":
        console.close()
    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    monkeypatch.setattr(sys, "stderr", None if unavailable == "missing" else console)
    path = paths.setup_logging()
    logging.info("one")
    logging.info("two")
    paths.shutdown_logging(exit_code=0)
    text = path.read_text(encoding="utf-8")
    assert "one" in text and "two" in text
    assert "unconfirmed" not in text and "dropped" not in text


def test_shutdown_keeps_late_records_even_if_file_close_fails(console, monkeypatch):
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(sys, "stderr", console)
    path = paths.setup_logging()
    handler, = root.handlers
    close = handler.file.close
    removed = []
    unregister = paths.atexit.unregister

    def track_unregister(callback):
        removed.append(callback)
        unregister(callback)

    def worker(when):
        log = logging.getLogger("lda.shutdown")
        log.warning("warning %s", when)
        log.info("info %s", when)

    def run_worker(when):
        thread = threading.Thread(target=worker, args=(when,))
        thread.start()
        thread.join(2)
        assert not thread.is_alive()

    def broken_close():
        run_worker("during")
        close()
        raise OSError("disk full")

    monkeypatch.setattr(paths.atexit, "unregister", track_unregister)
    with monkeypatch.context() as patch:
        patch.setattr(handler.file, "close", broken_close)
        paths.shutdown_logging(exit_code=0)
    assert handler not in root.handlers and paths.shutdown_logging in removed
    run_worker("after")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0].endswith("LDA exited normally (code 0)")
    assert [line.split("lda.shutdown: ")[1] for line in lines[1:]] == [
        "warning during", "info during", "warning after", "info after"]
    assert "during" not in console.getvalue() and "after" not in console.getvalue()
    paths.setup_logging()
    logging.info("restart")
    paths.shutdown_logging()
    assert path.read_text(encoding="utf-8").count("restart") == 1


def test_malformed_message_reports_caller_and_arguments(console, monkeypatch):
    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    monkeypatch.setattr(sys, "stderr", console)
    path = paths.setup_logging()
    assert {"Log file", "Log console"} <= {thread.name for thread in threading.enumerate()}
    line = sys._getframe().f_lineno + 1
    logging.info("value=%d", "bad")
    paths.shutdown_logging()
    error = path.read_text(encoding="utf-8").splitlines()[0]
    assert "ERROR" in error and "value=%d" in error and "('bad',)" in error
    assert f"{__file__}:{line}" in error


def test_camera_worker_file_and_console_once(console, monkeypatch):
    from lda.hardware.cameras.direct_camera import DirectCameraClient

    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    monkeypatch.setattr(sys, "stderr", console)
    path = paths.setup_logging()
    camera = DirectCameraClient("simulated")
    try:
        camera.connect()
        camera.start_live()
        deadline = time.monotonic() + 5
        while camera.latest_frame() is None and time.monotonic() < deadline:
            time.sleep(.01)
    finally:
        camera.release()
    paths.shutdown_logging()
    for text in path.read_text(encoding="utf8"), console.getvalue():
        line, = [line for line in text.splitlines() if "OnNewImage event 1 " in line]
        assert "CameraWorker" in line and "nikon_backend: OnNewImage event 1 frame_number=0" in line


def test_qt_and_warnings_queue_while_stderr_blocked(console, monkeypatch, capfd):
    import warnings
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler, qWarning

    entered, release = threading.Event(), threading.Event()

    def blocked(text):
        entered.set()
        release.wait(5)
        return len(text)

    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    monkeypatch.setattr(sys, "stderr", console)
    monkeypatch.setattr(console, "write", blocked)
    original = warnings.showwarning
    path = paths.setup_logging(logging.DEBUG)
    callback = qInstallMessageHandler(None)
    qInstallMessageHandler(callback)
    try:
        qWarning("repeat %s")
        assert entered.wait(1)
        def produce():
            for _ in range(100):
                qWarning("repeat %s")
            for level in QtMsgType:
                callback(level, None, level.name)
            warnings.warn("python queued", RuntimeWarning)

        worker = threading.Thread(target=produce, daemon=True)
        worker.start()
        worker.join(1)
        assert not worker.is_alive()
        wait_for(lambda: path.read_text(), "python queued")
    finally:
        release.set()
        paths.shutdown_logging()
    assert warnings.showwarning is original
    assert "Qt fatal: QtFatalMsg\n" in capfd.readouterr().err
    lines = path.read_text().splitlines()
    assert sum("lda.qt: repeat %s" in line for line in lines) == 1
    assert sum("suppressed 100 repeats of repeat %s" in line for line in lines) == 1
    for kind, level in zip(QtMsgType, ("DEBUG", "WARNING", "ERROR", "CRITICAL", "INFO")):
        assert any(kind.name in line and level in line for line in lines)
    assert any("py.warnings" in line and "python queued" in line for line in lines)


def test_reentrant_warning_during_console_submission(tmp_path):
    script = """
import logging, warnings
from PySide6.QtCore import qWarning
from lda import paths
paths.setup_logging()
handler = next(h for h in logging.getLogger().handlers if isinstance(h, paths._LogQueue))
with handler.console.lock:
    qWarning("nested Qt")
    warnings.warn("nested Python")
paths.shutdown_logging()
"""
    proc = subprocess.run([sys.executable, "-c", script], env=dict(os.environ, LDA_HOME=str(tmp_path)),
                          capture_output=True, text=True, check=True, timeout=10)
    assert "nested Qt" in proc.stderr and "nested Python" in proc.stderr


def test_qfatal_reaches_fd2_before_process_abort(tmp_path):
    script = """
import sys
from PySide6.QtCore import qFatal
from lda import paths
sys.stderr = None  # Disable the asynchronous console to isolate the direct fd 2 write.
paths.setup_logging()
qFatal("fatal test marker")
"""
    env = dict(os.environ, LDA_HOME=str(tmp_path), PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    proc = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env,
                          capture_output=True, timeout=10)
    assert proc.returncode != 0
    # PySide6 can replace the Python argument with its own diagnostic before
    # dispatching QtFatalMsg. The handler must preserve whichever Qt supplied.
    assert any(line in proc.stderr.splitlines() for line in (
        b"Qt fatal: fatal test marker", b"Qt fatal: [A qFatal() call was made from Python code]"))


def test_qt_warning_summary_without_another_message(console, monkeypatch):
    from PySide6.QtCore import qWarning

    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    monkeypatch.setattr(sys, "stderr", console)
    monkeypatch.setattr(paths, "_QT_WARNING_WINDOW", .15)
    path = paths.setup_logging()
    for _ in range(4):
        qWarning("busy reader")
    wait_for(lambda: path.read_text(), "suppressed 3")
    qWarning("busy reader")
    qWarning("busy reader")
    paths.shutdown_logging()
    for text in path.read_text(), console.getvalue():
        assert text.count("lda.qt: busy reader\n") == 2
        assert text.count("suppressed 3") == 1
        assert text.count("suppressed 1") == 1
