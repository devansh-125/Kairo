"""Kairo's hands in the browser (D-67): click what its eyes saw, press keys and scroll, in any tab of any browser
window and any of MY Chrome profiles, like my own mouse and keyboard. No extension is needed.

Layer 1 (plain functions). desktop_server's click_on_screen, press_keys and scroll_screen are thin wrappers.
Before every click, key or wheel turn, Kairo checks, in this order:
1. Kairo is not stopped, and Windows is not locked.
2. The target: a mark from Kairo's latest look (never a look from before a Stop), or a spot in one of its pictures.
3. The window there is a browser (Chrome, Edge, Brave, Firefox...). Other apps stay as D-46 says: no clicks.
4. It is not covered (agent/screen_rules.py): not Kairo's own window, not a password app, not someone else's
   Chrome profile, not a bank, payment, trading or password site, not a site Kairo cannot read. A menu or pop-up
   is checked through the window it belongs to.
5. The window comes to the front (Chrome shows a page's buttons only then, and I see each step), and the spot
   is still that window's; for a mark, the thing there is still the thing Kairo saw.
6. What it would press: buying never; deleting never by Kairo's hand (I click it); send, post, submit or log in
   waits the countdown (D-64), so I can say no.
7. The kill switch once more, right before the click.
The log keeps the action and the app only (tool_runner), never the words of what was clicked.
Tests: HD-01 to HD-28 in TEST_CASES.md.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from agent import countdown, killswitch, screen_rules, web_rules
from agent.countdown import CANCELLED_NOTE
from agent.screen_rules import ScreenWindow
from agent.typing_actions import BROWSERS
from config import COUNTDOWN_SECONDS
from servers import chrome_window, hands, keyboard, screen, screen_logic
from servers.screen_logic import Seen
from servers.secret_text import hide_secrets

MAX_TIMES = 20
SCROLL_NOTCHES = {"down": -5, "up": 5}  # one turn of 5 wheel notches: about half a screen
FRONT_SECONDS = 0.3  # after Chrome comes to the front, it needs a moment to show the page's buttons again
# Keys that open the browser's developer tools, where typed text runs as code on the page.
DEVTOOLS = {("f12", ()), ("i", ("ctrl", "shift")), ("j", ("ctrl", "shift")), ("c", ("ctrl", "shift"))}
EDIT_KEYS = {"delete", "backspace"}
LINK = 50005  # UI Automation's control type for a link
SEARCH_WORDS = ("search", *keyboard.ADDRESS_BAR_NAMES)

LOOK_FIRST = ("Kairo has no look to click from (none yet, or it is from before a Stop). Call look_at_screen, "
              "then click by its mark or by a spot in its picture.")
NOT_A_BROWSER = ("Kairo's hands work only in browser windows for now (D-67): {app} is not one. Kairo can show it "
                 "(switch_window) and type in it (type_text), but not click or press keys there.")
COVERED = "Refused: that spot is {why}. Kairo never clicks or presses keys there."
CHANGED = ("The screen changed since Kairo looked: mark {mark} is now {now}. Nothing was clicked. "
           "Call look_at_screen again.")
MOVED = "Something else is on top of that spot now, so Kairo clicked nothing. Call look_at_screen again."
NOT_IN_FRONT = "Windows did not let Kairo bring {app} to the front, so it did nothing."
BUY = "Refused: \"{name}\" buys or pays. Kairo never buys or pays for anything."
DELETES = ("\"{name}\" deletes or removes something. Kairo's hands never delete: tell the user what to click, "
           "and they click it themselves.")
WATCH_NOTE = "Call watch_screen to see what happened (a new page or menu)."


class HandsError(ValueError):
    """Kairo's hands did nothing, and the message says why (written for the model and for me)."""


@dataclass(frozen=True)
class Target:
    """Where Kairo would act: the point, the window on top there, and the browser window it belongs to."""

    point: tuple[int, int]
    window: ScreenWindow
    browser: ScreenWindow
    site: str


# ---------- The three hands ----------


