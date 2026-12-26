"""Kairo's hands, the Windows part: move the mouse, click, turn the wheel and press keys, like my own (D-67).

Layer 2 (adapter, Windows only). No safety rules here: servers/hands_logic.py checks everything first.
It uses Windows' SendInput, the same way a real mouse and keyboard talk to Windows, so every app (and every
browser tab) sees a normal click or key. The mouse pointer really moves, so I see where Kairo clicks.
Tests replace click(), wheel() and press() (tests/conftest.py), so no test moves my real mouse.
"""

import ctypes
import time
from ctypes import wintypes
from functools import cache
from typing import Any

from servers import screen

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSE_FLAGS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010)}  # (button down, button up)
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_NOTCH = 120
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x0001, 0x0002
SETTLE_SECONDS = 0.05  # after moving the pointer, so the page sees it hover before the click (menus open on hover)

# The keys Kairo may name, and their Windows key codes.
MODIFIERS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12}
KEYS: dict[str, int] = {
    "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "insert": 0x2D,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23, "pageup": 0x21,
    "pagedown": 0x22,
    **{f"f{number}": 0x6F + number for number in range(1, 13)},
    **{chr(code).lower(): code for code in range(ord("A"), ord("Z") + 1)},
    **{str(digit): 0x30 + digit for digit in range(10)},
    "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF, "`": 0xC0,
    "\\": 0xDC,
}
EXTENDED = {"delete", "insert", "up", "down", "left", "right", "home", "end", "pageup", "pagedown"}


def wait(seconds: float) -> None:
    """A short pause (tests replace it, so they never wait)."""
    time.sleep(seconds)


def click(x: int, y: int, button: str = "left", double: bool = False) -> None:
    """Move the pointer to (x, y) in real screen pixels and click there (twice for a double click)."""
    down, up = MOUSE_FLAGS[button]
    _move(x, y)
    for _ in range(2 if double else 1):
        _send([_mouse(down), _mouse(up)])


def wheel(x: int, y: int, notches: int) -> None:
    """Move the pointer to (x, y) and turn the wheel: negative = down (toward the end of the page)."""
    _move(x, y)
    _send([_mouse(MOUSEEVENTF_WHEEL, notches * WHEEL_NOTCH)])


def press(modifiers: list[str], key: str, times: int = 1) -> None:
    """Hold the modifiers, press the key `times` times, then let the modifiers go (like Ctrl+T)."""
    held = [_key(MODIFIERS[name]) for name in modifiers]
    let_go = [_key(MODIFIERS[name], up=True) for name in reversed(modifiers)]
    code, extended = KEYS[key], key in EXTENDED
    _send(held + [_key(code, extended=extended), _key(code, up=True, extended=extended)] * times + let_go)


# ---------- Windows' input records ----------


class _MouseInput(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _KeyboardInput(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _Union(ctypes.Union):
    _fields_ = [("mi", _MouseInput), ("ki", _KeyboardInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _Union)]


def _mouse(flags: int, data: int = 0) -> _Input:
    record = _Input(type=INPUT_MOUSE)
    record.union.mi = _MouseInput(0, 0, ctypes.c_uint32(data).value, flags, 0, 0)
    return record


def _key(code: int, up: bool = False, extended: bool = False) -> _Input:
    record = _Input(type=INPUT_KEYBOARD)
    flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if extended else 0)
    record.union.ki = _KeyboardInput(code, 0, flags, 0, 0)
    return record


def _move(x: int, y: int) -> None:
    screen._be_dpi_aware()  # (x, y) are real pixels, like the eyes' marks
    if not _user32().SetCursorPos(x, y):
        raise OSError("Windows did not let Kairo move the mouse pointer.")
    time.sleep(SETTLE_SECONDS)


def _send(records: list[_Input]) -> None:
    array = (_Input * len(records))(*records)
    sent = _user32().SendInput(len(records), array, ctypes.sizeof(_Input))
    if sent != len(records):
        raise OSError("Windows blocked Kairo's input (an app running as administrator may be in front).")


@cache
def _user32() -> Any:
    user32 = ctypes.WinDLL("user32")
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    return user32
