"""Kairo's hands (D-67, D-70): click what its eyes saw, press keys and scroll, in any app and in any tab of any
browser window and any of MY Chrome profiles, like my own mouse and keyboard. No extension is needed.

Layer 1 (plain functions). desktop_server's click_on_screen, press_keys and scroll_screen are thin wrappers.
Before every click, key or wheel turn, Kairo checks, in this order:
1. Kairo is not stopped, and Windows is not locked.
2. The target: a mark from Kairo's latest look (never a look from before a Stop), or a spot in one of its pictures.
3. It is not covered (agent/screen_rules.py): not Kairo's own window, not a password app or a Windows password
   prompt, not someone else's Chrome profile, not a bank, payment, trading or password site, not a site Kairo
   cannot read. A menu or pop-up is checked through the window it belongs to.
4. It is not Windows itself (my choice, D-70): File Explorer, the desktop, the taskbar, the Start menu, search,
   Settings and Windows Security. Kairo has its own tools for files (journaled, undoable) and open_app for apps.
   And never a window open on Kairo's own folder (VS Code on kairo): Kairo never changes itself (D-14).
5. The window comes to the front (Chrome shows a page's buttons only then, and I see each step), and the spot
   is still that window's; for a mark, the thing there is still the thing Kairo saw.
6. What it would press: buying never; deleting never by Kairo's hand (I click it); uninstalling, ending a task,
   resetting or formatting never; running code or a command never (it is DANGEROUS and has no card yet): Enter,
   paste and a right-click in a terminal, Run and Debug buttons and F5 in an app. Send, post, submit or log in
   waits the countdown (D-64), so I can say no.
7. The kill switch once more, right before the click.
The log keeps the action and the app only (tool_runner), never the words of what was clicked.
Tests: HD-01 to HD-28 and HA-01 to HA-12 in TEST_CASES.md.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from agent import countdown, killswitch, screen_rules, web_rules
from agent.countdown import CANCELLED_NOTE
from agent.screen_rules import ScreenWindow
from agent.typing_actions import (
    BROWSERS,
    KAIRO_FOLDER,
    TERMINAL_CLASSES,
    TERMINAL_SPOT,
    TERMINALS,
)
from config import COUNTDOWN_SECONDS
from servers import chrome_window, hands, keyboard, screen, screen_logic
from servers.app_windows import SKIPPED_CLASSES, STORE_APP_HOST
from servers.screen_logic import Seen
from servers.secret_text import hide_secrets

MAX_TIMES = 20
SCROLL_NOTCHES = {"down": -5, "up": 5}  # one turn of 5 wheel notches: about half a screen
FRONT_SECONDS = 0.3  # after Chrome comes to the front, it needs a moment to show the page's buttons again
# Keys that open developer tools (a browser's, or an app built on one, like VS Code), where typed text runs as code.
DEVTOOLS = {("f12", ()), ("i", ("ctrl", "shift")), ("j", ("ctrl", "shift")), ("c", ("ctrl", "shift"))}
EDIT_KEYS = {"delete", "backspace"}
LINK = 50005  # UI Automation's control type for a link
SEARCH_WORDS = ("search", *keyboard.ADDRESS_BAR_NAMES)

# Windows itself (D-70, my choice): never, even with hands in every app.
WINDOWS_ITSELF = frozenset({"explorer.exe", "startmenuexperiencehost.exe", "searchhost.exe", "searchapp.exe",
                            "shellexperiencehost.exe", "shellhost.exe", "systemsettings.exe", "sechealthui.exe"})
SETTINGS_TITLES = frozenset({"Settings", "Windows Security"})  # Store-style apps share one host; the title names them
# Running code or a command is DANGEROUS (CLAUDE.md) and has no card yet, so the hands never do it.
CODE_EDITORS = frozenset({"code.exe", "code - insiders.exe", "cursor.exe", "windsurf.exe", "devenv.exe",
                          "pycharm64.exe", "idea64.exe", "notepad++.exe", "sublime_text.exe", "zed.exe"})
RUNS_CODE = re.compile(r"\b(run|debug|debugging|execute)\b", re.IGNORECASE)
PASTE_KEYS = {("v", ("ctrl",)), ("v", ("ctrl", "shift")), ("insert", ("shift",))}  # pasted line breaks run at once
NEVER_WORDS = re.compile(r"\b(uninstall|end task|end process( tree)?|reset (this )?pc|factory reset|"
                         r"format (the )?(disk|drive|volume|partition))\b", re.IGNORECASE)

LOOK_FIRST = ("Kairo has no look to click from (none yet, or it is from before a Stop). Call look_at_screen, "
              "then click by its mark or by a spot in its picture.")
WINDOWS_ITSELF_NOTE = ("Refused: that is part of Windows itself (File Explorer, the desktop, the taskbar, the Start "
                       "menu, search or Settings). Kairo's hands never work there (D-70): use Kairo's file tools for "
                       "files, open_app or switch_window for apps, and tell the user what to change in Settings.")
KAIROS_FOLDER = ("Refused: {app} is open on Kairo's own folder. Kairo never clicks or presses keys there, so it can "
                 "never change itself.")
COVERED = "Refused: that spot is {why}. Kairo never clicks or presses keys there."
CHANGED = ("The screen changed since Kairo looked: mark {mark} is now {now}. Nothing was clicked. "
           "Call look_at_screen again.")
MOVED = "Something else is on top of that spot now, so Kairo clicked nothing. Call look_at_screen again."
NOT_IN_FRONT = "Windows did not let Kairo bring {app} to the front, so it did nothing."
BUY = "Refused: \"{name}\" buys or pays. Kairo never buys or pays for anything."
DELETES = ("\"{name}\" deletes or removes something. Kairo's hands never delete: tell the user what to click, "
           "and they click it themselves.")
NEVER = ("Refused: \"{name}\" uninstalls a program, ends a task, resets or formats. Kairo's hands never do that: "
         "tell the user what to click (to remove a program, uninstall_app makes a card).")
RUNS_COMMAND = ("Refused: {what} would run a command in a terminal. Running a command needs the user's OK, and "
                "Kairo has no card for that yet: tell the user to do it themselves.")
RUNS = ("Refused: \"{name}\" runs code. That needs the user's OK, and Kairo has no card for that yet: tell the user "
        "to do it themselves.")
WATCH_NOTE = "Call watch_screen to see what happened (a new page, window or menu)."


class HandsError(ValueError):
    """Kairo's hands did nothing, and the message says why (written for the model and for me)."""


