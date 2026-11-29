"""Unit tests for interfaces/hotkey.py: the kill-switch key (K-11, D-31).

The real-key test reserves a combination nobody uses (Ctrl+Alt+Shift+F24), presses it with
Windows' own keyboard events, and checks Kairo heard it. It never touches Ctrl+Alt+K.
"""

import ctypes
import threading
import time

import pytest

from interfaces.hotkey import HotkeyError, HotkeyListener, parse_key

CTRL, ALT, SHIFT, WIN = 0x0002, 0x0001, 0x0004, 0x0008


@pytest.mark.parametrize(("text", "expected"), [
    ("Ctrl+Alt+K", (CTRL | ALT, ord("K"))), ("ctrl + alt + k", (CTRL | ALT, ord("K"))),
    ("Ctrl+Shift+F12", (CTRL | SHIFT, 0x7B)), ("Win+Alt+End", (WIN | ALT, 0x23)), ("Ctrl+Alt+7", (CTRL | ALT, ord("7"))),
])
def test_parse_key(text: str, expected: tuple[int, int]) -> None:
    assert parse_key(text) == expected


@pytest.mark.parametrize(("text", "reason"), [
    ("K", "needs Ctrl, Alt, Shift or Win"), ("Ctrl+Banana", "Unknown key 'banana'"),
    ("Hyper+K", "Unknown key 'hyper'"), ("Ctrl+", "Unknown key ''"),
])
def test_bad_keys(text: str, reason: str) -> None:
    """A key alone could stop Kairo by accident, so at least one modifier is required."""
    with pytest.raises(HotkeyError, match=reason):
        parse_key(text)


def press(*codes: int) -> None:
    """Press keys down in order, then release them in reverse, like fingers on a keyboard."""
    user32 = ctypes.windll.user32
    for code in codes:
        user32.keybd_event(code, 0, 0, 0)
    for code in reversed(codes):
        user32.keybd_event(code, 0, 0x0002, 0)


def test_a_real_press_reaches_kairo_and_a_taken_key_says_so() -> None:
    """K-11 with a harmless key: Windows delivers the press; a second listener is refused politely."""
    pressed = threading.Event()
    listener = HotkeyListener("Ctrl+Alt+Shift+F24", pressed.set)
    listener.start()
    try:
        assert listener.error == ""
        second = HotkeyListener("Ctrl+Alt+Shift+F24", lambda: None)
        second.start()
        assert "already used by another app" in second.error
        press(0x11, 0x12, 0x10, 0x87)  # Ctrl, Alt, Shift, F24
        assert pressed.wait(timeout=5)
    finally:
        listener.stop()
    time.sleep(0.2)
    third = HotkeyListener("Ctrl+Alt+Shift+F24", lambda: None)
    third.start()  # after stop() the key was given back to Windows
    assert third.error == ""
    third.stop()
