"""Windows Explorer copy UI. Call copy_items on the export worker only."""
from functools import cache
import sys


@cache
def _shell_copy():
    """Declare the COM interfaces once, only when the worker needs them."""
    from ctypes import HRESULT, POINTER, byref, c_void_p, oledll
    from ctypes.wintypes import BOOL, DWORD, HWND, LPCWSTR
    from comtypes import (CLSCTX_INPROC_SERVER, COINIT_APARTMENTTHREADED, COMMETHOD,
                          GUID, IUnknown, CoCreateInstance, CoInitializeEx, CoUninitialize)

    class IShellItem(IUnknown):
        _iid_ = GUID("{43826D1E-E718-42EE-BC55-A1E261C37BFE}")
        _methods_ = []

    _item = POINTER(IShellItem)
    _file_operation = GUID("{3AD05575-8857-4850-9277-11B85BDB8E09}")

    def _method(name, *types):
        return COMMETHOD([], HRESULT, name, *[(["in"], t, f"arg{i}") for i, t in enumerate(types)])

    class IFileOperation(IUnknown):
        _iid_ = GUID("{947AAB5F-0A5C-4C13-B4D6-4BF7836FC9F8}")
        # shobjidl_core.h vtable order. Unused interface pointers are opaque.
        _methods_ = [
            _method("Advise", c_void_p, POINTER(DWORD)),
            _method("Unadvise", DWORD),
            _method("SetOperationFlags", DWORD),
            _method("SetProgressMessage", LPCWSTR),
            _method("SetProgressDialog", c_void_p),
            _method("SetProperties", c_void_p),
            _method("SetOwnerWindow", HWND),
            _method("ApplyPropertiesToItem", _item),
            _method("ApplyPropertiesToItems", c_void_p),
            _method("RenameItem", _item, LPCWSTR, c_void_p),
            _method("RenameItems", c_void_p, LPCWSTR),
            _method("MoveItem", _item, _item, LPCWSTR, c_void_p),
            _method("MoveItems", c_void_p, _item),
            _method("CopyItem", _item, _item, LPCWSTR, c_void_p),
            _method("CopyItems", c_void_p, _item),
            _method("DeleteItem", _item, c_void_p),
            _method("DeleteItems", c_void_p),
            _method("NewItem", _item, DWORD, LPCWSTR, LPCWSTR, c_void_p),
            _method("PerformOperations"),
            COMMETHOD([], HRESULT, "GetAnyOperationsAborted", (["out"], POINTER(BOOL), "aborted")),
        ]

    _parse = oledll.shell32.SHCreateItemFromParsingName
    _parse.argtypes = [LPCWSTR, c_void_p, POINTER(GUID), POINTER(_item)]
    _parse.restype = HRESULT

    def _shell_item(path):
        item = _item()
        _parse(str(path), None, byref(IShellItem._iid_), byref(item))
        return item

    def run(items):
        CoInitializeEx(COINIT_APARTMENTTHREADED)
        operation = None
        try:
            operation = CoCreateInstance(_file_operation, interface=IFileOperation, clsctx=CLSCTX_INPROC_SERVER)
            # Leave Explorer's default conflict and progress UI enabled.
            for source, folder in items:
                operation.CopyItem(_shell_item(source), _shell_item(folder), None, None)
            operation.PerformOperations()
            return not operation.GetAnyOperationsAborted()
        finally:
            del operation
            CoUninitialize()

    return run


def copy_items(items):
    """Queue (source, destination directory) pairs. False means Windows aborted."""
    if sys.platform != "win32":
        raise OSError("Export requires Windows.")
    return _shell_copy()(items)