@dataclass(frozen=True)
class Target:
    """Where Kairo would act: the point, the window on top there, the app window it belongs to, and the site
    (for a browser; "" for any other app)."""

    point: tuple[int, int]
    window: ScreenWindow
    app: ScreenWindow
    site: str


# ---------- The three hands ----------


def click_on_screen(mark: int | None = None, at: list[int] | None = None, picture: int = 1, button: str = "left",
                    double: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """Click one thing in an app or browser window: a mark from the latest look, or `at` [x, y] in its picture."""
    started = datetime.now()
    _require_ready(started)
    if button not in hands.MOUSE_FLAGS:
        raise HandsError('button must be "left" or "right".')
    point, seen = _point(mark, at, picture, started)
    target = _target(point)
    if seen is not None and target.window.handle != seen.window:
        raise HandsError(MOVED)
    if dry_run:
        element = screen.element_at(*point)
        sends = _click_does(element, target, button) == "sensitive"
        return {"dry_run": True, "would_click": _described(element, target),
                "countdown_seconds": COUNTDOWN_SECONDS if sends else 0}
    _to_front(target)
    element = screen.element_at(*point)
    if seen is not None:
        _same_thing(mark, seen, element)
    clicked = _described(element, target)
    if _click_does(element, target, button) == "sensitive":
        what = f"Click \"{clicked['name']}\" in {target.app.app}"
        if not countdown.wait(what):
            return {"dry_run": False, "clicked": None, "cancelled": True, "note": CANCELLED_NOTE}
    _last_check(started, target)
    hands.click(*point, button=button, double=double)
    return {"dry_run": False, "clicked": clicked, "note": WATCH_NOTE}


def press_keys(keys: str, times: int = 1, dry_run: bool = False) -> dict[str, Any]:
    """Press one key or shortcut ("ctrl+t", "f11", "pagedown") in the app or browser window in front."""
    started = datetime.now()
    _require_ready(started)
    modifiers, key = parse_keys(keys)
    if not 1 <= times <= MAX_TIMES:
        raise HandsError(f"times must be from 1 to {MAX_TIMES}.")
    target = _front_app()
    spot = keyboard.focused_spot()
    sends = _check_keys(modifiers, key, spot, target)
    pressed = "+".join([*modifiers, key])
    if dry_run:
        return {"dry_run": True, "would_press": pressed, "times": times, "in": target.app.app,
                "countdown_seconds": COUNTDOWN_SECONDS if sends else 0}
    if sends and not countdown.wait(f"Press {pressed} in {target.app.app}"):
        return {"dry_run": False, "pressed": None, "cancelled": True, "note": CANCELLED_NOTE}
    _last_check(started, target, point=False)
    hands.press(list(modifiers), key, times)
    return {"dry_run": False, "pressed": pressed, "times": times, "in": target.app.app, "note": WATCH_NOTE}


def scroll_screen(direction: str = "down", mark: int | None = None, times: int = 1) -> dict[str, Any]:
    """Turn the mouse wheel over an app or browser window (its middle, or over a mark): "down" or "up"."""
    started = datetime.now()
    _require_ready(started)
    if direction not in SCROLL_NOTCHES:
        raise HandsError('direction must be "down" or "up".')
    if not 1 <= times <= MAX_TIMES:
        raise HandsError(f"times must be from 1 to {MAX_TIMES}.")
    if mark is None:
        target = _front_app()
    else:
        point, _seen = _point(mark, None, 1, started)
        target = _target(point)
    _to_front(target)
    _last_check(started, target)
    hands.wheel(*target.point, SCROLL_NOTCHES[direction] * times)
    return {"scrolled": direction, "times": times, "in": target.app.app, "note": WATCH_NOTE}


# ---------- Keys ----------


def parse_keys(keys: str) -> tuple[tuple[str, ...], str]:
    """"Ctrl+Shift+T" -> (("ctrl", "shift"), "t"). One key, with any of Ctrl, Shift and Alt held."""
    words = [word.strip().lower() for word in str(keys).split("+")]
    names = {"escape": "esc", "return": "enter", "del": "delete", "pgdn": "pagedown", "pgup": "pageup",
             "control": "ctrl", "arrowdown": "down", "arrowup": "up", "arrowleft": "left", "arrowright": "right"}
    words = [names.get(word, word) for word in words]
    if not words or any(not word for word in words):
        raise HandsError('Give one key or shortcut, like "f11", "ctrl+t" or "alt+left".')
    *modifiers, key = words
    if any(word not in hands.MODIFIERS for word in modifiers) or key not in hands.KEYS:
        raise HandsError(f'Kairo does not know the key "{keys}". Use names like "ctrl+t", "f11", "enter", "esc", '
                         '"tab", "pagedown", "alt+left" (one key, with Ctrl, Shift or Alt).')
    if len(set(modifiers)) != len(modifiers):
        raise HandsError(f'"{keys}" names a key twice.')
    order = [name for name in hands.MODIFIERS if name in modifiers]
    return tuple(order), key


def _check_keys(modifiers: tuple[str, ...], key: str, spot: keyboard.Spot, target: Target) -> bool:
    """Refuse what is unsafe; True if the keys may send something (then the countdown comes first)."""
    if (key, modifiers) in DEVTOOLS:
        raise HandsError("Refused: those keys open developer tools (a browser's, or an app's like VS Code's), where "
                         "typed text runs as code. Kairo never opens them.")
    typing = len(key) == 1 and not {"ctrl", "alt"} & set(modifiers)
    if typing:
        raise HandsError("Those keys type text. Use type_text to type (it checks the text box first).")
    pressed = "+".join([*modifiers, key])
    in_terminal = _is_terminal(target.app) or bool(TERMINAL_SPOT.search(spot.class_name) or
                                                   TERMINAL_SPOT.search(spot.name))
    if in_terminal and (key == "enter" or (key, modifiers) in PASTE_KEYS):
        raise HandsError(RUNS_COMMAND.format(what=f"Pressing {pressed} there"))
    if target.app.program in CODE_EDITORS and (key == "f5" or (key == "enter" and modifiers)):
        raise HandsError(RUNS.format(name=pressed))  # F5 starts the program; Shift/Ctrl+Enter runs the line or cell
    if key in EDIT_KEYS and not spot.is_text:
        raise HandsError(f"Refused: {key} outside a text box can delete things (an email, a file). "
                         "Ask the user to do it.")
    if key in ("enter", "space") and not spot.is_text:  # it presses the focused button or link
        focused = screen.Element("link" if spot.control_type == LINK else "button", spot.name, (0, 0, 0, 0))
        return _what_it_does(focused, target) == "sensitive"
    if key == "enter":
        return not any(word.lower() in spot.name.lower() for word in SEARCH_WORDS)
    return False


# ---------- Checks ----------


def _require_ready(started: datetime) -> None:
    if killswitch.stopped_since(started):
        raise HandsError(killswitch.message())
    if screen.screen_locked():
        raise HandsError("The screen is locked, so Kairo does nothing. Unlock Windows and ask again.")


def _point(mark: int | None, at: list[int] | None, picture: int, started: datetime) -> tuple[tuple[int, int],
                                                                                               Seen | None]:
    """The screen pixel to act on, and the mark seen there (None for a spot in a picture)."""
    if (mark is None) == (at is None):
        raise HandsError("Give either mark (a number from look_at_screen) or at ([x, y] in its picture).")
    look = screen_logic.latest_look()
    if look is None or killswitch.stopped_since(look.when):
        raise HandsError(LOOK_FIRST)
    if mark is not None:
        seen = look.marks.get(mark) if isinstance(mark, int) else None
        if seen is None:
            raise HandsError(f"There is no mark {mark} in Kairo's latest look "
                             f"({_range(look.marks)}). Call look_at_screen again.")
        return ((seen.box[0] + seen.box[2]) // 2, (seen.box[1] + seen.box[3]) // 2), seen
    if not isinstance(at, list | tuple) or len(at) != 2 or not all(isinstance(value, int) for value in at):
        raise HandsError("at must be [x, y]: whole pixels in the picture from look_at_screen.")
    if not 1 <= picture <= len(look.pictures):
        raise HandsError(f"There is no picture {picture}: Kairo's latest look has {len(look.pictures)}.")
    _label, box, scale = look.pictures[picture - 1]
    x, y = box[0] + round(at[0] / scale), box[1] + round(at[1] / scale)
    if not (box[0] <= x < box[2] and box[1] <= y < box[3]):
        raise HandsError(f"[{at[0]}, {at[1]}] is outside picture {picture}.")
    return (x, y), None


def _target(point: tuple[int, int]) -> Target:
    """The app window at this point, after every rule: not covered, not Windows itself, not Kairo's folder."""
    windows = _windows()
    window = windows.get(screen.window_at(*point))
    if window is None:
        raise HandsError("There is no window Kairo can act on at that spot.")
    return _checked(window, windows, point)


def _front_app() -> Target:
    """The app window in front (for keys and the wheel), with the same rules as a click."""
    windows = _windows()
    window = windows.get(keyboard.foreground_window())
    if window is None:
        raise HandsError("No window Kairo can use is in front. Bring the app to the front first "
                         "(switch_window).")
    box = window.box
    return _checked(window, windows, ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2))


def _windows() -> dict[int, ScreenWindow]:
    try:
        return {window.handle: window for window in screen.windows_on_screen()}
    except OSError as error:
        raise HandsError(f"Kairo could not check the windows on the screen ({error}), so it did nothing.") from error


def _checked(window: ScreenWindow, windows: dict[int, ScreenWindow], point: tuple[int, int]) -> Target:
    """An app window (or its menu) Kairo may act in: not covered (D-65, D-67), not Windows itself, not on Kairo's
    own folder (D-70). A browser's site is read for the answer."""
    app = _app_window(window, windows)
    for one in dict.fromkeys((window, app)):
        why = screen_rules.why_covered(one, keyboard.browser_address, screen.chrome_profile)
        if why:
            raise HandsError(COVERED.format(why=why))
        _never_there(one)
    site = (keyboard.browser_address(app.handle) or "") if app.program in BROWSERS else ""
    return Target(point, window, app, site)


def _never_there(window: ScreenWindow) -> None:
    """Windows itself (File Explorer, the desktop, the taskbar, Start, search, Settings), and Kairo's own folder."""
    if window.program in WINDOWS_ITSELF or window.kind in SKIPPED_CLASSES \
            or (window.program == STORE_APP_HOST and window.title in SETTINGS_TITLES):
        raise HandsError(WINDOWS_ITSELF_NOTE)
    if window.program not in BROWSERS and KAIRO_FOLDER.search(window.title):  # a web page may be named kairo
        raise HandsError(KAIROS_FOLDER.format(app=window.app or window.program))


def _is_terminal(window: ScreenWindow) -> bool:
    return window.program in TERMINALS or window.kind in TERMINAL_CLASSES


def _app_window(window: ScreenWindow, windows: dict[int, ScreenWindow]) -> ScreenWindow:
    """The app window a menu or pop-up belongs to (itself, for an app window)."""
    seen: set[int] = set()
    while not window.main and window.owner in windows and window.owner not in seen:
        seen.add(window.handle)
        window = windows[window.owner]
    return window


def _to_front(target: Target) -> None:
    """Bring the app to the front, unless its own menu or pop-up is there already (that would close it)."""
    front = keyboard.foreground_window()
    if front in (target.window.handle, target.app.handle):
        return
    if not chrome_window.raise_window(target.app.handle):
        raise HandsError(NOT_IN_FRONT.format(app=target.app.app))
    hands.wait(FRONT_SECONDS)


def _same_thing(mark: int | None, seen: Seen, element: screen.Element | None) -> None:
    """The thing at the mark must still be what Kairo saw (same kind and name), or the screen changed."""
    now_name = hide_secrets(element.name)[0] if element else ""
    if element is None or (element.kind, now_name) != (seen.kind, seen.name):
        now = f'{element.kind} "{now_name}"' if element else "nothing Kairo can name"
        raise HandsError(CHANGED.format(mark=mark, now=now))


def _click_does(element: screen.Element | None, target: Target, button: str) -> str:
    """What this click would do. A right-click in a terminal pastes (and a pasted line break runs it)."""
    if button == "right" and (_is_terminal(target.app) or (element and TERMINAL_SPOT.search(element.name))):
        raise HandsError(RUNS_COMMAND.format(what="A right-click there (it pastes)"))
    return _what_it_does(element, target)


def _what_it_does(element: screen.Element | None, target: Target) -> str:
    """"normal" or "sensitive" (send, post, submit, log in: the countdown). Buying, deleting, uninstalling and the
    like, and running code in an app raise."""
    if element is None:
        return "normal"
    words = {"kind": element.kind, "name": element.name}
    name = hide_secrets(element.name)[0]
    if web_rules.classify_click(words) == "buy":
        raise HandsError(BUY.format(name=name))
    if web_rules.click_deletes(words):
        raise HandsError(DELETES.format(name=name))
    if NEVER_WORDS.search(element.name):
        raise HandsError(NEVER.format(name=name))
    if target.app.program not in BROWSERS and RUNS_CODE.search(element.name):
        raise HandsError(RUNS.format(name=name))
    return web_rules.classify_click(words)


def _last_check(started: datetime, target: Target, point: bool = True) -> None:
    """Right before the click or key: not stopped, the app still in front, the spot still its own."""
    if killswitch.stopped_since(started):
        raise HandsError(killswitch.message())
    front = keyboard.foreground_window()
    if front not in (target.window.handle, target.app.handle):
        raise HandsError(f"{target.app.app} is not in front any more (the user may have switched away), "
                         "so Kairo did nothing.")
    if point and screen.window_at(*target.point) != target.window.handle:
        raise HandsError(MOVED)


def _described(element: screen.Element | None, target: Target) -> dict[str, Any]:
    """What is clicked, for the answer: its kind and name (secrets hidden), the app and the site (browsers)."""
    return {"kind": element.kind if element else "spot", "name": hide_secrets(element.name)[0] if element else "",
            "app": target.app.app, "site": target.site}


def _range(marks: dict[int, Seen]) -> str:
    return f"marks 1 to {max(marks)}" if marks else "it has no marks"
