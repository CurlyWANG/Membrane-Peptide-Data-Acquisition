"""Locate the running NIS-Elements F window and preserve its desktop placement (Windows)."""
import ctypes as c
from ctypes import wintypes as w
from pathlib import PureWindowsPath


class Placement(c.Structure):
    _fields_ = [("length", w.UINT), ("flags", w.UINT), ("showCmd", w.UINT),
                ("ptMinPosition", w.POINT), ("ptMaxPosition", w.POINT), ("rcNormalPosition", w.RECT)]


class NisWindow:
    def __init__(self):
        self.user = user = c.WinDLL("user32", use_last_error=True)
        kernel = c.WinDLL("kernel32", use_last_error=True)
        visitor = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        user.EnumWindows.argtypes = [visitor, w.LPARAM]
        user.IsWindowVisible.argtypes = [w.HWND]
        user.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
        user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
        user.GetWindowPlacement.argtypes = user.SetWindowPlacement.argtypes = [w.HWND, c.POINTER(Placement)]
        user.ShowWindow.argtypes = [w.HWND, c.c_int]
        user.IsChild.argtypes = [w.HWND, w.HWND]
        kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        kernel.OpenProcess.restype = w.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]
        kernel.CloseHandle.argtypes = [w.HANDLE]
        matches = []

        @visitor
        def visit(hwnd, unused):
            title = c.create_unicode_buffer(512)
            if user.IsWindowVisible(hwnd) and user.GetWindowTextW(hwnd, title, len(title)):
                if title.value.startswith("NIS-Elements F"):
                    pid = w.DWORD()
                    user.GetWindowThreadProcessId(hwnd, c.byref(pid))
                    handle = kernel.OpenProcess(0x1000, False, pid.value)
                    if handle:
                        try:
                            path = c.create_unicode_buffer(32768)
                            size = w.DWORD(len(path))
                            if kernel.QueryFullProcessImageNameW(handle, 0, path, c.byref(size)):
                                if PureWindowsPath(path.value).name.lower() == "nis_f.exe":
                                    matches.append((hwnd, pid.value))
                        finally:
                            kernel.CloseHandle(handle)
            return True

        user.EnumWindows(visit, 0)
        if len(matches) != 1:
            raise OSError("Open one NIS-Elements F main window and select Live, then try again.")
        self.hwnd, self.pid = matches[0]
        self.placement = Placement()
        self.placement.length = c.sizeof(Placement)
        if not user.GetWindowPlacement(self.hwnd, c.byref(self.placement)):
            raise c.WinError(c.get_last_error())

    def exists(self):
        pid = w.DWORD()
        self.user.GetWindowThreadProcessId(self.hwnd, c.byref(pid))
        return pid.value == self.pid

    def restore(self):
        if self.exists():
            self.user.SetWindowPlacement(self.hwnd, c.byref(self.placement))
