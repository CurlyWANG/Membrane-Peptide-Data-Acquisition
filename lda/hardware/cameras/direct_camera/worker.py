import gc
import logging
import pickle
import sys
import time
import traceback

from .frames import Ring
from .protocol import Heartbeat, Reply
from .timing import Phases
from .values import plain
from .worker_log import Forward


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
            message = Reply(message.id, message.state, error=error, timing=message.timing)
        else:
            message = Heartbeat("error", error)
        payload = pickle.dumps(message)
    pipe.send_bytes(payload)


def run(pipe, name, locks, backend, fault, diagnostics, logs=None):
    timing = Phases()
    timing.begin("worker_init")
    first = None
    ring = Ring(locks, name)
    records = []
    state = "idle"
    published = 0
    last_frame = None

    def summary():
        if camera.live_stats is None:
            return None
        return dict(events=camera._event_count, published=published, last_frame=last_frame,
                    invalid_reasons=camera.live_stats["invalid_reasons"])

    def live_result():
        if camera.live_stats is None:
            camera.reset_live_stats()
        stats = camera.live_stats
        counts = stats["invalid_reasons"]
        invalid = counts["frame_number_minus_one"] + counts["read_error"] + counts["short_buffer"]
        return dict(records=records, invalid=invalid, **stats)

    def publish(data, number, arrival):
        nonlocal first, published, last_frame
        if number == -1:
            return
        if first is None and timing.phase in ("start_live", "first_frame_wait"):
            first = arrival
        elapsed = time.monotonic_ns() - arrival
        ring.write(data, number, arrival)
        published += 1
        last_frame = number, arrival
        if diagnostics:
            records.append((number, arrival, elapsed))

    forward = None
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
        if logs is not None:
            try:
                forward = Forward(logs)
                logging.basicConfig(level=logging.INFO, handlers=[forward], force=True)
            except Exception:
                logging.basicConfig(level=logging.INFO, force=True)
                logging.warning("Camera worker log channel unavailable, using stderr", exc_info=True)
        elif backend == "nikon":
            logging.basicConfig(level=logging.INFO)
        if backend == "nikon":
            from .nikon_backend import Nikon
            camera = Nikon(publish, timing)
            camera.diagnostics = diagnostics
        else:
            from .simulated_backend import Simulated
            camera = Simulated(publish, fault)
        timing.begin(None)
        _send(pipe, Heartbeat(state, timing=timing.steps))
        beat = 0
        while True:
            if pipe.poll():
                cmd = pipe.recv()
                try:
                    if cmd.name == "quit":
                        _send(pipe, Reply(cmd.id, "closed"), cmd.name)
                        break
                    if cmd.name == "connect":
                        timing.begin("backend_connect")
                    if cmd.name == "start":
                        if first is None:
                            timing.begin("start_live")
                        camera.reset_live_stats()
                        published = 0
                        last_frame = None
                    method = getattr(camera, cmd.name)
                    result = method() if cmd.value is None else method(cmd.value)
                    if cmd.name == "connect":
                        timing.begin(None)
                        result["utf8_mode"] = sys.flags.utf8_mode
                        state = "connected"
                    elif cmd.name == "start":
                        if timing.phase == "start_live":
                            timing.begin("first_frame_wait")
                        state = "live"
                    elif diagnostics and cmd.name == "set_gain":
                        result.update(camera.details())
                    elif cmd.name == "stop":
                        state = "connected"
                        result = live_result()
                        records = []
                    elif cmd.name == "disconnect":
                        state = "idle"
                    report_events()
                    steps = timing.steps if cmd.name in ("connect", "start") else None
                    reply = Reply(cmd.id, state, result, timing=steps)
                    if cmd.name == "connect" and backend == "nikon":
                        reply.original = (*camera.original, *camera.original_display)
                    if cmd.name == "stop":
                        reply.live_summary = summary()
                    _send(pipe, reply, cmd.name)
                except Exception:
                    report_events()
                    timing.begin(None)
                    _send(pipe, Reply(cmd.id, "error", error=traceback.format_exc(),
                                      timing=timing.steps,
                                      live_summary=summary() if state == "live" else None), cmd.name)
                    break
            camera.pump()
            if first is not None and timing.phase == "first_frame_wait":
                timing.begin(None, at=first)
                _send(pipe, Heartbeat(state, timing=timing.steps))
            if time.monotonic() >= beat:
                report_events()
                _send(pipe, Heartbeat(state))
                beat = time.monotonic() + .15
                if forward is not None:
                    forward.report_drops()
    except (EOFError, BrokenPipeError):
        pass
    except Exception:
        report_events()
        timing.begin(None)
        _send(pipe, Heartbeat("error", traceback.format_exc(), timing=timing.steps,
                              live_summary=summary() if state == "live" else None,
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
            if forward is not None:
                forward.report_drops()
                forward.memory.close()
