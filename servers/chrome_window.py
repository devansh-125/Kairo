"""Bring the right Chrome window to the front of my screen, through Windows itself (D-39).

Layer 2 (adapter, Windows only). The Kairo extension asks Chrome to focus its window, but Windows
protects the window in front from programs in the background ("focus stealing"), so it often only
flashes Chrome's taskbar button. So after each step I should see, Kairo's browser server asks Windows
directly, with the usual trick: for a moment it shares the input of the window in front
(AttachThreadInput), which lets it hand the front to Chrome.
- chrome_process(): the Chrome program that started a profile's bridge (Chrome -> cmd -> Python).
- pick(): which of Chrome's windows shows that tab (its title starts with the tab's title).
The parts that touch real windows (list_windows, raise_window) are tiny; tests replace them
(tests/conftest.py), so tests never move a window on my screen.
Tests: BR-31 in TEST_CASES.md.
"""

import ctypes
from collections.abc import Callable
from ctypes import wintypes
from functools import cache

import psutil

CHROME_WINDOW_CLASS = "Chrome_WidgetWin_1"
SW_RESTORE = 9
PM_NOREMOVE = 0
MAX_PARENTS = 6  # Chrome -> cmd.exe -> the venv's python.exe -> Python itself, with room to spare
TEXT_LENGTH = 512


def bring_to_front(bridge_pid: int, title: str) -> bool:
    """Put the Chrome window showing this tab in front of every other window. False if Windows would not.
    Never raises for a window problem: the step itself already happened in Chrome."""
    try:
        chrome = chrome_process(bridge_pid)
        window = pick(list_windows(chrome), title) if chrome else None
        return window is not None and raise_window(window)
    except (OSError, psutil.Error, ValueError):
        return False


def chrome_process(pid: int) -> int | None:
    """The chrome.exe that started this bridge, or None if it was not Chrome."""
    process: psutil.Process | None = psutil.Process(pid)
    for _ in range(MAX_PARENTS):
        process = process.parent() if process else None
        if process is None:
            return None
        if process.name().lower() == "chrome.exe":
            return process.pid
    return None


def pick(windows: list[tuple[int, str]], title: str) -> int | None:
    """The window whose title starts with the tab's title ("ishq song - YouTube - Google Chrome").
    Otherwise the front one: Windows lists windows from the front to the back."""
    title = title.strip()
    for handle, caption in windows:
        if title and caption.startswith(title):
            return handle
    return windows[0][0] if windows else None


def list_windows(pid: int) -> list[tuple[int, str]]:
    """Chrome's visible main windows (handle, title), front to back."""
    user32 = _user32()
    found: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(handle: int, _extra: int) -> bool:
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(handle) and _text(user32.GetClassNameW, handle) == CHROME_WINDOW_CLASS:
            caption = _text(user32.GetWindowTextW, handle)
            if caption:
                found.append((handle, caption))
        return True

    user32.EnumWindows(each, 0)
    return found


def raise_window(handle: int) -> bool:
    """Restore it if minimized, then hand it the front by sharing the front window's input for a moment."""
    user32 = _user32()
    message = wintypes.MSG()
    user32.PeekMessageW(ctypes.byref(message), None, 0, 0, PM_NOREMOVE)  # gives this thread an input queue
    if user32.IsIconic(handle):
        user32.ShowWindow(handle, SW_RESTORE)
    front = user32.GetForegroundWindow()
    if front == handle:
        return True
    front_thread = user32.GetWindowThreadProcessId(front, None)
    this_thread = ctypes.windll.kernel32.GetCurrentThreadId()
    shared = bool(front_thread) and front_thread != this_thread and bool(
        user32.AttachThreadInput(this_thread, front_thread, True))
    try:
        user32.BringWindowToTop(handle)
        user32.SetForegroundWindow(handle)
    finally:
        if shared:
            user32.AttachThreadInput(this_thread, front_thread, False)
    return user32.GetForegroundWindow() == handle


# ---------- Helpers ----------


@cache
def _user32() -> ctypes.WinDLL:
    """user32 with exact argument types: window handles are pointer-sized on 64-bit Windows.
    Its own copy, so other modules' ctypes.windll.user32 is not changed."""
    user32 = ctypes.WinDLL("user32")
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    for name in ("IsWindowVisible", "IsIconic", "BringWindowToTop", "SetForegroundWindow"):
        getattr(user32, name).argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
                                    wintypes.UINT]
    return user32


def _text(read: Callable[..., int], handle: int) -> str:
    buffer = ctypes.create_unicode_buffer(TEXT_LENGTH)
    read(handle, buffer, TEXT_LENGTH)
    return buffer.value
