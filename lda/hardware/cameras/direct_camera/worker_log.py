"""Bounded, one-way camera logs, independent of control replies and heartbeats."""
import json
import logging
from multiprocessing.shared_memory import SharedMemory
import threading

_LIMIT = 65536
_SLOTS = 64


class Forward(logging.Handler):
    def __init__(self, channel):
        super().__init__()
        self.setFormatter(logging.Formatter())
        name, self.free, self.ready = channel
        # Open inside run(), where attachment errors can fall back to stderr.
        self.memory = SharedMemory(name)
        self.slot = self.dropped = 0

    def _send(self, fields):
        data = json.dumps(fields).encode("ascii") + b"\0"
        if len(data) > _LIMIT or not self.free.acquire(False):
            return False
        # Handler locking serializes producers. Only publish complete records.
        start = self.slot * _LIMIT
        self.memory.buf[start:start + len(data)] = data
        self.slot = (self.slot + 1) % _SLOTS
        self.ready.release()
        return True

    def emit(self, record):
        # Freeze exceptions here. Never send COM objects or pickle log arguments.
        try:
            sent = self._send((self.dropped, record.name, record.levelno, record.created,
                               record.msecs, self.format(record)))
        except Exception:
            sent = False  # logging.handleError could block on stderr inside an SDK callback.
        self.dropped = 0 if sent else self.dropped + 1

    def report_drops(self):
        if self.dropped and self.lock.acquire(False):
            try:
                if self.dropped and self._send((self.dropped,)):
                    self.dropped = 0
            except Exception:
                return  # Keep the count and retry later without interrupting the pump.
            finally:
                self.release()


def _receive(memory, free, ready, stopped, console):
    slot = 0
    try:
        while True:
            if not ready.acquire(timeout=.1):
                if not stopped.is_set():
                    continue
                # The child may have published between the timeout and its exit.
                if not ready.acquire(False):
                    return
            start = slot * _LIMIT
            data = bytes(memory.buf[start:start + _LIMIT]).split(b"\0", 1)[0]
            slot = (slot + 1) % _SLOTS
            free.release()
            dropped, *fields = json.loads(data)
            if dropped:
                logging.getLogger(__name__).warning("Camera worker dropped %d log records", dropped)
            if fields:
                name, level, created, msecs, text = fields
                record = logging.LogRecord(name, level, "", 0, text, (), None)
                record.created, record.msecs = created, msecs
                if console:
                    console.handle(record)
                else:
                    logging.getLogger(name).handle(record)
    finally:
        memory.close()


def channel(backend, context):
    stopped = threading.Event()
    # The standalone Nikon check has no application console handler.
    console = None
    if backend == "nikon" and not logging.getLogger().handlers:
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter(logging.BASIC_FORMAT))
    try:
        free, ready = context.Semaphore(_SLOTS), context.Semaphore(0)
        memory = SharedMemory(create=True, size=_SLOTS * _LIMIT)
        try:
            threading.Thread(target=_receive, args=(memory, free, ready, stopped, console),
                             daemon=True, name="CameraWorker").start()
        except Exception:
            memory.close()
            memory.unlink()
            raise
    except (OSError, RuntimeError):
        logging.getLogger(__name__).warning("Camera worker log channel unavailable", exc_info=True)
        return None, None

    def finish():
        # The worker has exited. Unlink now, even if the CLI exits before the
        # reader wakes up. Its existing mapping stays valid until close().
        stopped.set()
        try:
            memory.unlink()
        except OSError:
            logging.getLogger(__name__).warning("Camera log cleanup failed", exc_info=True)

    return (memory.name, free, ready), finish
