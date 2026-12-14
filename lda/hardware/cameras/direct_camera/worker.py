import gc
import logging
import pickle
import sys
import time
import traceback

from .frames import Ring
from .protocol import Heartbeat, Reply
from .values import plain


def _bad_field(value, path):
    if isinstance(value, dict):
        items = ((f"{path}.{k}", v) for k, v in value.items())
    elif isinstance(value, (tuple, list)):
        items = ((f"{path}[{i}]", v) for i, v in enumerate(value))
    else:
        items = ()
    for child, item in items:
        try:
            pickle.dumps(item)
        except Exception:
            return _bad_field(item, child)
    return f"{path} ({type(value).__name__})"


def _send(pipe, message, command="heartbeat"):
    # Connection.recv accepts pickled bytes. Send the checked payload only once.
    try:
        if isinstance(message, Reply):
            message.result = plain(message.result, command)
        try:
            payload = pickle.dumps(message)
        except Exception as exc:
            value = message.result if isinstance(message, Reply) else message
            raise ValueError(f"cannot pickle {_bad_field(value, command)}") from exc
    except Exception:
        error = f"{command}: {traceback.format_exc()}"
        if isinstance(message, Reply):
            message = Reply(message.id, message.state, error=error)
        else:
            message = Heartbeat("error", error)
        payload = pickle.dumps(message)
    pipe.send_bytes(payload)


def run(pipe, name, locks, backend, fault, diagnostics):
    ring = Ring(locks, name)
    records = []
    state = "idle"

    def live_result():
        if camera.live_stats is None:
            camera.reset_live_stats()
        stats = camera.live_stats
        counts = stats["invalid_reasons"]
        invalid = counts["frame_number_minus_one"] + counts["read_error"] + counts["short_buffer"]
        return dict(records=records, invalid=invalid, **stats)

    def publish(data, number, arrival):
        if number == -1:
            return
        elapsed = time.monotonic_ns() - arrival
        ring.write(data, number, arrival)
        if diagnostics:
            records.append((number, arrival, elapsed))

    camera = None
    reported = 0

    def report_events():
        # Flush changes before replies and fatal errors, even between heartbeats.
        nonlocal reported
        count = getattr(camera, "event_errors", 0)
        if count != reported:
            first = camera.first_event_error if not reported else ""
            _send(pipe, Heartbeat(state, event_errors=count, first_event_error=first))
            reported = count

    try:
        if sys.maxsize <= 2**32 or sys.flags.utf8_mode != 1:
            raise RuntimeError("64-bit Python with UTF-8 mode required")
        if backend == "nikon":
            from .nikon_backend import Nikon
            logging.basicConfig(level=logging.INFO)
            camera = Nikon(publish)
            camera.diagnostics = diagnostics
        else:
            from .simulated_backend import Simulated
            camera = Simulated(publish, fault)
        beat = 0
        while True:
            if pipe.poll():
                cmd = pipe.recv()
                try:
                    if cmd.name == "quit":
                        _send(pipe, Reply(cmd.id, "closed"), cmd.name)
                        break
                    if cmd.name == "start":
                        camera.reset_live_stats()
                    method = getattr(camera, cmd.name)
                    result = method() if cmd.value is None else method(cmd.value)
                    if cmd.name == "connect":
                        result["utf8_mode"] = sys.flags.utf8_mode
                        state = "connected"
                    elif cmd.name == "start":
                        state = "live"
                    elif cmd.name == "stop":
                        state = "connected"
                        result = live_result()
                        records = []
                    elif cmd.name == "disconnect":
                        state = "idle"
                    report_events()
                    _send(pipe, Reply(cmd.id, state, result), cmd.name)
                except Exception:
                    report_events()
                    _send(pipe, Reply(cmd.id, "error", error=traceback.format_exc()), cmd.name)
                    break
            camera.pump()
            if time.monotonic() >= beat:
                report_events()
                _send(pipe, Heartbeat(state))
                beat = time.monotonic() + .15
    except (EOFError, BrokenPipeError):
        pass
    except Exception:
        report_events()
        _send(pipe, Heartbeat("error", traceback.format_exc(),
                              live_stats=live_result() if diagnostics and state == "live" else None))
    finally:
        try:
            if camera:
                camera.disconnect()
        finally:
            method = None
            camera = None
            gc.collect()
            ring.close()
            pipe.close()
