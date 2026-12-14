import sys
import time

from .frames import Ring
from .protocol import Heartbeat, Reply


def run(pipe, name, locks, backend, fault, diagnostics):
    ring = Ring(locks, name)
    records = []
    invalid = 0
    state = "idle"

    def publish(data, number, arrival):
        nonlocal invalid
        if number == -1:
            invalid += 1
            return
        elapsed = time.monotonic_ns() - arrival
        ring.write(data, number, arrival)
        if diagnostics:
            records.append((number, arrival, elapsed))

    camera = None
    try:
        if sys.maxsize <= 2**32 or sys.flags.utf8_mode != 1:
            raise RuntimeError("64-bit Python with UTF-8 mode required")
        if backend == "nikon":
            from .nikon_backend import Nikon
            camera = Nikon(publish)
        else:
            from .simulated_backend import Simulated
            camera = Simulated(publish, fault)
        beat = 0
        while True:
            if pipe.poll():
                cmd = pipe.recv()
                try:
                    if cmd.name == "quit":
                        pipe.send(Reply(cmd.id, "closed"))
                        break
                    method = getattr(camera, cmd.name)
                    result = method() if cmd.value is None else method(cmd.value)
                    if cmd.name == "connect":
                        result["utf8_mode"] = sys.flags.utf8_mode
                        state = "connected"
                    elif cmd.name == "start":
                        state = "live"
                    elif cmd.name == "stop":
                        state = "connected"
                        result = dict(records=records, invalid=invalid)
                        records = []
                        invalid = 0
                    elif cmd.name == "disconnect":
                        state = "idle"
                    pipe.send(Reply(cmd.id, state, result))
                except Exception as exc:
                    pipe.send(Reply(cmd.id, "error", error=repr(exc)))
                    break
            camera.pump()
            if time.monotonic() >= beat:
                pipe.send(Heartbeat(state))
                beat = time.monotonic() + .15
    except (EOFError, BrokenPipeError):
        pass
    except Exception as exc:
        pipe.send(Heartbeat("error", repr(exc)))
    finally:
        try:
            if camera:
                camera.disconnect()
        finally:
            ring.close()
            pipe.close()
