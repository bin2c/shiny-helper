"""Tap the configured follow-run keys while the game is in the foreground."""

import ctypes as ct
from ctypes import wintypes as wt
from os import getpid
from queue import Empty, SimpleQueue
from threading import Event, Lock, Thread
from time import monotonic

USER32 = ct.WinDLL("user32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)
ADVAPI32 = ct.WinDLL("advapi32", use_last_error=True)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_INTEGRITY_LEVEL = 25
KEYEVENTF_SCANCODE = 0x0008
KEYEVENTF_KEYUP = 0x0002
SHIFT_SCAN = 0x2A
DIGIT_SCANS = (0x02, 0x03, 0x04)  # 1, 2, 3
GAME_EXES = ("azurpromilia.exe", "azurpromilia_win64.exe")
SWITCH_INTERVAL = 1.0
SHIFT_INTERVAL = 4.0
TAP_DURATION = .04
NEEDS_ELEVATION = "needs-elevation"
DESK_HOTKEYS = {0x77: "F8", 0x78: "F9", 0x7B: "F12"}
WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = (0x100, 0x101, 0x104, 0x105)
PM_REMOVE = 1


class _NativeInput(ct.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ct.c_size_t)]


class _NativeMouse(ct.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ct.c_size_t)]


class _NativeUnion(ct.Union):
    _fields_ = [("ki", _NativeInput), ("mi", _NativeMouse)]


class _Input(ct.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _NativeUnion)]


class _KeyboardEvent(ct.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ct.c_size_t)]


KEYBOARD_PROC = ct.WINFUNCTYPE(ct.c_ssize_t, ct.c_int, wt.WPARAM, wt.LPARAM)
USER32.SetWindowsHookExW.argtypes = (ct.c_int, KEYBOARD_PROC, wt.HMODULE, wt.DWORD)
USER32.SetWindowsHookExW.restype = wt.HANDLE
USER32.CallNextHookEx.argtypes = (wt.HANDLE, ct.c_int, wt.WPARAM, wt.LPARAM)
USER32.CallNextHookEx.restype = ct.c_ssize_t
USER32.UnhookWindowsHookEx.argtypes = (wt.HANDLE,)
USER32.PeekMessageW.argtypes = (ct.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT)
USER32.DispatchMessageW.argtypes = (ct.POINTER(wt.MSG),)
USER32.DispatchMessageW.restype = ct.c_ssize_t
KERNEL32.GetModuleHandleW.argtypes = (wt.LPCWSTR,)
KERNEL32.GetModuleHandleW.restype = wt.HMODULE
USER32.SendInput.argtypes = (wt.UINT, ct.POINTER(_Input), ct.c_int)
USER32.SendInput.restype = wt.UINT
USER32.GetForegroundWindow.restype = wt.HWND
USER32.GetAsyncKeyState.argtypes = (ct.c_int,)
USER32.GetAsyncKeyState.restype = ct.c_short
USER32.IsWindow.argtypes = (wt.HWND,)
USER32.IsWindow.restype = wt.BOOL
USER32.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
KERNEL32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
KERNEL32.OpenProcess.restype = wt.HANDLE
KERNEL32.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR,
                                                ct.POINTER(wt.DWORD))
KERNEL32.CloseHandle.argtypes = (wt.HANDLE,)
ADVAPI32.OpenProcessToken.argtypes = (wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE))
ADVAPI32.GetTokenInformation.argtypes = (wt.HANDLE, ct.c_int, wt.LPVOID, wt.DWORD, ct.POINTER(wt.DWORD))
ADVAPI32.GetSidSubAuthorityCount.argtypes = (wt.LPVOID,)
ADVAPI32.GetSidSubAuthorityCount.restype = ct.POINTER(ct.c_ubyte)
ADVAPI32.GetSidSubAuthority.argtypes = (wt.LPVOID, wt.DWORD)
ADVAPI32.GetSidSubAuthority.restype = ct.POINTER(wt.DWORD)
ENUM_PROC = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def _process_name(pid):
    handle = KERNEL32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buffer = ct.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        if not KERNEL32.QueryFullProcessImageNameW(handle, 0, buffer, ct.byref(size)):
            return ""
        return buffer.value.rsplit("\\", 1)[-1].lower()
    finally:
        KERNEL32.CloseHandle(handle)


