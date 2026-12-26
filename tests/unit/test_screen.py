"""Unit tests for Kairo's eyes (D-65): what is blacked out, the look, the marks and watching.

The screen is a FAKE (no test looks at my real screen, tests/conftest.py): a painted picture of the whole
desktop, made-up windows, buttons and addresses, and a fake clock for watching.
Tests: EY-01 to EY-24 in TEST_CASES.md.
"""

import io
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import pytest
from PIL import Image, ImageDraw

from agent import killswitch
from agent.screen_rules import (
    KAIROS_OWN,
    OTHERS_PROFILE,
    PART_OF_HIDDEN,
    PASSWORD_APP,
    PRIVATE_SITE,
    UNREADABLE_SITE,
    ScreenWindow,
    areas_to_black_out,
    covered_windows,
    subtract,
    why_covered,
)
from servers import image_logic, keyboard, screen, screen_logic
from servers.image_logic import Word
from servers.screen import Element, Monitor
from servers.screen_logic import ScreenError
from servers.secret_text import HIDDEN

API_KEY = "sk-ant-api03-AbCdEf1234567890XyZ"
WHITE, RED, BLACK = (255, 255, 255), (220, 30, 30), (0, 0, 0)


def window(handle: int, program: str = "notepad.exe", box: tuple[int, int, int, int] = (0, 0, 800, 600),
           main: bool = True, owner: int = 0, kind: str = "Notepad", title: str = "notes.txt",
           solid: bool = True) -> ScreenWindow:
    return ScreenWindow(handle=handle, program=program, kind=kind, title=title if main else "", box=box,
                        main=main, owner=owner, app=program.removesuffix(".exe").title() if main else "",
                        solid=solid)


def no_words(_picture: Image.Image) -> list[list[Word]]:
    return []


@dataclass
class FakeScreen:
    """Two 1000x600 monitors side by side, a white desktop, and whatever a test puts on it."""

    monitors: list[Monitor] = field(default_factory=lambda: [Monitor(1, 0, 0, 1000, 600, True),
                                                             Monitor(2, 1000, 0, 1000, 600)])
    windows: list[ScreenWindow] = field(default_factory=list)
    addresses: dict[int, str | None] = field(default_factory=dict)
    profiles: dict[int, str | None] = field(default_factory=dict)  # Chrome profile per window; "Default" if not set
    elements: dict[int, list[Element]] = field(default_factory=dict)
    locked: bool = False
    now: float = 0.0
    paint: Callable[[ImageDraw.ImageDraw, float], None] = lambda draw, now: None
    grabs: list[tuple[int, int, int, int]] = field(default_factory=list)
    slow: set[int] = field(default_factory=set)

    def desktop(self) -> Image.Image:
        picture = Image.new("RGB", (2000, 600), WHITE)
        self.paint(ImageDraw.Draw(picture), self.now)
        return picture

    def grab(self, box: tuple[int, int, int, int]) -> Image.Image:
        self.grabs.append(box)
        return self.desktop().crop(box)

    def window_at(self, x: int, y: int) -> int:
        """The front window at that point, like Windows' WindowFromPoint."""
        for one in self.windows:
            if one.box[0] <= x < one.box[2] and one.box[1] <= y < one.box[3]:
                return one.handle
        return 0

    def read_elements(self, handle: int) -> list[Element]:
        if handle in self.slow:
            time.sleep(0.5)
        return self.elements.get(handle, [])

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def clock(self) -> float:
        return self.now


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeScreen:
    screen_now = FakeScreen()
    monkeypatch.setattr(screen, "monitors", lambda: screen_now.monitors)
    monkeypatch.setattr(screen, "grab", screen_now.grab)
    monkeypatch.setattr(screen, "windows_on_screen", lambda: screen_now.windows)
    monkeypatch.setattr(screen, "window_at", screen_now.window_at)
    monkeypatch.setattr(screen, "elements", screen_now.read_elements)
    monkeypatch.setattr(screen, "screen_locked", lambda: screen_now.locked)
    monkeypatch.setattr(keyboard, "browser_address", lambda handle: screen_now.addresses.get(handle, ""))
    monkeypatch.setattr(screen, "chrome_profile", lambda handle: screen_now.profiles.get(handle, "Default"))
    return screen_now


