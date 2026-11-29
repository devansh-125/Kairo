"""The kill-switch key (Ctrl+Alt+K): it works from anywhere in Windows while the desktop app runs (D-31).

Layer 5 (interface). Windows' RegisterHotKey reserves the key combination for Kairo. A background
thread waits for Windows' messages, and a press calls the given function (killswitch.stop). If
another app already owns the combination, Windows says no and `error` says why: the panel shows it,
and the Stop button still works. The key is set in config.py (KILL_SWITCH_KEY).
Tests: K-11 in TEST_CASES.md, test_hotkey.py.
"""

import ctypes
import threading
from collections.abc import Callable
from ctypes import wintypes

MODIFIERS = {"ctrl": 0x0002, "alt": 0x0001, "shift": 0x0004, "win": 0x0008}
MOD_NOREPEAT = 0x4000  # holding the keys down counts as one press
NAMED_KEYS = {"end": 0x23, "home": 0x24, "pause": 0x13, "insert": 0x2D, "delete": 0x2E, "escape": 0x1B,
              **{f"f{number}": 0x6F + number for number in range(1, 25)}}
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
HOTKEY_ID = 1


class HotkeyError(ValueError):
    """A key combination Kairo cannot read, like "Ctrl+" or "Banana"."""


def parse_key(text: str) -> tuple[int, int]:
    """'Ctrl+Alt+K' -> (Windows modifier flags, Windows key code). At least one modifier is needed,
    so an everyday key like K alone can never stop Kairo by accident."""
    *modifier_names, key = [part.strip().lower() for part in text.split("+")]
    flags = 0
    for name in modifier_names:
        if name not in MODIFIERS:
            raise HotkeyError(f"Unknown key {name!r} in {text!r}. Use Ctrl, Alt, Shift or Win.")
        flags |= MODIFIERS[name]
    if not flags:
        raise HotkeyError(f"{text!r} needs Ctrl, Alt, Shift or Win, so it is never pressed by accident.")
    if len(key) == 1 and key.isalnum() and key.isascii():
        return flags, ord(key.upper())
    if key in NAMED_KEYS:
        return flags, NAMED_KEYS[key]
    raise HotkeyError(f"Unknown key {key!r} in {text!r}.")


class HotkeyListener:
    """Listens for one key combination anywhere in Windows, in its own thread."""

    def __init__(self, key_text: str, on_press: Callable[[], None]) -> None:
        self.key_text = key_text
        self.modifiers, self.key = parse_key(key_text)
        self.on_press = on_press
        self.error = ""  # why Windows refused the key, if it did
        self.ready = threading.Event()
        self._thread_id = 0

    def start(self) -> None:
        """Start listening. Waits up to 2 seconds to know if Windows gave us the key (see `error`)."""
        threading.Thread(target=self._listen, name="kill-switch-key", daemon=True).start()
        self.ready.wait(timeout=2)

    def stop(self) -> None:
        """Stop listening and give the key back to Windows."""
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    def _listen(self) -> None:
        """Runs in the background thread. A hotkey belongs to the thread that registered it."""
        user32 = ctypes.windll.user32
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, HOTKEY_ID, self.modifiers | MOD_NOREPEAT, self.key):
            self.error = f"{self.key_text} is already used by another app, so it cannot stop Kairo. Use the Stop button."
            self.ready.set()
            return
        self.ready.set()
        try:
            message = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == WM_HOTKEY and message.wParam == HOTKEY_ID:
                    self.on_press()
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)
