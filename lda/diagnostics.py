"""Low-overhead acquisition diagnostics, independent of the DAQ backend."""
import logging
import threading
import time
from datetime import datetime

log = logging.getLogger(__name__)


def timestamp(wall: float) -> str:
    return datetime.fromtimestamp(wall).astimezone().isoformat(timespec="milliseconds")


class SchedulerJitterProbe(threading.Thread):
    """Compare DAQ stalls with an independent sleeper at normal priority.

    A system-wide freeze can delay all threads even with the GIL free. A timely
    wake during a DAQ stall points instead to a delay local to acquisition.
    A late wake alone cannot rule out GIL contention.
    """

    def __init__(self):
        super().__init__(name="SchedulerJitterProbe", daemon=True)
        self._done = threading.Event()

    def stop(self):
        self._done.set()

    def run(self):
        samples = []
        report_at = time.perf_counter() + 60
        warn_at = 0.0
        while not self._done.is_set():
            expected = time.perf_counter() + .01
            time.sleep(.01)
            now = time.perf_counter()
            late_ms = max(0.0, (now - expected) * 1000)
            samples.append(late_ms)
            if late_ms > 100 and now >= warn_at:
                log.warning("Scheduler jitter at %s: wake late by %.3f ms", timestamp(time.time()), late_ms)
                warn_at = now + 10
            if now >= report_at:
                peak = max(samples)
                if peak > 20:
                    # Nearest-rank p99, calculated only for a noisy minute.
                    samples.sort()
                    log.info("Scheduler jitter last minute: max=%.3f ms p99=%.3f ms",
                             peak, samples[-1 - len(samples) // 100])
                samples.clear()
                report_at = now + 60
