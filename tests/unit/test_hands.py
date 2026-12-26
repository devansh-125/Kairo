"""Unit tests for Kairo's hands in the browser (D-67): which Chrome profile is mine, and every check before a
click, a key or a wheel turn.

The desk is a FAKE (no test moves my real mouse or presses a real key, tests/conftest.py): made-up windows,
addresses, profiles and buttons, a fake front window and a fake countdown.
Tests: HD-01 to HD-26 in TEST_CASES.md.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import pytest

from agent import countdown, killswitch
from agent.screen_rules import (
    OTHERS_PROFILE,
    PART_OF_HIDDEN,
    PRIVATE_SITE,
    UNREADABLE_SITE,
    ScreenWindow,
    covered_windows,
    is_my_profile,
    why_covered,
)
from servers import chrome_window, hands, hands_logic, keyboard, screen, screen_logic
from servers.hands_logic import HandsError
from servers.screen import Element, profile_from_app_id
from servers.screen_logic import Look, Seen

EDIT, BUTTON = 50004, 50000
ADDRESS_BAR = keyboard.Spot(EDIT, "OmniboxViewViews", "Address and search bar", False)

CHROME = ScreenWindow(1, "chrome.exe", "Chrome_WidgetWin_1", "Kesariya - YouTube - Google Chrome", (0, 0, 1000, 600),
                      True, app="Google Chrome")
NOTEPAD = ScreenWindow(2, "notepad.exe", "Notepad", "notes.txt - Notepad", (1000, 0, 1600, 600), True, app="Notepad")
FRIENDS_CHROME = ScreenWindow(3, "chrome.exe", "Chrome_WidgetWin_1", "Inbox - Gmail - Google Chrome",
                              (1600, 0, 2000, 600), True, app="Google Chrome")
VS_CODE = 99  # the window in front at the start (not on the part of the screen Kairo acts on)
LINK = Element("link", "Kesariya", (100, 100, 300, 140))
SEND = Element("button", "Send", (100, 200, 200, 240))


@dataclass
class Desk:
    """A fake screen with windows front to back, and a fake mouse and keyboard that only write down."""

    windows: list[ScreenWindow] = field(default_factory=lambda: [CHROME, NOTEPAD, FRIENDS_CHROME])
    addresses: dict[int, str | None] = field(default_factory=lambda: {1: "www.youtube.com", 3: "mail.google.com"})
    profiles: dict[int, str | None] = field(default_factory=lambda: {1: "Profile3", 3: "Profile17"})
    things: dict[int, list[Element]] = field(default_factory=lambda: {1: [LINK, SEND]})
    front: int = VS_CODE
    spot: keyboard.Spot = ADDRESS_BAR
    windows_says_yes: bool = True
    cover_after_raise: ScreenWindow | None = None
    say_no: bool = False
    stop_during_countdown: bool = False
    raised: list[int] = field(default_factory=list)
    clicks: list[tuple[Any, ...]] = field(default_factory=list)
    presses: list[tuple[Any, ...]] = field(default_factory=list)
    wheels: list[tuple[int, int, int]] = field(default_factory=list)
    countdowns: list[str] = field(default_factory=list)

    def window_at(self, x: int, y: int) -> int:
        for one in self.windows:
            if one.box[0] <= x < one.box[2] and one.box[1] <= y < one.box[3]:
                return one.handle
        return 0

    def element_at(self, x: int, y: int) -> Element | None:
        for thing in self.things.get(self.window_at(x, y), []):
            if thing.box[0] <= x < thing.box[2] and thing.box[1] <= y < thing.box[3]:
                return thing
        return None

    def raise_window(self, handle: int) -> bool:
        self.raised.append(handle)
        if self.windows_says_yes:
            self.front = handle
            if self.cover_after_raise:
                self.windows.insert(0, self.cover_after_raise)
        return self.windows_says_yes

    def wait(self, what: str, detail: str = "") -> bool:
        self.countdowns.append(what)
        if self.stop_during_countdown:
            killswitch.stop("hotkey")
        return not self.say_no


@pytest.fixture
def desk(monkeypatch: pytest.MonkeyPatch) -> Desk:
    fake = Desk()
    monkeypatch.setattr(screen, "screen_locked", lambda: False)
    monkeypatch.setattr(screen, "windows_on_screen", lambda: list(fake.windows))
    monkeypatch.setattr(screen, "window_at", fake.window_at)
    monkeypatch.setattr(screen, "element_at", fake.element_at)
    monkeypatch.setattr(screen, "chrome_profile", lambda handle: fake.profiles.get(handle))
    monkeypatch.setattr(keyboard, "browser_address", lambda handle: fake.addresses.get(handle, ""))
    monkeypatch.setattr(keyboard, "foreground_window", lambda: fake.front)
    monkeypatch.setattr(keyboard, "focused_spot", lambda: fake.spot)
    monkeypatch.setattr(chrome_window, "raise_window", fake.raise_window)
    monkeypatch.setattr(countdown, "wait", fake.wait)
    monkeypatch.setattr(hands, "wait", lambda seconds: None)
    monkeypatch.setattr(hands, "click", lambda x, y, button="left", double=False: fake.clicks.append((x, y, button,
                                                                                                       double)))
    monkeypatch.setattr(hands, "press", lambda modifiers, key, times=1: fake.presses.append((modifiers, key, times)))
    monkeypatch.setattr(hands, "wheel", lambda x, y, notches: fake.wheels.append((x, y, notches)))
    monkeypatch.setattr("agent.screen_rules.MY_CHROME_PROFILES", frozenset({"Default", "Profile 3"}))
    return fake


def look(monkeypatch: pytest.MonkeyPatch, marks: dict[int, tuple[int, Element]] | None = None, scale: float = 1.0,
         when: datetime | None = None) -> None:
    """Pretend Kairo just looked: these marks (window, thing), one picture of the whole 2000x600 screen."""
    seen = {number: Seen(handle, thing.box, thing.kind, thing.name)
            for number, (handle, thing) in (marks or {1: (1, LINK)}).items()}
    monkeypatch.setattr(screen_logic, "_latest", Look(when or datetime.now(), seen,
                                                      [("monitor 1", (0, 0, 2000, 600), scale)]))


# ---------- Which Chrome profile is mine (HD-01 to HD-03) ----------


@pytest.mark.parametrize(("app_id", "profile"), [
    ("Chrome", "Default"), ("Chrome.UserData.Profile13", "Profile13"), ("Chrome._crx_ab.UserData.Profile3", "Profile3"),
    ("Chrome._crx_ab", "Default"), ("MSEdge.UserData.Default", None), ("", None), ("Chrome.UserData.", None),
])
def test_the_profile_comes_from_the_windows_taskbar_id(app_id: str, profile: str | None) -> None:
    """HD-01."""
    assert profile_from_app_id(app_id) == profile


def test_only_my_profiles_count_and_unreadable_is_never_mine() -> None:
    """HD-02: folder names with spaces match Chrome's IDs without them; None fails closed."""
    mine = {"Default", "Profile 3"}
    assert is_my_profile("Default", mine) and is_my_profile("Profile3", mine)
    assert not is_my_profile("Profile17", mine) and not is_my_profile(None, mine) and not is_my_profile("", mine)
    edge = ScreenWindow(5, "msedge.exe", "Chrome_WidgetWin_1", "Bing - Edge", (0, 0, 10, 10), True)
    assert why_covered(edge, lambda handle: "www.bing.com", lambda handle: None) is None  # no profile rule for Edge


