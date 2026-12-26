"""What Kairo's eyes must never send: the windows blacked out before a screen picture leaves the laptop (D-65).

Layer 3 (safety). servers/screen_logic.py takes the picture; this file decides, window by window, what is
covered with a solid black box BEFORE the words are read and before anything is sent:
- Kairo's own panel (its chat, its approval cards): the AI never reads Kairo's own window;
- password managers and Windows' own password and PIN prompts;
- a browser window that shows a bank, payment, trading or password site (web_rules.py), or the browser's own
  password, payment and settings pages;
- a browser window whose site Kairo cannot read: if it cannot check, it covers (it fails closed, like D-29);
- a Chrome window of someone else's profile on this laptop (not in MY_CHROME_PROFILES, D-67), or one whose
  profile cannot be read;
- every small window that belongs to a covered window (its menus and pop-ups).
On top of this, every word that looks like a secret is covered on the whole screen (image_logic, D-29).
Tests: EY-01 to EY-08 and HD-01 to HD-03 in TEST_CASES.md.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from agent import web_rules
from agent.typing_actions import BROWSERS
from config import MY_CHROME_PROFILES

# Password managers and authenticator apps (their program file names, in small letters), and Windows' own
# prompts for a password, a PIN or Windows Hello.
PRIVATE_APPS = frozenset({
    "1password.exe", "bitwarden.exe", "keepass.exe", "keepassxc.exe", "dashlane.exe", "lastpass.exe",
    "nordpass.exe", "enpass.exe", "roboform.exe", "proton pass.exe", "keeperpasswordmanager.exe",
    "authy desktop.exe", "winauth.exe", "credentialuibroker.exe", "consent.exe", "lockapp.exe",
})

# The browser's own pages with saved passwords, cards and addresses: chrome://password-manager,
# chrome://settings (autofill), edge://wallet, Firefox's about:logins. Only the "host" of the address is read.
BROWSER_PRIVATE_PAGES = frozenset({"password-manager", "settings", "wallet", "about"})

KAIRO_WINDOW_CLASS, KAIRO_TITLE = "TkTopLevel", "Kairo"  # Kairo's panel (app_windows.KAIRO_PANEL)

KAIROS_OWN = "Kairo's own window"
PASSWORD_APP = "a password app or a Windows password prompt"
PRIVATE_SITE = "a bank, payment, trading or password site, or the browser's password pages"
UNREADABLE_SITE = "a browser window whose site Kairo could not read"
PART_OF_HIDDEN = "a menu or pop-up of a covered window"
OTHERS_PROFILE = "someone else's Chrome profile"

CHROME = "chrome.exe"


@dataclass(frozen=True)
class ScreenWindow:
    """One window on the screen, front to back. `box` is (left, top, right, bottom) in screen pixels.
    `main`: a real app window (it has a title and no owner), not a menu or pop-up. `owner`: 0 if none."""

    handle: int
    program: str
    kind: str
    title: str
    box: tuple[int, int, int, int]
    main: bool
    owner: int = 0
    app: str = ""
    solid: bool = True  # False: see-through (Windows' "layered" or "transparent" styles), so it hides nothing


# Reads the site a browser window shows: its host, "" for a new tab, None when it cannot be read.
ReadAddress = Callable[[int], str | None]
# Reads which Chrome profile a window belongs to ("Default", "Profile13"), None when it cannot be read.
ReadProfile = Callable[[int], str | None]


def why_covered(window: ScreenWindow, read_address: ReadAddress, read_profile: ReadProfile | None = None) -> str | None:
    """Why this window is blacked out, or None if it may be seen. read_profile: Kairo's eyes and hands always
    give it, so a Chrome window of someone else's profile is covered before its site is even read (D-67)."""
    if window.kind == KAIRO_WINDOW_CLASS and window.title.startswith(KAIRO_TITLE):
        return KAIROS_OWN
    if window.program in PRIVATE_APPS:
        return PASSWORD_APP
    if read_profile is not None and window.program == CHROME and window.main \
            and not is_my_profile(read_profile(window.handle)):
        return OTHERS_PROFILE
    if window.program in BROWSERS and window.main:
        host = read_address(window.handle)
        if host is None:
            return UNREADABLE_SITE
        if host in BROWSER_PRIVATE_PAGES or (host and web_rules.is_blocked(host)):
            return PRIVATE_SITE
    return None


def covered_windows(windows: list[ScreenWindow], read_address: ReadAddress,
                    read_profile: ReadProfile | None = None) -> dict[int, str]:
    """Every window to black out, by handle, with why. A window owned by a covered one is covered too
    (a menu of a bank's page), however many owners up."""
    covered = {window.handle: why for window in windows if (why := why_covered(window, read_address, read_profile))}
    owners = {window.handle: window.owner for window in windows}
    for window in windows:
        owner, seen = window.owner, set()
        while owner and owner not in seen and window.handle not in covered:
            if owner in covered:
                covered[window.handle] = PART_OF_HIDDEN
            seen.add(owner)
            owner = owners.get(owner, 0)
    return covered


def is_my_profile(profile: str | None, mine: Iterable[str] | None = None) -> bool:
    """True if Chrome's profile ID ("Default", "Profile13") is one of my profiles (MY_CHROME_PROFILES, folder names
    like "Profile 13"). None (Kairo could not read it) is never mine: it fails closed."""
    if not profile:
        return False
    return profile in {profile_id(folder) for folder in (MY_CHROME_PROFILES if mine is None else mine)}


def profile_id(folder: str) -> str:
    """Chrome's ID for a profile folder: its letters, digits and dots ("Profile 13" -> "Profile13")."""
    return "".join(character for character in folder if character.isascii() and (character.isalnum() or character == "."))


Box = tuple[int, int, int, int]


def areas_to_black_out(windows: list[ScreenWindow], covered: dict[int, str]) -> list[Box]:
    """The parts of the screen to paint black: each covered window, minus what a SOLID app window in front of it
    hides anyway. A bank page behind a full-screen VS Code is then not one big black screen. Only real app
    windows count as in front: a see-through overlay or a small pop-up never "hides" a covered window, so in
    doubt Kairo covers more, never less."""
    areas: list[Box] = []
    for place, window in enumerate(windows):  # front to back
        if window.handle in covered:
            areas += visible_parts(windows, place, covered)
    return areas


def visible_parts(windows: list[ScreenWindow], place: int, covered: dict[int, str] | None = None) -> list[Box]:
    """The parts of windows[place] that no solid app window in front of it hides (covered windows in front
    do not count: they are painted black, and in doubt Kairo covers more)."""
    visible = [windows[place].box]
    for front in windows[:place]:
        if front.main and front.solid and front.handle not in (covered or {}):
            visible = [piece for part in visible for piece in subtract(part, front.box)]
    return visible


def subtract(box: Box, cut: Box) -> list[Box]:
    """What is left of `box` after taking away `cut`: up to 4 boxes (above, below, left, right of it)."""
    left, top, right, bottom = box
    cut_left, cut_top = max(cut[0], left), max(cut[1], top)
    cut_right, cut_bottom = min(cut[2], right), min(cut[3], bottom)
    if cut_left >= cut_right or cut_top >= cut_bottom:
        return [box]  # they do not touch
    pieces = [(left, top, right, cut_top), (left, cut_bottom, right, bottom),
              (left, cut_top, cut_left, cut_bottom), (cut_right, cut_top, right, cut_bottom)]
    return [piece for piece in pieces if piece[2] > piece[0] and piece[3] > piece[1]]