def pixel(jpeg: bytes, x: int, y: int) -> tuple[int, int, int]:
    with Image.open(io.BytesIO(jpeg)) as picture:
        return picture.convert("RGB").getpixel((x, y))  # type: ignore[return-value]


def near(color: tuple[int, int, int], wanted: tuple[int, int, int], slack: int = 40) -> bool:
    return all(abs(a - b) <= slack for a, b in zip(color, wanted, strict=True))


# ---------- What is blacked out (agent/screen_rules.py) ----------


def test_kairos_own_window_is_covered() -> None:
    """EY-01."""
    panel = window(1, "pythonw.exe", kind="TkTopLevel", title="Kairo")
    assert why_covered(panel, lambda handle: "") == KAIROS_OWN
    assert why_covered(window(2, "pythonw.exe", kind="TkTopLevel", title="Some other app"), lambda handle: "") is None


@pytest.mark.parametrize("program", ["bitwarden.exe", "keepassxc.exe", "1password.exe", "credentialuibroker.exe"])
def test_password_apps_are_covered(program: str) -> None:
    """EY-02: also their pop-ups (main=False)."""
    assert why_covered(window(1, program), lambda handle: "") == PASSWORD_APP
    assert why_covered(window(2, program, main=False), lambda handle: "") == PASSWORD_APP


@pytest.mark.parametrize(("host", "why"), [
    ("onlinesbi.sbi", PRIVATE_SITE), ("www.hdfcbank.com", PRIVATE_SITE), ("password-manager", PRIVATE_SITE),
    ("wallet", PRIVATE_SITE), ("www.youtube.com", None), ("", None),
])
def test_bank_and_password_sites_are_covered(host: str, why: str | None) -> None:
    """EY-03: a bank and the browser's password pages are covered; YouTube and a new tab are not."""
    assert why_covered(window(1, "chrome.exe"), lambda handle: host) == why


def test_a_browser_whose_site_cannot_be_read_is_covered() -> None:
    """EY-04: Kairo cannot check, so it covers (fails closed). A browser pop-up is not asked."""
    assert why_covered(window(1, "msedge.exe"), lambda handle: None) == UNREADABLE_SITE
    assert why_covered(window(2, "chrome.exe", main=False), lambda handle: None) is None


def test_menus_of_a_covered_window_are_covered() -> None:
    """EY-05: a menu of the bank's page, and a menu of that menu."""
    windows = [window(3, "chrome.exe", main=False, owner=2), window(2, "chrome.exe", main=False, owner=1),
               window(1, "chrome.exe"), window(4)]
    assert covered_windows(windows, lambda handle: "hdfcbank.com") == {
        1: PRIVATE_SITE, 2: PART_OF_HIDDEN, 3: PART_OF_HIDDEN}


def test_a_covered_window_is_black_only_where_it_shows() -> None:
    """EY-06: the bank window's left half is behind a solid VS Code."""
    windows = [window(1, "code.exe", box=(0, 0, 500, 600)), window(2, "chrome.exe", box=(0, 0, 1000, 600))]
    assert areas_to_black_out(windows, {2: PRIVATE_SITE}) == [(500, 0, 1000, 600)]


def test_see_through_windows_and_pop_ups_hide_nothing() -> None:
    """EY-07: a see-through overlay or a small pop-up in front: the whole bank window stays black."""
    windows = [window(1, "overlay.exe", box=(0, 0, 2000, 600), solid=False),
               window(3, "code.exe", box=(0, 0, 500, 600), main=False),
               window(2, "chrome.exe", box=(0, 0, 1000, 600))]
    assert areas_to_black_out(windows, {2: PRIVATE_SITE}) == [(0, 0, 1000, 600)]