def test_the_eyes_cover_someone_elses_profile_and_its_menus(monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-03: covered before its site is even read; its pop-up too."""
    monkeypatch.setattr("agent.screen_rules.MY_CHROME_PROFILES", frozenset({"Profile 3"}))
    menu = ScreenWindow(7, "chrome.exe", "Chrome_WidgetWin_2", "", (1700, 50, 1800, 150), False, owner=3)
    asked: list[int] = []

    def address(handle: int) -> str:
        asked.append(handle)
        return "mail.google.com"

    covered = covered_windows([menu, CHROME, FRIENDS_CHROME], address, {1: "Profile3", 3: "Profile17"}.get)
    assert covered == {3: OTHERS_PROFILE, 7: PART_OF_HIDDEN}
    assert asked == [1]  # the friend's window was never asked for its site


# ---------- Clicking (HD-04 to HD-19) ----------


def test_click_a_mark(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-04: the browser comes to the front, then one left click in the middle of the mark."""
    look(monkeypatch)
    result = hands_logic.click_on_screen(mark=1)
    assert desk.raised == [1] and desk.clicks == [(200, 120, "left", False)] and desk.countdowns == []
    assert result["clicked"] == {"kind": "link", "name": "Kesariya", "app": "Google Chrome", "site": "www.youtube.com"}


def test_click_a_spot_in_a_shrunk_picture(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-05: the picture was sent at half size, so [250, 150] in it is (500, 300) on the screen."""
    look(monkeypatch, scale=0.5)
    result = hands_logic.click_on_screen(at=[250, 150], button="right", double=True)
    assert desk.clicks == [(500, 300, "right", True)] and result["clicked"]["kind"] == "spot"
    with pytest.raises(HandsError, match="no picture 2"):
        hands_logic.click_on_screen(at=[1, 1], picture=2)
    with pytest.raises(HandsError, match="outside picture 1"):
        hands_logic.click_on_screen(at=[1500, 10])
    with pytest.raises(HandsError, match=r"either mark .* or at"):
        hands_logic.click_on_screen()


def test_no_look_or_a_look_from_before_a_stop(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-06: a look from before Stop never leads to a click, even after Resume."""
    with pytest.raises(HandsError, match="look_at_screen"):
        hands_logic.click_on_screen(mark=1)
    look(monkeypatch)
    killswitch.stop("hotkey")
    killswitch.resume("panel")
    with pytest.raises(HandsError, match="from before a Stop"):
        hands_logic.click_on_screen(mark=1)
    assert desk.clicks == []


def test_an_unknown_mark(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-07."""
    look(monkeypatch)
    with pytest.raises(HandsError, match="no mark 99 .*marks 1 to 1"):
        hands_logic.click_on_screen(mark=99)


def test_the_screen_changed_since_the_look(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-08: the mark's spot now holds another button: look again, nothing clicked."""
    look(monkeypatch)
    desk.things[1] = [Element("button", "Delete all", LINK.box)]
    with pytest.raises(HandsError, match='mark 1 is now button "Delete all"'):
        hands_logic.click_on_screen(mark=1)
    assert desk.clicks == []


def test_never_outside_a_browser(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-09 and HD-12: Notepad, the taskbar and Kairo's own panel are not browsers (D-46 holds)."""
    taskbar = ScreenWindow(9, "explorer.exe", "Shell_TrayWnd", "", (0, 560, 1000, 600), False)
    panel = ScreenWindow(8, "pythonw.exe", "TkTopLevel", "Kairo", (800, 0, 1000, 300), True, app="Kairo")
    desk.windows[:0] = [taskbar, panel]
    look(monkeypatch, {1: (2, Element("button", "Save", (1100, 100, 1200, 140))),
                       2: (9, Element("button", "Start", (10, 570, 50, 590))),
                       3: (8, Element("button", "Approve", (850, 100, 950, 140)))})
    for mark in (1, 2, 3):
        with pytest.raises(HandsError, match="only in browser windows"):
            hands_logic.click_on_screen(mark=mark)
    assert desk.clicks == [] and desk.raised == []


def test_never_someone_elses_profile(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-10."""
    look(monkeypatch, {1: (3, Element("link", "Inbox", (1700, 100, 1800, 140)))})
    with pytest.raises(HandsError, match="someone else's Chrome profile"):
        hands_logic.click_on_screen(mark=1)
    assert desk.clicks == []


@pytest.mark.parametrize(("address", "why"), [("www.hdfcbank.com", PRIVATE_SITE), (None, UNREADABLE_SITE)])
def test_never_a_bank_or_an_unreadable_site(desk: Desk, monkeypatch: pytest.MonkeyPatch, address: str | None,
                                            why: str) -> None:
    """HD-11."""
    desk.addresses[1] = address
    look(monkeypatch)
    with pytest.raises(HandsError, match=why.split(",")[0]):
        hands_logic.click_on_screen(mark=1)
    assert desk.clicks == []


def test_send_waits_the_countdown(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-13."""
    look(monkeypatch, {1: (1, SEND)})
    hands_logic.click_on_screen(mark=1)
    assert desk.countdowns == ['Click "Send" in Google Chrome'] and desk.clicks == [(150, 220, "left", False)]


def test_my_no_means_no_click(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-14."""
    desk.say_no = True
    look(monkeypatch, {1: (1, SEND)})
    result = hands_logic.click_on_screen(mark=1)
    assert result["cancelled"] is True and result["clicked"] is None and desk.clicks == []


@pytest.mark.parametrize(("name", "error"), [("Buy now", "never buys"), ("Delete", "never delete"),
                                             ("Remove from cart", "never delete")])
def test_never_buy_and_never_delete_by_hand(desk: Desk, monkeypatch: pytest.MonkeyPatch, name: str,
                                            error: str) -> None:
    """HD-15."""
    button = Element("button", name, (100, 300, 200, 340))
    desk.things[1].append(button)
    look(monkeypatch, {1: (1, button)})
    with pytest.raises(HandsError, match=error):
        hands_logic.click_on_screen(mark=1)
    assert desk.clicks == [] and desk.countdowns == []


def test_a_menu_of_my_browser(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-16: Chrome's own menu (a pop-up) is checked through its window; it is not raised (that would close it)."""
    menu = ScreenWindow(4, "chrome.exe", "Chrome_WidgetWin_2", "", (500, 50, 700, 300), False, owner=1)
    desk.windows.insert(0, menu)
    desk.things[4] = [Element("menu item", "New tab", (500, 50, 700, 80))]
    desk.front = 1
    look(monkeypatch, {1: (4, desk.things[4][0])})
    result = hands_logic.click_on_screen(mark=1)
    assert desk.raised == [] and desk.clicks == [(600, 65, "left", False)] and result["clicked"]["app"] == "Google Chrome"
    desk.profiles[1] = "Profile17"
    with pytest.raises(HandsError, match="someone else's"):
        hands_logic.click_on_screen(mark=1)


def test_a_window_that_moves_over_the_spot(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-17: after Chrome comes to the front, another window covers the spot: nothing is clicked."""
    desk.cover_after_raise = ScreenWindow(6, "notepad.exe", "Notepad", "pop.txt - Notepad", (0, 0, 1000, 600), True)
    look(monkeypatch)
    with pytest.raises(HandsError, match="Something else is on top"):
        hands_logic.click_on_screen(at=[500, 300])
    assert desk.clicks == []


def test_stop_during_the_countdown(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-18."""
    desk.stop_during_countdown = True
    look(monkeypatch, {1: (1, SEND)})
    with pytest.raises(HandsError, match="Kairo is stopped"):
        hands_logic.click_on_screen(mark=1)
    assert desk.clicks == []


def test_a_dry_run_clicks_nothing(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-19: no window raised, no click, and it says a countdown would come."""
    look(monkeypatch, {1: (1, SEND)})
    result = hands_logic.click_on_screen(mark=1, dry_run=True)
    assert result == {"dry_run": True, "countdown_seconds": 3, "would_click": {
        "kind": "button", "name": "Send", "app": "Google Chrome", "site": "www.youtube.com"}}
    assert desk.raised == [] and desk.clicks == [] and desk.countdowns == []


# ---------- Keys (HD-20 to HD-25) ----------


@pytest.mark.parametrize(("keys", "times", "pressed"), [
    ("ctrl+t", 1, (["ctrl"], "t", 1)), ("F11", 1, ([], "f11", 1)), ("alt+left", 1, (["alt"], "left", 1)),
    ("pagedown", 3, ([], "pagedown", 3)), ("ctrl+tab", 1, (["ctrl"], "tab", 1)),
])
def test_press_keys_in_my_browser(desk: Desk, keys: str, times: int, pressed: tuple[Any, ...]) -> None:
    """HD-20."""
    desk.front = 1
    result = hands_logic.press_keys(keys, times=times)
    assert desk.presses == [pressed] and result["in"] == "Google Chrome" and desk.countdowns == []


@pytest.mark.parametrize(("keys", "parsed"), [
    ("ctrl+shift+T", (("ctrl", "shift"), "t")), ("Esc", ((), "esc")), ("shift+ctrl+t", (("ctrl", "shift"), "t")),
    ("Control+Return", (("ctrl",), "enter")),
])
def test_keys_are_read_kindly(keys: str, parsed: tuple[Any, ...]) -> None:
    """HD-21."""
    assert hands_logic.parse_keys(keys) == parsed


@pytest.mark.parametrize("keys", ["ctrl+", "hyper+x", "ctrl+t+w", "ctrl+ctrl+t", "", "win+r"])
def test_unknown_keys_get_a_clear_error(keys: str) -> None:
    """HD-21."""
    with pytest.raises(HandsError):
        hands_logic.parse_keys(keys)


@pytest.mark.parametrize("times", [0, 21])
def test_times_has_limits(desk: Desk, times: int) -> None:
    """HD-21."""
    desk.front = 1
    with pytest.raises(HandsError, match="1 to 20"):
        hands_logic.press_keys("down", times=times)


@pytest.mark.parametrize(("keys", "error"), [
    ("a", "type_text"), ("shift+3", "type_text"), ("f12", "developer tools"), ("ctrl+shift+i", "developer tools"),
    ("ctrl+shift+j", "developer tools"), ("ctrl+shift+c", "developer tools"),
])
def test_keys_that_type_or_open_devtools_are_refused(desk: Desk, keys: str, error: str) -> None:
    """HD-22."""
    desk.front = 1
    with pytest.raises(HandsError, match=error):
        hands_logic.press_keys(keys)
    assert desk.presses == []


@pytest.mark.parametrize(("spot", "countdowns"), [
    (ADDRESS_BAR, 0), (keyboard.Spot(EDIT, "", "Search", False), 0),
    (keyboard.Spot(EDIT, "", "Type a message", False), 1), (keyboard.Spot(BUTTON, "", "Send", False), 1),
    (keyboard.Spot(BUTTON, "", "Next video", False), 0),
])
def test_enter_waits_the_countdown_unless_it_searches(desk: Desk, spot: keyboard.Spot, countdowns: int) -> None:
    """HD-23."""
    desk.front, desk.spot = 1, spot
    hands_logic.press_keys("enter")
    assert len(desk.countdowns) == countdowns and desk.presses == [([], "enter", 1)]


def test_enter_on_a_delete_button_is_refused(desk: Desk) -> None:
    """HD-23."""
    desk.front, desk.spot = 1, keyboard.Spot(BUTTON, "", "Delete conversation", False)
    with pytest.raises(HandsError, match="never delete"):
        hands_logic.press_keys("enter")
    assert desk.presses == []


def test_delete_only_in_a_text_box(desk: Desk) -> None:
    """HD-24."""
    desk.front, desk.spot = 1, keyboard.Spot(EDIT, "", "Type a message", False)
    hands_logic.press_keys("backspace", times=3)
    desk.spot = keyboard.Spot(50007, "", "Email from Mom", False)
    with pytest.raises(HandsError, match="outside a text box"):
        hands_logic.press_keys("delete")
    assert desk.presses == [([], "backspace", 3)]


@pytest.mark.parametrize(("front", "error"), [(2, "only in browser windows"), (3, "someone else's"),
                                              (VS_CODE, "No window")])
def test_keys_never_go_outside_my_browser(desk: Desk, front: int, error: str) -> None:
    """HD-25."""
    desk.front = front
    with pytest.raises(HandsError, match=error):
        hands_logic.press_keys("ctrl+t")
    assert desk.presses == []


def test_keys_never_on_a_bank(desk: Desk) -> None:
    """HD-25."""
    desk.front, desk.addresses[1] = 1, "netbanking.hdfcbank.com"
    with pytest.raises(HandsError, match="bank"):
        hands_logic.press_keys("f11")


def test_keys_dry_run_and_my_no(desk: Desk) -> None:
    """HD-19 and HD-14 for keys."""
    desk.front, desk.spot = 1, keyboard.Spot(EDIT, "", "Type a message", False)
    assert hands_logic.press_keys("enter", dry_run=True)["countdown_seconds"] == 3
    desk.say_no = True
    assert hands_logic.press_keys("enter")["cancelled"] is True
    assert desk.presses == []


# ---------- The wheel (HD-26) ----------


def test_scroll_the_browser_in_front_or_under_a_mark(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-26."""
    desk.front = 1
    hands_logic.scroll_screen("down")
    hands_logic.scroll_screen("up", times=2)
    look(monkeypatch)
    hands_logic.scroll_screen("down", mark=1)
    assert desk.wheels == [(500, 300, -5), (500, 300, 10), (200, 120, -5)]
    with pytest.raises(HandsError, match='"down" or "up"'):
        hands_logic.scroll_screen("sideways")
    desk.front = 2
    with pytest.raises(HandsError, match="only in browser windows"):
        hands_logic.scroll_screen("down")
