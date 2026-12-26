"""Kairo's eyes, the Windows part: grab the screen, list the windows on it, and read their buttons (D-65).

Layer 2 (adapter, Windows only). No safety rules here (agent/screen_rules.py and servers/screen_logic.py):
- monitors() and grab(): the pixels, through mss (open source, MIT): every monitor, in real pixels.
- windows_on_screen(): every visible window, front to back, with its box, so Kairo knows what to cover.
- window_at(): which window is really on top at a point, so a button hidden behind another window is skipped.
- elements(): a window's buttons, links, text boxes... from UI Automation (Windows' accessibility system,
  the one screen readers use). Only names, kinds and boxes: never what is typed in a box.
- screen_locked(): True while Windows is locked (Kairo then does not look).
- chrome_profile(): which Chrome profile a window belongs to, from the ID Chrome gives each window for the
  taskbar ("Chrome.UserData.Profile13"), so another person's profile can be left alone (D-67).
- element_at(): the thing under one point (a button, a link), so Kairo's hands know what they would click.
Nothing here saves a picture: pixels stay in memory and are gone after the answer.
Tests replace every function here (tests/conftest.py), so no test looks at my real screen.
"""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from functools import cache
from typing import Any

from comtypes import COMMETHOD, GUID, IUnknown
from PIL import Image

from agent.screen_rules import ScreenWindow
from servers import app_windows, keyboard

GW_OWNER, GA_ROOT = 4, 2
DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
UOI_NAME, DESKTOP_READOBJECTS = 2, 0x0001
PER_MONITOR_AWARE_V2 = -4
WS_EX_TRANSPARENT, WS_EX_LAYERED = 0x00000020, 0x00080000
MAX_ELEMENTS_PER_WINDOW = 400
PARENTS_TO_TRY = 6  # element_at: from the words under a point up to the button or link they are part of
APP_ID_KEY = ("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}", 5)  # Windows' "System.AppUserModel.ID" of a window
VT_LPWSTR = 31
HRESULT = ctypes.HRESULT

# The UI Automation kinds a person can click or type in, and the word Kairo uses for each.
CLICKABLE = {
    50000: "button", 50002: "checkbox", 50003: "dropdown", 50004: "text box", 50005: "link",
    50007: "list item", 50011: "menu item", 50013: "radio button", 50015: "slider", 50016: "spinner",
    50019: "tab", 50024: "tree item", 50029: "cell", 50030: "document", 50031: "split button",
}


@dataclass(frozen=True)
class Monitor:
    """One monitor: its number (1 = the first, as Windows counts them) and where it is, in real pixels."""

    number: int
    left: int
    top: int
    width: int
    height: int
    primary: bool = False

    @property
    def box(self) -> tuple[int, int, int, int]:
        return self.left, self.top, self.left + self.width, self.top + self.height


@dataclass(frozen=True)
class Element:
    """A thing a person can click or type in: its kind ("button"), its name ("Send") and its box."""

    kind: str
    name: str
    box: tuple[int, int, int, int]
    enabled: bool = True


def monitors() -> list[Monitor]:
    """Every monitor, in Windows' order."""
    import mss

    with mss.MSS() as grabber:
        return [Monitor(number, int(one["left"]), int(one["top"]), int(one["width"]), int(one["height"]),
                        bool(one.get("is_primary", False)))
                for number, one in enumerate(grabber.monitors[1:], start=1)]


def grab(box: tuple[int, int, int, int]) -> Image.Image:
    """The pixels inside (left, top, right, bottom), as an RGB picture. Never saved to a file."""
    import mss

    left, top, right, bottom = box
    with mss.MSS() as grabber:
        shot = grabber.grab({"left": left, "top": top, "width": right - left, "height": bottom - top})
    return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def windows_on_screen() -> list[ScreenWindow]:
    """Every visible window, front to back: app windows, and also menus, pop-ups and tool windows,
    because those can show private things too. Minimized and hidden ("cloaked") windows are left out."""
    _be_dpi_aware()
    user32 = _user32()
    found: list[ScreenWindow] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(handle: int, _extra: int) -> bool:
        if user32.IsWindowVisible(handle) and not user32.IsIconic(handle) and not _cloaked(handle):
            box = _box_of(handle)
            if box[2] > box[0] and box[3] > box[1]:
                found.append(_screen_window(user32, handle, box))
        return True

    if not user32.EnumWindows(each, 0):
        raise OSError("Windows did not list the windows on the screen.")
    return found


