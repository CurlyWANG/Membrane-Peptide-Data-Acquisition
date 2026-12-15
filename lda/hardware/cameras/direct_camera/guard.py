"""Windows-only checks. Enumeration errors abort connection or cleanup."""

import csv
import ctypes
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes as wt
from pathlib import PureWindowsPath


def processes():
    if sys.platform != "win32":
        return {}
    output = subprocess.check_output(["tasklist", "/fo", "csv", "/nh"],
                                     timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
    rows = csv.reader(output.decode("mbcs", "replace").splitlines())
    result = {int(row[1]): row[0] for row in rows if len(row) >= 2 and row[1].isdigit()}
    if not result:
        raise RuntimeError("tasklist returned no processes")
    return result


def titles():
    if sys.platform != "win32":
        return []
    user = ctypes.windll.user32
    result = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def visit(hwnd, _):
        window = wt.HWND(hwnd)
        if user.IsWindowVisible(window):
            title = ctypes.create_unicode_buffer(32768)
            user.GetWindowTextW(window, title, len(title))
            result.append(title.value)
        return True

    if not user.EnumWindows(visit, 0):
        raise ctypes.WinError()
    return result


def nis_running():
    return any(re.fullmatch(r"nis_[a-z0-9]+\.exe", name, re.I | re.ASCII)
               for name in processes().values()) or any(
                   "nis-elements" in title.lower() for title in titles())


def services():
    return {pid for pid, name in processes().items() if name.lower() == "dsu2.exe"}


def terminate(pid):
    # Verify the executable on the same handle used for termination.
    if sys.platform != "win32":
        return None
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wt.HANDLE
    handle = wt.HANDLE(kernel.OpenProcess(0x1000 | 1, False, pid))
    if not handle:
        raise ctypes.WinError()
    try:
        path = ctypes.create_unicode_buffer(32768)
        size = wt.DWORD(len(path))
        if not kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            raise ctypes.WinError()
        if PureWindowsPath(path.value).name.lower() != "dsu2.exe":
            raise RuntimeError("process identity changed")
        if not kernel.TerminateProcess(handle, 1):
            raise ctypes.WinError()
        return path.value
    finally:
        kernel.CloseHandle(handle)


class Guard:
    def __init__(self):
        self.baseline = set()
        self.abort_event = threading.Event()
        self.nis_ms = 0.0

    def check_nis(self):
        start = time.monotonic_ns()
        try:
            return nis_running()
        finally:
            self.nis_ms += (time.monotonic_ns() - start) / 1e6

    def prepare(self):
        if self.check_nis():
            raise RuntimeError("NIS-Elements 正在运行，请关闭后再连接")
        self.baseline = services()

    def new_services(self):
        return services() - self.baseline

    def retain_for_nis(self, pid):
        return nis_running()

    def cleanup(self, forced=False, wait=10):
        deadline = time.monotonic() + wait
        report = dict(baseline=sorted(self.baseline), forced=forced, terminated={}, retained={})
        while True:
            new = self.new_services()
            if self.abort_event.is_set():
                forced = report["forced"] = True
            if forced or not new or time.monotonic() >= deadline:
                break
            self.abort_event.wait(min(.2, max(0, deadline-time.monotonic())))
        for pid in new:
            try:
                if not forced and self.retain_for_nis(pid):
                    report["retained"][pid] = "NIS-Elements"
                else:
                    report["terminated"][pid] = terminate(pid)
            except Exception as exc:
                report["retained"][pid] = str(exc)
        return report