def click_on_screen(mark: int | None = None, at: list[int] | None = None, picture: int = 1, button: str = "left",
                    double: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """Click one thing in a browser window: a mark from the latest look, or `at` [x, y] in its picture."""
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
        sends = _what_it_does(element) == "sensitive"
        return {"dry_run": True, "would_click": _described(element, target),
                "countdown_seconds": COUNTDOWN_SECONDS if sends else 0}
    _to_front(target)
    element = screen.element_at(*point)
    if seen is not None:
        _same_thing(mark, seen, element)
    clicked = _described(element, target)
    if _what_it_does(element) == "sensitive":
        what = f"Click \"{clicked['name']}\" in {target.browser.app}"
        if not countdown.wait(what):
            return {"dry_run": False, "clicked": None, "cancelled": True, "note": CANCELLED_NOTE}
    _last_check(started, target)
    hands.click(*point, button=button, double=double)
    return {"dry_run": False, "clicked": clicked, "note": WATCH_NOTE}


def press_keys(keys: str, times: int = 1, dry_run: bool = False) -> dict[str, Any]:
    """Press one key or shortcut ("ctrl+t", "f11", "pagedown") in the browser window in front."""
    started = datetime.now()
    _require_ready(started)
    modifiers, key = parse_keys(keys)
    if not 1 <= times <= MAX_TIMES:
        raise HandsError(f"times must be from 1 to {MAX_TIMES}.")
    target = _front_browser()
    spot = keyboard.focused_spot()
    sends = _check_keys(modifiers, key, spot)
    pressed = "+".join([*modifiers, key])
    if dry_run:
        return {"dry_run": True, "would_press": pressed, "times": times, "in": target.browser.app,
                "countdown_seconds": COUNTDOWN_SECONDS if sends else 0}
    if sends and not countdown.wait(f"Press {pressed} in {target.browser.app}"):
        return {"dry_run": False, "pressed": None, "cancelled": True, "note": CANCELLED_NOTE}
    _last_check(started, target, point=False)
    hands.press(list(modifiers), key, times)
    return {"dry_run": False, "pressed": pressed, "times": times, "in": target.browser.app, "note": WATCH_NOTE}


def scroll_screen(direction: str = "down", mark: int | None = None, times: int = 1) -> dict[str, Any]:
    """Turn the mouse wheel over a browser window (its middle, or over a mark): "down" or "up"."""
    started = datetime.now()
    _require_ready(started)
    if direction not in SCROLL_NOTCHES:
        raise HandsError('direction must be "down" or "up".')
    if not 1 <= times <= MAX_TIMES:
        raise HandsError(f"times must be from 1 to {MAX_TIMES}.")
    if mark is None:
        target = _front_browser()
    else:
        point, _seen = _point(mark, None, 1, started)
        target = _target(point)
    _to_front(target)
    _last_check(started, target)
    hands.wheel(*target.point, SCROLL_NOTCHES[direction] * times)
    return {"scrolled": direction, "times": times, "in": target.browser.app, "note": WATCH_NOTE}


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


def _check_keys(modifiers: tuple[str, ...], key: str, spot: keyboard.Spot) -> bool:
    """Refuse what is unsafe; True if the keys may send something (then the countdown comes first)."""
    if (key, modifiers) in DEVTOOLS:
        raise HandsError("Refused: those keys open the browser's developer tools, where typed text runs as code. "
                         "Kairo never opens them.")
    typing = len(key) == 1 and not {"ctrl", "alt"} & set(modifiers)
    if typing:
        raise HandsError("Those keys type text. Use type_text to type (it checks the text box first).")
    if key in EDIT_KEYS and not spot.is_text:
        raise HandsError(f"Refused: {key} outside a text box can delete things on a page (an email, a file). "
                         "Ask the user to do it.")
    if key in ("enter", "space") and not spot.is_text:  # it presses the focused button or link
        focused = screen.Element("link" if spot.control_type == LINK else "button", spot.name, (0, 0, 0, 0))
        return _what_it_does(focused) == "sensitive"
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
    """The browser window at this point, after every rule: a browser, mine, and nothing private."""
    windows = _windows()
    window = windows.get(screen.window_at(*point))
    if window is None:
        raise HandsError("There is no window Kairo can act on at that spot.")
    return _checked(window, windows, point)


def _front_browser() -> Target:
    """The browser window in front (for keys and the wheel), with the same rules as a click."""
    windows = _windows()
    window = windows.get(keyboard.foreground_window())
    if window is None:
        raise HandsError("No window Kairo can use is in front. Bring the browser to the front first "
                         "(switch_window).")
    box = window.box
    return _checked(window, windows, ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2))


