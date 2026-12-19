"""Low-overhead acquisition diagnostics, independent of the DAQ backend."""
import ctypes as ct
import gc
import logging
import sys
import threading
import time
from collections import Counter, deque
from datetime import datetime

log = logging.getLogger(__name__)


def timestamp(wall: float) -> str:
    return datetime.fromtimestamp(wall).astimezone().isoformat(timespec="milliseconds")


class GCMonitor:
    """CPython serializes collections. Only the UI consumes pending records."""

    def __init__(self, threshold_ms=50, clock=time.perf_counter_ns):
        self.threshold_ms = threshold_ms
        self.clock = clock
        self.started = None
        self.pending = deque(maxlen=64)

    def install(self):
        if self.callback not in gc.callbacks:
            gc.callbacks.append(self.callback)

    def uninstall(self):
        if self.callback in gc.callbacks:
            gc.callbacks.remove(self.callback)
        self.started = None

    def callback(self, phase, info):
        if info["generation"] != 2:
            return
        if phase == "start":
            self.started = self.clock(), time.time(), gc.get_count()
        elif self.started is not None:
            start, wall, counts = self.started
            self.started = None
            elapsed = (self.clock() - start) / 1e6
            if elapsed > self.threshold_ms:
                # current_thread() may register a dummy thread under a lock
                # for a native Qt thread. Only look up registered threads.
                ident = threading.get_ident()
                thread = getattr(threading, "_active", {}).get(ident)
                name = thread.name if thread else f"native-{ident}"
                self.pending.append((wall, elapsed, counts, info["collected"], info["uncollectable"], name))

    def flush(self):
        for _ in range(len(self.pending)):
            wall, elapsed, counts, collected, uncollectable, name = self.pending.popleft()
            log.warning("Slow GC gen2 at %s: %.3f ms, counts=%s, collected=%d, uncollectable=%d, thread=%s",
                        timestamp(wall), elapsed, counts, collected, uncollectable, name)


gc_monitor = GCMonitor()


class _MemoryCounters(ct.Structure):  # PROCESS_MEMORY_COUNTERS_EX
    _fields_ = [("cb", ct.c_uint32), ("PageFaultCount", ct.c_uint32)] + [
        (name, ct.c_size_t) for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
            "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]


if sys.platform == "win32":
    _kernel = ct.WinDLL("kernel32")
    _kernel.GetCurrentProcess.argtypes = []
    _kernel.GetCurrentProcess.restype = ct.c_void_p
    if hasattr(_kernel, "K32GetProcessMemoryInfo"):
        _kernel.K32GetProcessMemoryInfo.argtypes = [ct.c_void_p, ct.POINTER(_MemoryCounters), ct.c_uint32]
        _kernel.K32GetProcessMemoryInfo.restype = ct.c_int


def _windows_memory(kernel):
    counters = _MemoryCounters()
    counters.cb = ct.sizeof(counters)
    if not kernel.K32GetProcessMemoryInfo(kernel.GetCurrentProcess(), ct.byref(counters), counters.cb):
        raise ct.WinError()
    return {"rss": counters.WorkingSetSize, "private": counters.PrivateUsage}


def resource_snapshot():
    """Memory in bytes, cumulative collections and live Python threads."""
    try:
        if sys.platform == "win32":
            memory = _windows_memory(_kernel)
        else:
            import resource
            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            memory = {"peak_rss": peak if sys.platform == "darwin" else peak * 1024}
    except (AttributeError, ImportError, OSError):
        log.warning("Process memory unavailable", exc_info=True)
        memory = {}
    return memory, tuple(item["collections"] for item in gc.get_stats()), threading.active_count()


def log_object_census():
    """Scan the tracked heap only after acquisition and DAQ cleanup have finished."""
    try:
        started = time.perf_counter()
        counts = Counter(type(obj).__name__ for obj in gc.get_objects())
        top = ", ".join(f"{name}:{count}" for name, count in counts.most_common(15))
        log.info("Object census: tracked=%d, top=[%s], took=%.3f ms",
                 sum(counts.values()), top, (time.perf_counter() - started) * 1000)
    except Exception:
        log.exception("Object census failed")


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