def window_at(x: int, y: int) -> int:
    """The top-level window really on top at this point (0 if none)."""
    _be_dpi_aware()
    user32 = _user32()
    child = user32.WindowFromPoint(wintypes.POINT(x, y))
    return int(user32.GetAncestor(child, GA_ROOT) or 0) if child else 0


def elements(handle: int) -> list[Element]:
    """The things to click or type in inside one window, from UI Automation, in one fast question.
    A window that does not answer (it is busy, or it does not support UI Automation) gives []."""
    def read(automation: Any, uia: Any) -> list[Element]:
        window = automation.ElementFromHandle(handle)
        cache_request = automation.CreateCacheRequest()
        for name in ("UIA_NamePropertyId", "UIA_ControlTypePropertyId", "UIA_BoundingRectanglePropertyId",
                     "UIA_IsEnabledPropertyId"):
            cache_request.AddProperty(getattr(uia, name))
        kinds = None
        for kind in CLICKABLE:
            one = automation.CreatePropertyCondition(uia.UIA_ControlTypePropertyId, kind)
            kinds = one if kinds is None else automation.CreateOrCondition(kinds, one)
        on_screen = automation.CreatePropertyCondition(uia.UIA_IsOffscreenPropertyId, False)
        found = window.FindAllBuildCache(uia.TreeScope_Descendants,
                                         automation.CreateAndCondition(on_screen, kinds), cache_request)
        result: list[Element] = []
        for number in range(min(found.Length if found else 0, MAX_ELEMENTS_PER_WINDOW)):
            item = found.GetElement(number)
            rect = item.CachedBoundingRectangle
            result.append(Element(CLICKABLE.get(int(item.CachedControlType), "item"),
                                  str(item.CachedName or "")[:200],
                                  (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
                                  bool(item.CachedIsEnabled)))
        return result

    _be_dpi_aware()
    try:
        return keyboard._with_automation(read)
    except Exception:  # noqa: BLE001 - a busy or odd window (COMError, a timeout): no buttons, never a crash
        return []


def element_at(x: int, y: int) -> Element | None:
    """The thing a click at this point would hit: the button, link or box under it (from the words or
    picture under the point up to the thing they belong to). None if Windows cannot say."""
    def read(automation: Any, uia: Any) -> Element | None:
        item = automation.ElementFromPoint(uia.tagPOINT(x, y))
        walker = automation.ControlViewWalker
        first = item
        for _ in range(PARENTS_TO_TRY):
            if not item or int(item.CurrentControlType) in CLICKABLE:
                break
            item = walker.GetParentElement(item)
        item = item if item and int(item.CurrentControlType) in CLICKABLE else first
        if not item:
            return None
        rect = item.CurrentBoundingRectangle
        return Element(CLICKABLE.get(int(item.CurrentControlType), "item"), str(item.CurrentName or "")[:200],
                       (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
                       bool(item.CurrentIsEnabled))

    _be_dpi_aware()
    try:
        return keyboard._with_automation(read)
    except Exception:  # noqa: BLE001 - Windows could not say: the caller treats it as "unknown"
        return None


def chrome_profile(handle: int) -> str | None:
    """The Chrome profile this window belongs to ("Default", "Profile13"), or None if Kairo cannot read it
    (then it is never counted as mine). Read from the window's taskbar ID, which Chrome sets per profile."""
    try:
        return profile_from_app_id(_app_id(handle))
    except OSError:
        return None


def profile_from_app_id(app_id: str) -> str | None:
    """Chrome's taskbar ID -> the profile: "Chrome" is the Default profile, "Chrome.UserData.Profile13" is
    Profile 13, and an installed web app adds its own part ("Chrome._crx_ab.UserData.Profile3"). Anything
    else (another browser, nothing) is None."""
    parts = app_id.split(".") if app_id else []
    if not parts or parts[0] != "Chrome":
        return None
    if "UserData" in parts:
        after = parts.index("UserData") + 1
        return parts[after] if after < len(parts) and parts[after] else None
    return "Default"


def screen_locked() -> bool:
    """True while Windows is locked (the lock screen owns the keyboard). If Kairo cannot tell, it counts as locked."""
    user32 = _user32()
    desktop = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
    if not desktop:
        return True
    try:
        name = ctypes.create_unicode_buffer(64)
        needed = wintypes.DWORD()
        if not user32.GetUserObjectInformationW(desktop, UOI_NAME, name, ctypes.sizeof(name), ctypes.byref(needed)):
            return True
        return name.value.lower() != "default"
    finally:
        user32.CloseDesktop(desktop)


# ---------- Helpers ----------


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", ctypes.c_ulong)]


class _PropVariant(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("reserved", ctypes.c_ushort * 3), ("value", ctypes.c_void_p),
                ("more", ctypes.c_void_p)]


class _IPropertyStore(IUnknown):
    _iid_ = GUID("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")
    _methods_ = [  # noqa: RUF012 - comtypes reads the class attribute
        COMMETHOD([], HRESULT, "GetCount", (["out"], ctypes.POINTER(ctypes.c_ulong))),
        COMMETHOD([], HRESULT, "GetAt", (["in"], ctypes.c_ulong), (["in"], ctypes.POINTER(_PropertyKey))),
        COMMETHOD([], HRESULT, "GetValue", (["in"], ctypes.POINTER(_PropertyKey)),
                  (["in"], ctypes.POINTER(_PropVariant))),
    ]


def _app_id(handle: int) -> str:
    """The window's taskbar ID ("" if it has none of its own)."""
    store = ctypes.POINTER(_IPropertyStore)()
    result = ctypes.windll.shell32.SHGetPropertyStoreForWindow(
        wintypes.HWND(handle), ctypes.byref(_IPropertyStore._iid_), ctypes.byref(store))
    if result != 0 or not store:
        raise OSError(f"Windows gave no properties for window {handle}.")
    key, value = _PropertyKey(GUID(APP_ID_KEY[0]), APP_ID_KEY[1]), _PropVariant()
    try:
        store.GetValue(ctypes.byref(key), ctypes.byref(value))  # type: ignore[attr-defined]  # comtypes adds it
        return ctypes.wstring_at(value.value) if value.vt == VT_LPWSTR and value.value else ""
    finally:
        if value.vt:
            ctypes.windll.ole32.PropVariantClear(ctypes.byref(value))


def _screen_window(user32: Any, handle: int, box: tuple[int, int, int, int]) -> ScreenWindow:
    owner = int(user32.GetWindow(handle, GW_OWNER) or 0)
    title = app_windows._text(user32.GetWindowTextW, handle).strip()
    style = user32.GetWindowLongPtrW(handle, app_windows.GWL_EXSTYLE)
    main = bool(title) and not owner and not style & app_windows.WS_EX_TOOLWINDOW
    process = wintypes.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(process))
    return ScreenWindow(handle=int(handle), program=app_windows.program_of(process.value),
                        kind=app_windows._text(user32.GetClassNameW, handle), title=title, box=box,
                        main=main, owner=owner, app=app_windows.app_name(process.value, title) if main else "",
                        solid=not style & (WS_EX_LAYERED | WS_EX_TRANSPARENT))


def _box_of(handle: int) -> tuple[int, int, int, int]:
    """The window's box as it looks (without Windows' invisible resize border), else its plain box."""
    rect = wintypes.RECT()
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(handle), DWMWA_EXTENDED_FRAME_BOUNDS,
                                                  ctypes.byref(rect), ctypes.sizeof(rect)) != 0:
        _user32().GetWindowRect(handle, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def _cloaked(handle: int) -> bool:
    cloaked = ctypes.c_int(0)
    ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(handle), DWMWA_CLOAKED, ctypes.byref(cloaked),
                                               ctypes.sizeof(cloaked))
    return bool(cloaked.value)


@cache
def _be_dpi_aware() -> None:
    """Count in real pixels, like mss, so window boxes, buttons and pictures line up on a scaled screen
    (150 %). Done once; this runs only in desktop_server's own process, never in Kairo's panel."""
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(PER_MONITOR_AWARE_V2))


@cache
def _user32() -> Any:
    """Its own user32 with exact argument types (handles are pointer-sized on 64-bit Windows), so the
    shared one in app_windows is never changed."""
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
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user32.OpenInputDesktop.restype = wintypes.HANDLE
    user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                 ctypes.POINTER(wintypes.DWORD)]
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    return user32
