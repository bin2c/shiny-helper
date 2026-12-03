"""Windows shell identity for the Tk top-level window."""

import ctypes as ct
from ctypes import wintypes as wt
import os
import uuid


APP_ID = "ShinyHelper.Desktop.Map"
USER32 = ct.windll.user32
USER32.GetAncestor.argtypes = (wt.HWND, wt.UINT)
USER32.GetAncestor.restype = wt.HWND
USER32.GetWindowRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
USER32.SetWindowPos.argtypes = (wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT)


def window_origin(root):
    hwnd = USER32.GetAncestor(root.winfo_id(), 2)
    bounds = wt.RECT()
    if hwnd and USER32.GetWindowRect(hwnd, ct.byref(bounds)):
        return bounds.left, bounds.top
    return root.winfo_x(), root.winfo_y()


def move_window(root, left, top, size=None):
    hwnd = USER32.GetAncestor(root.winfo_id(), 2)
    if hwnd:
        flags = 0x0004 | 0x0010  # Keep Z-order and focus while dragging.
        if size is None:
            flags |= 0x0001
        USER32.SetWindowPos(hwnd, None, left, top, *(size or (0, 0)), flags)


class Guid(ct.Structure):
    _fields_ = [("bytes", ct.c_ubyte * 16)]

    @classmethod
    def parse(cls, text):
        return cls((ct.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le))


class PropertyKey(ct.Structure):
    _fields_ = [("guid", Guid), ("id", wt.DWORD)]


class VariantValue(ct.Union):
    _fields_ = [("text", wt.LPWSTR), ("storage", ct.c_byte * 16)]


class Variant(ct.Structure):
    _fields_ = [("type", wt.WORD), ("reserved", wt.WORD * 3), ("value", VariantValue)]


def set_process_identity():
    ct.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ct.c_wchar_p(APP_ID))


def launch_as_admin(launcher, parameters):
    shell = ct.windll.shell32.ShellExecuteW
    shell.argtypes = (wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ct.c_int)
    shell.restype = wt.HINSTANCE
    variable = "PYINSTALLER_RESET_ENVIRONMENT"
    previous = os.environ.get(variable)
    os.environ[variable] = "1"
    try:
        result = shell(None, "runas", str(launcher), parameters or None, str(launcher.parent), 1)
    finally:
        if previous is None:
            os.environ.pop(variable, None)
        else:
            os.environ[variable] = previous
    return (result or 0) > 32


def attach_window(root, launcher):
    hwnd = USER32.GetAncestor(root.winfo_id(), 2)
    if not hwnd:
        return

    for attribute, color in ((20, 1), (34, 0x4C5340), (35, 0x1A1B14), (36, 0xEEF3ED)):
        value = ct.c_uint32(color)
        ct.windll.dwmapi.DwmSetWindowAttribute(wt.HWND(hwnd), attribute, ct.byref(value), ct.sizeof(value))
    shell = ct.windll.shell32.SHGetPropertyStoreForWindow
    shell.argtypes = (wt.HWND, ct.POINTER(Guid), ct.POINTER(ct.c_void_p))
    shell.restype = ct.c_long
    interface = Guid.parse("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99")
    store = ct.c_void_p()
    if shell(hwnd, ct.byref(interface), ct.byref(store)) < 0:
        return
    table = ct.cast(store, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    release = ct.WINFUNCTYPE(wt.ULONG, ct.c_void_p)(table[2])
    set_value = ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, ct.POINTER(PropertyKey),
                              ct.POINTER(Variant))(table[6])
    try:
        source = Guid.parse("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3")
        properties = {5: APP_ID}
        if launcher.is_file():
            properties.update({2: f'"{launcher}"', 3: f"{launcher},0", 4: "Shiny helper"})
        for number, value in properties.items():
            prop = Variant()
            prop.type = 31  # VT_LPWSTR
            prop.value.text = value
            set_value(store, ct.byref(PropertyKey(source, number)), ct.byref(prop))
    finally:
        release(store)