def _window_pid(hwnd):
    pid = wt.DWORD()
    if hwnd:
        USER32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    return pid.value


def find_game_window():
    """Return the game's top-level window handle, or 0 when the game is closed."""
    found = []

    def visit(hwnd, _param):
        if USER32.IsWindowVisible(hwnd):
            pid = _window_pid(hwnd)
            if pid and _process_name(pid) in GAME_EXES:
                found.append(hwnd)
        return True

    USER32.EnumWindows(ENUM_PROC(visit), 0)
    return found[0] if found else 0


def integrity_level(pid):
    process = KERNEL32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not process:
        return None
    token = wt.HANDLE()
    try:
        if not ADVAPI32.OpenProcessToken(process, TOKEN_QUERY, ct.byref(token)):
            return None
        length = wt.DWORD()
        ADVAPI32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, None, 0, ct.byref(length))
        if not length.value:
            return None
        buffer = ct.create_string_buffer(length.value)
        if not ADVAPI32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, buffer, length.value, ct.byref(length)):
            return None
        sid = ct.cast(buffer, ct.POINTER(ct.c_void_p))[0]
        return ADVAPI32.GetSidSubAuthority(sid, ADVAPI32.GetSidSubAuthorityCount(sid)[0] - 1)[0]
    finally:
        if token:
            KERNEL32.CloseHandle(token)
        KERNEL32.CloseHandle(process)


def _send(scan, released=False):
    item = _Input(type=1)
    item.ki.wScan = scan
    item.ki.dwFlags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if released else 0)
    sent = USER32.SendInput(1, ct.byref(item), ct.sizeof(_Input))
    return sent == 1