def test_subtract() -> None:
    """EY-08."""
    box = (0, 0, 100, 100)
    assert subtract(box, (200, 200, 300, 300)) == [box]
    assert subtract(box, (-5, -5, 105, 105)) == []
    pieces = subtract(box, (25, 25, 75, 75))
    assert len(pieces) == 4
    assert sum((right - left) * (bottom - top) for left, top, right, bottom in pieces) == 100 * 100 - 50 * 50
    assert all(0 <= left < right <= 100 and 0 <= top < bottom <= 100 for left, top, right, bottom in pieces)


# ---------- One look ----------


def test_a_look_at_every_monitor(fake: FakeScreen) -> None:
    """EY-09: a picture per monitor, the words, and the numbered marks."""
    fake.windows = [window(1, box=(100, 100, 700, 500))]
    fake.elements = {1: [Element("button", "Save", (120, 120, 200, 150)), Element("text box", "", (120, 200, 680, 480))]}
    words = [[Word("Hello", (10, 10, 60, 30))]]
    result = screen_logic.look_at_screen(read_words=lambda picture: words)
    assert [part["part"] for part in result["shown"]] == ["monitor 1", "monitor 2"]
    assert len(result["images"]) == 2
    assert result["shown"][0]["text_on_screen"] == "Hello"
    assert result["shown"][0]["sent_size"] == "1000x600"
    assert result["marks"] == [
        {"mark": 1, "kind": "button", "name": "Save", "app": "Notepad", "at": [160, 135]},
        {"mark": 2, "kind": "text box", "name": "", "app": "Notepad", "at": [400, 340]},
    ]
    corner = [pixel(result["images"][0], x, y) for x in range(118, 135) for y in range(118, 135)]
    assert any(near(color, screen_logic.MARK_COLOR, 60) for color in corner)  # mark 1's tag is drawn
    assert result["covered_windows"] == []


def test_a_private_window_is_black_before_its_words_are_read(fake: FakeScreen) -> None:
    """EY-10: the bank page's red text is painted black, and OCR only ever sees the black."""
    fake.windows = [window(1, "chrome.exe", box=(0, 0, 500, 600))]
    fake.addresses = {1: "netbanking.hdfcbank.com"}
    fake.paint = lambda draw, now: draw.rectangle((50, 50, 400, 100), fill=RED)
    read: list[Image.Image] = []

    def ocr(picture: Image.Image) -> list[list[Word]]:
        read.append(picture)
        return []

    result = screen_logic.look_at_screen(monitor=1, read_words=ocr)
    assert read[0].getpixel((60, 60)) == BLACK
    assert near(pixel(result["images"][0], 60, 60), BLACK)
    assert near(pixel(result["images"][0], 700, 300), WHITE)
    assert result["covered_windows"] == [{"app": "Chrome", "why": PRIVATE_SITE}]
    assert result["marks"] == []


