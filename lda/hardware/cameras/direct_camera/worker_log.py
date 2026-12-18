"""One-way camera logs, independent of control replies and heartbeats."""
import json
import logging
import socket
import threading

_LIMIT = 65536


class Forward(logging.Handler):
    def __init__(self, sender):
        super().__init__()
        self.setFormatter(logging.Formatter())
        self.sender = sender
        sender.setblocking(False)
        self.dropped = 0

    def _send(self, fields):
        # Each attempt starts a new line, discarding any previous partial write.
        # The trailing tab marks a complete payload, even if the newline is lost.
        data = b"\n" + json.dumps(fields).encode("ascii") + b"\t\n"
        if len(data) > _LIMIT:
            return False
        try:
            return self.sender.send(data) >= len(data) - 1
        except OSError:
            return False

    def emit(self, record):
        # Freeze exceptions here. Never send COM objects or pickle log arguments.
        try:
            sent = self._send((self.dropped, record.name, record.levelno, record.created,
                               record.msecs, self.format(record)))
        except Exception:
            sent = False  # logging.handleError could block on stderr inside an SDK callback.
        self.dropped = 0 if sent else self.dropped + 1

    def report_drops(self):
        # Retry even if the camera stops sending events after a burst.
        if self.dropped and self.lock.acquire(False):
            try:
                if self.dropped and self._send((self.dropped,)):
                    self.dropped = 0
            finally:
                self.release()


def _receive(reader, console):
    with reader, reader.makefile("rb") as lines:
        try:
            for line in lines:
                if not line.rstrip(b"\n").endswith(b"\t"):
                    continue
                dropped, *fields = json.loads(line)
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
        except OSError:
            pass  # Worker killed.


def channel(backend):
    # The application already mirrors root logging to the console. The standalone
    # Nikon check has no root handler, so retain its stderr output there.
    console = None
    if backend == "nikon" and not logging.getLogger().handlers:
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter(logging.BASIC_FORMAT))
    try:
        reader, sender = socket.socketpair()
        try:
            threading.Thread(target=_receive, args=(reader, console), daemon=True,
                             name="CameraWorker").start()
        except Exception:
            reader.close()
            sender.close()
            raise
    except (OSError, RuntimeError):
        logging.getLogger(__name__).warning("Camera worker log channel unavailable", exc_info=True)
        return None
    return sender