def _windows() -> dict[int, ScreenWindow]:
    try:
        return {window.handle: window for window in screen.windows_on_screen()}
    except OSError as error:
        raise HandsError(f"Kairo could not check the windows on the screen ({error}), so it did nothing.") from error


def _checked(window: ScreenWindow, windows: dict[int, ScreenWindow], point: tuple[int, int]) -> Target:
    """A browser window (or its menu), not covered: not someone else's profile, not a private site (D-65, D-67)."""
    browser = _app_window(window, windows)
    if browser.program not in BROWSERS or window.program not in BROWSERS:
        raise HandsError(NOT_A_BROWSER.format(app=browser.app or browser.program or "that window"))
    for one in dict.fromkeys((window, browser)):
        why = screen_rules.why_covered(one, keyboard.browser_address, screen.chrome_profile)
        if why:
            raise HandsError(COVERED.format(why=why))
    return Target(point, window, browser, keyboard.browser_address(browser.handle) or "")


def _app_window(window: ScreenWindow, windows: dict[int, ScreenWindow]) -> ScreenWindow:
    """The app window a menu or pop-up belongs to (itself, for an app window)."""
    seen: set[int] = set()
    while not window.main and window.owner in windows and window.owner not in seen:
        seen.add(window.handle)
        window = windows[window.owner]
    return window


def _to_front(target: Target) -> None:
    """Bring the browser to the front, unless its own menu or pop-up is there already (that would close it)."""
    front = keyboard.foreground_window()
    if front in (target.window.handle, target.browser.handle):
        return
    if not chrome_window.raise_window(target.browser.handle):
        raise HandsError(NOT_IN_FRONT.format(app=target.browser.app))
    hands.wait(FRONT_SECONDS)


def _same_thing(mark: int | None, seen: Seen, element: screen.Element | None) -> None:
    """The thing at the mark must still be what Kairo saw (same kind and name), or the screen changed."""
    now_name = hide_secrets(element.name)[0] if element else ""
    if element is None or (element.kind, now_name) != (seen.kind, seen.name):
        now = f'{element.kind} "{now_name}"' if element else "nothing Kairo can name"
        raise HandsError(CHANGED.format(mark=mark, now=now))


def _what_it_does(element: screen.Element | None) -> str:
    """"normal" or "sensitive" (send, post, submit, log in: the countdown). Buying and deleting raise."""
    if element is None:
        return "normal"
    words = {"kind": element.kind, "name": element.name}
    name = hide_secrets(element.name)[0]
    if web_rules.classify_click(words) == "buy":
        raise HandsError(BUY.format(name=name))
    if web_rules.click_deletes(words):
        raise HandsError(DELETES.format(name=name))
    return web_rules.classify_click(words)


def _last_check(started: datetime, target: Target, point: bool = True) -> None:
    """Right before the click or key: not stopped, the browser still in front, the spot still its own."""
    if killswitch.stopped_since(started):
        raise HandsError(killswitch.message())
    front = keyboard.foreground_window()
    if front not in (target.window.handle, target.browser.handle):
        raise HandsError(f"{target.browser.app} is not in front any more (the user may have switched away), "
                         "so Kairo did nothing.")
    if point and screen.window_at(*target.point) != target.window.handle:
        raise HandsError(MOVED)


def _described(element: screen.Element | None, target: Target) -> dict[str, Any]:
    """What is clicked, for the answer: its kind and name (secrets hidden), the app and the site."""
    return {"kind": element.kind if element else "spot", "name": hide_secrets(element.name)[0] if element else "",
            "app": target.browser.app, "site": target.site}


def _range(marks: dict[int, Seen]) -> str:
    return f"marks 1 to {max(marks)}" if marks else "it has no marks"