def test_someone_elses_chrome_profile_is_black(fake: FakeScreen, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-03 through a real look: a friend's Chrome window is painted black and gets no marks."""
    monkeypatch.setattr("agent.screen_rules.MY_CHROME_PROFILES", frozenset({"Profile 3"}))
    fake.windows = [window(1, "chrome.exe", box=(0, 0, 500, 600))]
    fake.profiles = {1: "Profile17"}
    fake.elements = {1: [Element("link", "Inbox", (50, 50, 150, 80))]}
    fake.paint = lambda draw, now: draw.rectangle((50, 50, 400, 100), fill=RED)
    result = screen_logic.look_at_screen(monitor=1, read_words=no_words)
    assert near(pixel(result["images"][0], 60, 60), BLACK)
    assert result["covered_windows"] == [{"app": "Chrome", "why": OTHERS_PROFILE}] and result["marks"] == []


def test_secret_words_are_covered(fake: FakeScreen) -> None:
    """EY-11."""
    fake.paint = lambda draw, now: draw.rectangle((100, 100, 300, 120), fill=RED)
    words = [[Word("password:", (20, 100, 90, 120)), Word("hunter2", (100, 100, 300, 120))]]
    result = screen_logic.look_at_screen(monitor=1, read_words=lambda picture: words)
    assert result["shown"][0]["secrets_covered"] == 1
    assert "hunter2" not in result["shown"][0]["text_on_screen"]
    assert HIDDEN in result["shown"][0]["text_on_screen"]
    assert near(pixel(result["images"][0], 200, 110), BLACK)


def test_no_ocr_no_picture(fake: FakeScreen, monkeypatch: pytest.MonkeyPatch) -> None:
    """EY-12: Kairo cannot check for secrets, so nothing is sent."""
    monkeypatch.setattr(image_logic, "HAVE_WINDOWS_OCR", False)
    with pytest.raises(image_logic.ImageToolError, match="cannot check"):
        screen_logic.look_at_screen()


def test_a_locked_screen_is_not_looked_at(fake: FakeScreen) -> None:
    """EY-13."""
    fake.locked = True
    with pytest.raises(ScreenError, match="locked"):
        screen_logic.look_at_screen(read_words=no_words)
    assert fake.grabs == []


def test_no_window_list_no_picture(fake: FakeScreen, monkeypatch: pytest.MonkeyPatch) -> None:
    """EY-14: Kairo cannot check the windows, so it sends nothing."""
    def broken() -> list[ScreenWindow]:
        raise OSError("access denied")

    monkeypatch.setattr(screen, "windows_on_screen", broken)
    with pytest.raises(ScreenError, match="could not check"):
        screen_logic.look_at_screen(read_words=no_words)
    assert fake.grabs == []


def test_marks_only_for_what_can_be_seen(fake: FakeScreen) -> None:
    """EY-15: a button behind another window, one in a black area, one off the chosen monitor: none marked."""
    fake.windows = [window(1, "code.exe", box=(0, 0, 300, 600)),
                    window(2, "chrome.exe", box=(300, 0, 600, 600)),
                    window(3, box=(0, 0, 2000, 600))]
    fake.addresses = {2: "paypal.com"}
    fake.elements = {1: [Element("button", "Run", (10, 10, 50, 30))],
                     3: [Element("button", "Behind VS Code", (100, 100, 150, 120)),
                         Element("button", "Behind the bank", (400, 100, 450, 120)),
                         Element("button", "On monitor 2", (1500, 100, 1550, 120)),
                         Element("button", "Seen", (700, 100, 750, 120))]}
    result = screen_logic.look_at_screen(monitor=1, read_words=no_words)
    assert [(mark["name"], mark["app"]) for mark in result["marks"]] == [("Run", "Code"), ("Seen", "Notepad")]


def test_a_secret_in_a_buttons_name_is_hidden(fake: FakeScreen) -> None:
    """EY-16."""
    fake.windows = [window(1)]
    fake.elements = {1: [Element("link", f"key {API_KEY}", (10, 10, 300, 30))]}
    result = screen_logic.look_at_screen(monitor=1, read_words=no_words)
    assert API_KEY not in str(result["marks"]) and HIDDEN in result["marks"][0]["name"]


def test_a_slow_window_gets_no_marks_but_the_look_answers(fake: FakeScreen, monkeypatch: pytest.MonkeyPatch) -> None:
    """EY-17."""
    monkeypatch.setattr(screen_logic, "MARKS_SECONDS", 0.1)
    fake.windows = [window(1, box=(0, 0, 400, 600)), window(2, "slow.exe", box=(400, 0, 1000, 600))]
    fake.elements = {1: [Element("button", "Fast", (10, 10, 50, 30))], 2: [Element("button", "Slow", (500, 10, 550, 30))]}
    fake.slow = {2}
    started = time.monotonic()
    result = screen_logic.look_at_screen(monitor=1, read_words=no_words)
    assert time.monotonic() - started < 0.45
    assert [mark["name"] for mark in result["marks"]] == ["Fast"]


def test_one_monitor_or_one_area(fake: FakeScreen) -> None:
    """EY-18: monitor=2 and an area; wrong ones are refused clearly."""
    assert [part["part"] for part in screen_logic.look_at_screen(monitor=2, read_words=no_words)["shown"]] == ["monitor 2"]
    zoomed = screen_logic.look_at_screen(area=[990, 10, 100, 50], read_words=no_words)
    assert zoomed["shown"][0] == {"part": "area", "size": "100x50", "sent_size": "100x50", "secrets_covered": 0,
                                  "text_on_screen": ""}
    assert fake.grabs[-1] == (990, 10, 1090, 60)
    with pytest.raises(ScreenError, match="no monitor 5"):
        screen_logic.look_at_screen(monitor=5, read_words=no_words)
    with pytest.raises(ScreenError, match="outside the screen"):
        screen_logic.look_at_screen(area=[5000, 0, 10, 10], read_words=no_words)
    with pytest.raises(ScreenError, match="left, top, width, height"):
        screen_logic.look_at_screen(area=[1, 2], read_words=no_words)


# ---------- Watching ----------


def watch(fake: FakeScreen, **options: object) -> dict:
    return screen_logic.watch_screen(read_words=no_words, sleep=fake.sleep, clock=fake.clock, **options)  # type: ignore[arg-type]


def test_watch_until_it_changes(fake: FakeScreen) -> None:
    """EY-19: a window appears on monitor 2 at 0.3 s; the answer comes once it stood still, with monitor 2 only."""
    fake.paint = lambda draw, now: draw.rectangle((1100, 100, 1600, 500), fill=RED) if now >= 0.3 else None
    result = watch(fake, until="change", seconds=10)
    assert result["outcome"] == "It changed, then stood still for a second."
    assert 1.2 <= result["waited_seconds"] <= 1.6
    assert [part["part"] for part in result["shown"]] == ["monitor 2"]


def test_watch_until_it_settles(fake: FakeScreen) -> None:
    """EY-20: nothing moves: done after a second, every monitor shown."""
    result = watch(fake, until="settle", seconds=10)
    assert result["outcome"] == "It stood still for a second."
    assert result["waited_seconds"] == pytest.approx(1.0, abs=0.15)
    assert len(result["shown"]) == 2


def test_watch_time_runs_out(fake: FakeScreen) -> None:
    """EY-21: nothing changes; or it never stops changing. A picture comes anyway."""
    still = watch(fake, until="change", seconds=2)
    assert still["outcome"] == "Nothing changed in 2 seconds."
    assert len(still["images"]) == 2
    fake.paint = lambda draw, now: draw.rectangle((0, 0, 999, 599), fill=(int(now * 10) % 2 * 200, 0, 0))
    busy = watch(fake, until="settle", seconds=2)
    assert busy["outcome"] == "It was still changing after 2 seconds."


def test_the_kill_switch_ends_a_watch(fake: FakeScreen) -> None:
    """EY-22: nothing is looked at or sent after the stop."""
    def stop_soon(seconds: float) -> None:
        fake.sleep(seconds)
        if fake.now > 0.5:
            killswitch.stop("hotkey")

    def never(_picture: Image.Image) -> list[list[Word]]:
        raise AssertionError("Kairo looked after the stop")

    with pytest.raises(ScreenError, match="Resume"):
        screen_logic.watch_screen(until="change", seconds=10, read_words=never, sleep=stop_soon, clock=fake.clock)


@pytest.mark.parametrize(("options", "words"), [({"until": "later"}, "until"), ({"seconds": 0}, "seconds"),
                                                ({"seconds": 61}, "seconds")])
def test_watch_refuses_wrong_input(fake: FakeScreen, options: dict, words: str) -> None:
    """EY-23."""
    with pytest.raises(ScreenError, match=words):
        watch(fake, **options)


def test_differs() -> None:
    """EY-24: the same picture, a 1-pixel blink (a text cursor), a new window."""
    blank = Image.new("L", screen_logic.THUMB_SIZE, 255)
    blink = blank.copy()
    blink.putpixel((10, 10), 0)
    opened = blank.copy()
    ImageDraw.Draw(opened).rectangle((20, 20, 60, 50), fill=40)
    assert not screen_logic.differs(blank, blank.copy())
    assert not screen_logic.differs(blank, blink)
    assert screen_logic.differs(blank, opened)