class AutoKeys:
    """Schedule the character and Shift taps independently."""

    def __init__(self, publish, hotkey=None, floating=None):
        self._publish = publish
        self._hotkey = hotkey
        self._floating = floating
        self._pressed = set()
        self._hotkey_edges = SimpleQueue()
        self._status = None
        self._switch_enabled = False
        self._shift_enabled = False
        self._lock = Lock()
        self._stop = Event()
        self._window = 0
        self._window_check_at = 0.
        self._own_level = integrity_level(getpid())
        self._foreground = 0, False
        self._game_pid = 0
        self._game_level = None
        self._step = 0
        self._switch_due = None
        self._shift_due = None
        self._tap_guard = None
        self._send_failed = False
        self._worker = Thread(target=self._run, name="auto-keys", daemon=True)
        self._worker.start()

    def _game(self, now):
        if now >= self._window_check_at or (self._window and not USER32.IsWindow(self._window)):
            self._window = find_game_window()
            self._window_check_at = now + 2
        return self._window

    def focused(self, pid=None):
        if pid is None:
            pid = _window_pid(USER32.GetForegroundWindow())
        cached_pid, is_game = self._foreground
        if pid != cached_pid:
            is_game = bool(pid) and _process_name(pid) in GAME_EXES
            self._foreground = pid, is_game
        return is_game

    def _run(self):
        callback = KEYBOARD_PROC(self._listen)
        hook = (USER32.SetWindowsHookExW(WH_KEYBOARD_LL, callback, KERNEL32.GetModuleHandleW(None), 0)
                if self._hotkey is not None else None)
        message = wt.MSG()
        try:
            while not self._stop.is_set():
                if hook:
                    while USER32.PeekMessageW(ct.byref(message), None, 0, 0, PM_REMOVE):
                        USER32.DispatchMessageW(ct.byref(message))
                elif self._hotkey is not None:
                    for key in DESK_HOTKEYS:
                        self._key_state(key, bool(USER32.GetAsyncKeyState(key) & 0x8000))
                with self._lock:
                    self._dispatch_hotkeys()
                    self._tick(monotonic())
                self._stop.wait(.015)
        finally:
            if hook:
                USER32.UnhookWindowsHookEx(hook)

    def _listen(self, code, message, raw):
        if code == 0 and message in (WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP):
            event = ct.cast(raw, ct.POINTER(_KeyboardEvent)).contents
            if event.vkCode in DESK_HOTKEYS:
                self._key_state(event.vkCode, message in (WM_KEYDOWN, WM_SYSKEYDOWN))
        return USER32.CallNextHookEx(None, code, message, raw)

    def _key_state(self, key, down):
        if not down:
            self._pressed.discard(key)
        elif key not in self._pressed:
            self._pressed.add(key)
            self._hotkey_edges.put(key)

    def _dispatch_hotkeys(self):
        try:
            while True:
                key = self._hotkey_edges.get_nowait()
                foreground = _window_pid(USER32.GetForegroundWindow())
                if (foreground == getpid() or self.focused(foreground)
                        or (key == 0x7B and self._floating is not None and self._floating.is_set())):
                    self._hotkey(DESK_HOTKEYS[key])
        except Empty:
            pass

    def _tick(self, now):
        if not (self._switch_enabled or self._shift_enabled):
            waiting = "off"
        elif self._tap_guard is not None and not self._tap_guard():
            waiting = "off"
        else:
            waiting = self._game_status(now)
        if waiting is not None:
            self._switch_due = self._shift_due = None
            self._send_failed = False
            self._report(waiting)
            return
        send_results = []
        if self._switch_enabled:
            if self._switch_due is None:
                self._switch_due = now + SWITCH_INTERVAL
            elif now >= self._switch_due:
                sent = self._tap(DIGIT_SCANS[self._step])
                send_results.append(sent)
                if sent:
                    self._step = (self._step + 1) % len(DIGIT_SCANS)
                self._switch_due = now + SWITCH_INTERVAL
        if self._shift_enabled:
            if self._shift_due is None:
                self._shift_due = now + SHIFT_INTERVAL
            elif now >= self._shift_due:
                send_results.append(self._tap(SHIFT_SCAN))
                self._shift_due = now + SHIFT_INTERVAL
        if send_results:
            self._send_failed = not all(send_results)
        self._report("send-failed" if self._send_failed else "ready")

    def _game_status(self, now):
        if not self.focused():
            return "waiting-focus" if self._game(now) else "waiting-game"
        pid = self._foreground[0]
        if pid != self._game_pid:
            self._game_pid = pid
            self._game_level = integrity_level(pid)
        if self._own_level is not None and self._game_level is not None and self._game_level > self._own_level:
            return NEEDS_ELEVATION
        return None

    def game_status(self):
        with self._lock:
            return self._game_status(monotonic())

    def _report(self, status):
        if status != self._status:
            self._status = status
            self._publish(status)

    def _tap(self, scan):
        if (self._stop.is_set() or not self.focused()
                or (self._tap_guard is not None and not self._tap_guard()) or not _send(scan)):
            return False
        try:
            self._stop.wait(TAP_DURATION)
        finally:
            _send(scan, released=True)
        return True

    def configure(self, *, switch, shift, guard=None):
        with self._lock:
            self._configure(switch=switch, shift=shift, guard=guard)

    def _configure(self, *, switch, shift, guard):
        if switch != self._switch_enabled or guard != self._tap_guard:
            self._switch_due = None
            self._step = 0
        if shift != self._shift_enabled or guard != self._tap_guard:
            self._shift_due = None
        self._switch_enabled, self._shift_enabled, self._tap_guard = switch, shift, guard

    def stop(self):
        self._stop.set()
        self._worker.join(timeout=0.6)
