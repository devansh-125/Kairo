"""Typing on my real keyboard's behalf, and seeing what kind of place has the cursor (D-47).

Layer 2 (adapter, Windows only). The safety rules are in agent/typing_actions.py; this file only talks
to Windows:
- focused_spot(): what has the keyboard's focus, from UI Automation (Windows' accessibility system, the
  one screen readers use): a text box, a password field, a button... Nothing the user typed is read.
- browser_address(): the address in a browser window's address bar, so a bank or payment site is refused.
- send_text(): Windows' Unicode typing (SendInput), so any letter, Hindi or emoji arrives exactly.
  A line break is Shift+Enter (a new line, never "send"). press_enter(): one real Enter.
UI Automation is COM, and MCP runs tools in worker threads, so each question gets a fresh thread.
Tests replace every function that touches Windows (tests/conftest.py): no test types or reads my screen.
Tests: DK-25 to DK-35 in TEST_CASES.md.
"""

import ctypes
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any, TypeVar
from urllib.parse import urlsplit

Result = TypeVar("Result")

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0002, 0x0004
VK_SHIFT, VK_RETURN = 0x10, 0x0D
EDIT, DOCUMENT = 50004, 50030  # UI Automation's control types for a text box and a document
ADDRESS_BAR_NAMES = ("Address and search bar", "Search or enter address", "Search or enter web address")


@dataclass(frozen=True)
class Spot:
    """Where the cursor is: UI Automation's control type, class name, name, and "password"."""

    control_type: int
    class_name: str
    name: str
    password: bool

    @property
    def is_text(self) -> bool:
        return self.control_type in (EDIT, DOCUMENT)


def focused_spot() -> Spot:
    """What has the keyboard's focus right now. Its words (what is typed in it) are never read."""
    def read(automation: Any, _uia: Any) -> Spot:
        focused = automation.GetFocusedElement()
        return Spot(int(focused.CurrentControlType), str(focused.CurrentClassName or ""),
                    str(focused.CurrentName or "")[:200], bool(focused.CurrentIsPassword))

    return _with_automation(read)


def browser_address(handle: int) -> str | None:
    """The host in a browser window's address bar ("www.youtube.com"), "" when it is empty (a new tab),
    or None when Kairo cannot find the address bar."""
    def read(automation: Any, uia: Any) -> str | None:
        window = automation.ElementFromHandle(handle)
        is_edit = automation.CreatePropertyCondition(uia.UIA_ControlTypePropertyId, uia.UIA_EditControlTypeId)
        for name in ADDRESS_BAR_NAMES:  # Chrome and Edge, then Firefox; asking for exactly this one field is fast
            named = automation.CreatePropertyCondition(uia.UIA_NamePropertyId, name)
            bar = window.FindFirst(uia.TreeScope_Descendants, automation.CreateAndCondition(is_edit, named))
            if bar:
                return host_of(bar.GetCurrentPattern(uia.UIA_ValuePatternId).QueryInterface(
                    uia.IUIAutomationValuePattern).CurrentValue or "")
        return None

    return _with_automation(read)


def host_of(address: str) -> str:
    """The host in what an address bar shows ("youtube.com/watch?v=1" -> "youtube.com"), "" for none."""
    address = address.strip()
    if not address or " " in address:
        return ""  # empty, or a search typed into the bar
    return (urlsplit(address if "://" in address else f"https://{address}").hostname or "").lower()


def foreground_window() -> int:
    """The window in front right now (0 if none)."""
    return int(ctypes.windll.user32.GetForegroundWindow() or 0)


def send_text(text: str) -> None:
    """Type `text` as if on the keyboard. Line breaks are Shift+Enter (a new line, not "send")."""
    _send(key_presses(text))


def press_enter() -> None:
    _send([_key(VK_RETURN), _key(VK_RETURN, up=True)])


def key_presses(text: str) -> list["Input"]:
    """The keyboard records for `text`: each UTF-16 unit down and up (so emoji work), "\\n" as Shift+Enter."""
    records: list[Input] = []
    for character in text:
        if character == "\n":
            records += [_key(VK_SHIFT), _key(VK_RETURN), _key(VK_RETURN, up=True), _key(VK_SHIFT, up=True)]
            continue
        encoded = character.encode("utf-16-le")
        for unit in (int.from_bytes(encoded[i:i + 2], "little") for i in range(0, len(encoded), 2)):
            records += [_unicode(unit), _unicode(unit, up=True)]
    return records


# ---------- Windows' input records ----------


class _KeyboardInput(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _MouseInput(ctypes.Structure):  # only here so the record has the size Windows expects
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _Union(ctypes.Union):
    _fields_ = [("ki", _KeyboardInput), ("mi", _MouseInput)]


class Input(ctypes.Structure):
    """Windows' INPUT record (one key going down or up)."""

    _fields_ = [("type", wintypes.DWORD), ("union", _Union)]


def _key(code: int, up: bool = False) -> Input:
    return Input(INPUT_KEYBOARD, _Union(ki=_KeyboardInput(code, 0, KEYEVENTF_KEYUP if up else 0, 0, 0)))


def _unicode(unit: int, up: bool = False) -> Input:
    flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0)
    return Input(INPUT_KEYBOARD, _Union(ki=_KeyboardInput(0, unit, flags, 0, 0)))


def _send(records: list[Input]) -> None:
    if not records:
        return
    array = (Input * len(records))(*records)
    sent = ctypes.windll.user32.SendInput(len(records), array, ctypes.sizeof(Input))
    if sent != len(records):
        raise OSError(f"Windows accepted {sent} of {len(records)} key presses (an admin window, or input blocked).")


# ---------- UI Automation ----------


def _with_automation(job: Callable[[Any, Any], Result]) -> Result:
    """Run one job with UI Automation, in a fresh thread with COM switched on (MCP runs tools in worker threads)."""
    def in_own_thread() -> Result:
        import comtypes

        comtypes.CoInitialize()
        try:
            return job(*_automation())
        finally:
            comtypes.CoUninitialize()

    with ThreadPoolExecutor(max_workers=1) as worker:
        return worker.submit(in_own_thread).result()


def _automation() -> tuple[Any, Any]:
    """Windows' UI Automation object, and its names (made once by comtypes from Windows' own description)."""
    import comtypes.client

    uia = comtypes.client.GetModule("UIAutomationCore.dll")
    return comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation), uia
