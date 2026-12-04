"""The windows open on my screen, the way Alt+Tab shows them (D-46).

Layer 2 (adapter, Windows only). open_windows() lists them from the front to the back: each with its
handle (Kairo's number for it), its app's name ("Visual Studio Code", read from the program's own
description) and its title. Bringing one to the front uses chrome_window.raise_window, which works for
every app (Windows guards the front window; D-39 found the way in).
Only real app windows count: visible, not owned by another window, not a tool window, not "cloaked"
(an app Windows keeps hidden, or one on another desktop), with a title. Kairo's own panel is left out.
Tests replace open_windows (tests/conftest.py), so tests never list or move the windows on my screen.
Tests: DK-17 to DK-23 in TEST_CASES.md.
"""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import psutil

TEXT_LENGTH = 512
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
DWMWA_CLOAKED = 14
SKIPPED_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}  # the desktop and the taskbar
KAIRO_PANEL = ("TkTopLevel", "Kairo")  # Kairo's own window (Tk's class, its title)
STORE_APP_HOST = "applicationframehost.exe"  # Settings, Calculator... live inside this one; their title is the app


@dataclass(frozen=True)
class AppWindow:
    """One window as Alt+Tab shows it. `program` ("code.exe") and `kind` (Windows' class name for the
    window) let Kairo refuse terminals and the Run box (D-47)."""

    handle: int
    app: str
    title: str
    minimized: bool
    program: str = ""
    kind: str = ""


def open_windows() -> list[AppWindow]:
    """The app windows on my screen, front to back (the first one is in front)."""
    user32 = _user32()
    found: list[AppWindow] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(handle: int, _extra: int) -> bool:
        kind, title = _app_window(user32, handle)
        if title:
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
            found.append(AppWindow(handle, app_name(owner.value, title), title, bool(user32.IsIconic(handle)),
                                   program_of(owner.value), kind))
        return True

    user32.EnumWindows(each, 0)
    return found


def app_name(pid: int, title: str = "") -> str:
    """The app's name as people know it: its program's description ("Visual Studio Code", "Google Chrome"),
    else the program's file name ("Code"). A Store app (Settings, Calculator) is named by its title."""
    try:
        path = psutil.Process(pid).exe()
    except (psutil.Error, OSError, ValueError):  # gone, not allowed to look, or not a process number
        return title or "an app"
    if Path(path).name.lower() == STORE_APP_HOST:
        return title
    name = description(path)
    if name.lower().endswith(".exe"):  # some programs describe themselves by their file name
        name = name[:-4]
    return name or Path(path).stem


def program_of(pid: int) -> str:
    """The program's file name in small letters ("code.exe"), or "" if Windows will not say."""
    try:
        return Path(psutil.Process(pid).exe()).name.lower()
    except (psutil.Error, OSError, ValueError):
        return ""


@cache
def description(path: str) -> str:
    """A program's own description (Windows' "File description"), or "" when it has none."""
    version = ctypes.windll.version
    size = version.GetFileVersionInfoSizeW(path, None)
    if not size:
        return ""
    data = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(path, 0, size, data):
        return ""
    pointer, length = ctypes.c_void_p(), wintypes.UINT()
    languages = ["040904b0", "040904e4"]  # English, if the program does not say which language it uses
    if version.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(pointer), ctypes.byref(length)) \
            and length.value >= 4:
        language, codepage = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_ushort * 2)).contents
        languages.insert(0, f"{language:04x}{codepage:04x}")
    for code in languages:
        if version.VerQueryValueW(data, f"\\StringFileInfo\\{code}\\FileDescription", ctypes.byref(pointer),
                                  ctypes.byref(length)) and length.value and pointer.value:  # never read a NULL pointer
            return ctypes.wstring_at(pointer.value, length.value).rstrip("\x00").strip()
    return ""


def _app_window(user32: ctypes.WinDLL, handle: int) -> tuple[str, str]:
    """(class name, title) if Alt+Tab would show the window, else ("", "")."""
    if not user32.IsWindowVisible(handle) or user32.GetWindow(handle, GW_OWNER):
        return "", ""
    if user32.GetWindowLongPtrW(handle, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
        return "", ""
    cloaked = ctypes.c_int(0)
    ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(handle), DWMWA_CLOAKED, ctypes.byref(cloaked),
                                               ctypes.sizeof(cloaked))
    if cloaked.value:
        return "", ""
    kind, title = _text(user32.GetClassNameW, handle), _text(user32.GetWindowTextW, handle).strip()
    if kind in SKIPPED_CLASSES or (kind, title) == KAIRO_PANEL:
        return "", ""
    return kind, title


@cache
def _user32() -> ctypes.WinDLL:
    """user32 with exact argument types: window handles are pointer-sized on 64-bit Windows."""
    user32 = ctypes.WinDLL("user32")
    for name in ("IsWindowVisible", "IsIconic"):
        getattr(user32, name).argtypes = [wintypes.HWND]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    return user32


def _text(read: object, handle: int) -> str:
    buffer = ctypes.create_unicode_buffer(TEXT_LENGTH)
    read(handle, buffer, TEXT_LENGTH)  # type: ignore[operator]
    return buffer.value
