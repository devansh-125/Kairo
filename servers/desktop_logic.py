"""Desktop tools logic: open an app from a fixed list, the volume, media keys, lock the screen (D-33),
show a folder or open a safe file (D-34), and list my open windows and switch between them (D-46).

Layer 1 (plain functions). No MCP here. Each tool changes something small on my desktop, so each
is WRITE with a dry_run. None of them can run a command: open_app only knows the app names in
config.py's APPS, and turns a name into Windows' own app ID. show_in_explorer and open_file take a
path through the same gate as the READ tools (check_path: allowed roots, blocked areas), and
open_file only opens documents, pictures, music and video (SAFE_TO_OPEN), never a program or script.
The parts that really touch Windows (start_app, write_volume, press_key, lock_workstation,
launch_explorer, start_file) are tiny functions that tests replace (tests/conftest.py), so tests
never open apps or files, change my volume, press keys or lock my laptop.
list_windows is READ; switch_window only brings a window to the front, through app_windows.py, which tests
replace too. type_text (D-47) types where a window's cursor is: text at once; Enter or a line break first waits
COUNTDOWN_SECONDS that I can cancel (D-64, agent/countdown.py); only the cursor in a code editor on Kairo's own
folder makes ONE card instead (agent/typing_actions.py has the checks).
list_installed_apps is READ; uninstall_app (D-55) is DANGEROUS: it only makes a card, and after my OK Windows' own
uninstaller runs (agent/uninstall_actions.py has the checks).
Tests: DK-01 to DK-37 and UN-01 to UN-16 in TEST_CASES.md.
"""

import ctypes
import os
import re
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from agent import (
    approvals,
    countdown,
    killswitch,
    screen_rules,
    taint,
    typing_actions,
    uninstall_actions,
)
from config import ALLOWED_ROOTS, APPROVAL_MINUTES, APPS, COUNTDOWN_SECONDS
from servers import app_windows, chrome_window, screen
from servers.path_safety import check_path

# Windows' virtual key codes for the media keys on a keyboard.
MEDIA_KEYS = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}
MEDIA_WORDS = {"play_pause": "play/pause", "next": "next track", "previous": "previous track", "stop": "stop"}
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x0001, 0x0002
NO_CONSOLE_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# switch_window (D-46): words that mean "the window before", words that never help find a window, and
# short names people say for an app
BACK_WORDS = {"previous", "back", "go back"}
FRONT_WORDS = {"front", "this", "this one", "current", "here"}
# The private-data marks of the window tools: they do not make typing ask (D-47), a file, picture or page does
SAW_TITLES, SAW_A_TITLE = taint.SAW_TITLES, taint.SAW_A_TITLE  # the mark names live in agent/taint.py (D-61)
WINDOW_TITLE_MARKS = (SAW_TITLES, SAW_A_TITLE)
WINDOW_NOISE = {"the", "my", "an", "to", "of", "in", "on", "with", "where", "and", "window", "windows", "app",
                "one", "other", "switch", "go", "open", "show"}
WINDOW_ALIASES = {"vs": "visual studio", "vscode": "visual studio code", "files": "explorer"}

# The only files open_file opens in their usual app (D-34): ones that cannot run code. An allow list,
# so anything new or odd is refused. Never: programs, scripts, installers, shortcuts (.lnk, .url),
# web pages and .svg (they run code in the browser), and Office files that can hold macros
# (.doc, .xls, .ppt, .docm...). show_in_explorer can still show those, and I open them myself.
SAFE_TO_OPEN = {
    "documents": (".pdf", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".txt", ".md", ".csv"),
    "pictures": (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff"),
    "music": (".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".wma"),
    "video": (".mp4", ".mkv", ".mov", ".avi", ".wmv", ".webm"),
}
OPENABLE = frozenset(ending for endings in SAFE_TO_OPEN.values() for ending in endings)

# A PC with no audio device at all: Windows answers "Element not found" (0x80070490), not "no speakers".
# Found by the first GitHub run, whose computer has no sound card (DK-37).
NO_AUDIO_DEVICE = -2147023728
NO_SPEAKERS = "No speakers or headphones were found."


class DesktopToolError(ValueError):
    """An expected problem, like an app that is not on the list. The message is written for the model."""


# ---------- Tools ----------


def open_app(name: str, dry_run: bool = False, apps: dict[str, str] | None = None) -> dict[str, Any]:
    """Open one app from the fixed list in config.py, by its name (any letter case)."""
    app_name, app_id = _find_app(name, APPS if apps is None else apps)
    if dry_run:
        return {"dry_run": True, "would_open": app_name}
    start_app(app_id)
    return {"dry_run": False, "opened": app_name}


def set_volume(level: int, dry_run: bool = False) -> dict[str, Any]:
    """Set the speakers' volume, 0 to 100. The answer says the old level, so it can be set back."""
    if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 100:
        raise DesktopToolError(f"The volume must be a whole number from 0 to 100, got {level!r}.")
    before, muted = read_volume()
    if dry_run:
        return {"dry_run": True, "volume_before": before, "volume_after": level, "muted": muted}
    write_volume(level, unmute=level > 0)  # like Windows' own slider: turning it up unmutes
    after, muted_now = read_volume()
    return {"dry_run": False, "volume_before": before, "volume_after": after, "muted": muted_now}


def media_control(action: str, dry_run: bool = False) -> dict[str, Any]:
    """Press a media key: play_pause, next, previous or stop. It works for whatever app plays sound."""
    if action not in MEDIA_KEYS:
        raise DesktopToolError(f"Unknown media action {action!r}. Use one of: {', '.join(MEDIA_KEYS)}.")
    if dry_run:
        return {"dry_run": True, "would_press": MEDIA_WORDS[action]}
    press_key(MEDIA_KEYS[action])
    return {"dry_run": False, "pressed": MEDIA_WORDS[action]}


def lock_screen(dry_run: bool = False) -> dict[str, Any]:
    """Lock the laptop, like Windows+L. Nothing is closed; my password opens it again."""
    if dry_run:
        return {"dry_run": True, "would_lock": True}
    lock_workstation()
    return {"dry_run": False, "locked": True}


def show_in_explorer(path: str, dry_run: bool = False, allowed_roots: list[Path] | None = None) -> dict[str, Any]:
    """Show a folder in File Explorer, or a file's folder with the file selected. Never opens the file."""
    full_path = _existing(path, allowed_roots)
    if full_path.is_dir():
        arguments, shown = f'"{full_path}"', {"folder": str(full_path)}
    else:  # Windows paths can never contain a quote, so the quotes always hold the whole path
        arguments, shown = f'/select,"{full_path}"', {"folder": str(full_path.parent), "selected": full_path.name}
    if dry_run:
        return {"dry_run": True, "would_show": shown}
    launch_explorer(arguments)
    return {"dry_run": False, "shown": shown}


def open_file(path: str, dry_run: bool = False, allowed_roots: list[Path] | None = None) -> dict[str, Any]:
    """Open a document, picture, song or video in its usual app, like double-clicking it (D-34)."""
    full_path = _existing(path, allowed_roots)
    if full_path.is_dir():
        raise DesktopToolError(f"{full_path} is a folder. Use show_in_explorer to show a folder.")
    ending = full_path.suffix.lower()
    if ending not in OPENABLE:
        kind = f"a {ending} file" if ending else "a file without a type"
        raise DesktopToolError(
            f"Refused: {full_path.name} is {kind}. Kairo only opens documents, pictures, music and video "
            f"({', '.join(sorted(OPENABLE))}), never programs, scripts, shortcuts, web pages or files that can "
            "hold macros, because opening those can run code. Use show_in_explorer to show it instead.")
    if dry_run:
        return {"dry_run": True, "would_open": str(full_path)}
    start_file(full_path)
    return {"dry_run": False, "opened": str(full_path)}


def list_windows() -> dict[str, Any]:
    """The windows open on my screen, front to back, like Alt+Tab (D-46). Their titles go to the AI:
    my choice (the server marks the question private, D-37)."""
    windows = my_windows()
    return {"windows": [_window(window) for window in windows], "count": len(windows)}


def switch_window(to: str, dry_run: bool = False) -> dict[str, Any]:
    """Bring one of my windows to the front, like clicking it in Alt+Tab (D-46). It only shows it: clicking and
    keys are the hands' job (hands_logic.py, D-70), typing is type_text's."""
    windows = my_windows()
    window, matched = _find_window(str(to), windows)
    found = {**_window(window), **({"matching_windows": matched} if matched > 1 else {})}
    if dry_run:
        return {"dry_run": True, "would_show": found}
    if chrome_window.raise_window(window.handle):
        return {"dry_run": False, "shown": found}
    return {"dry_run": False, "shown": found, "in_front": False,
            "note": "Windows did not let Kairo bring it to the front; its taskbar button may be flashing."}


def type_text(to: str, text: str, press_enter: bool = False, dry_run: bool = False, request: str = "",
              session: str | None = None) -> dict[str, Any]:
    """Type where a window's cursor is, like on my keyboard (D-47). Plain text: at once. Enter or a line break:
    a countdown first that I can cancel (D-64). The cursor in a code editor on Kairo's own folder: ONE card."""
    text = typing_actions.check_text(text)
    window, matched = _find_window(str(to), my_windows())
    typing_actions.check_window(window)
    sends = press_enter or "\n" in text
    more = {"matching_windows": matched} if matched > 1 else {}
    if dry_run:
        maybe = ({"note": "If the cursor is in a code editor of this window (Kairo's own folder), it needs a card."}
                 if typing_actions.on_kairos_folder(window) else {})
        return {"dry_run": True, "would_type_into": {**_window(window), **more}, "characters": len(text),
                "press_enter": press_enter, "countdown_seconds": COUNTDOWN_SECONDS if sends else 0, **maybe}
    started = datetime.now()
    what = f"Press Enter in {window.app}" if press_enter else f"Type text with line breaks into {window.app}"
    try:
        result = typing_actions.type_into(window, text, press_enter, guard_kairo=True,
                                          keep_going=lambda: not killswitch.stopped_since(started),
                                          before_send=lambda: countdown.wait(what, detail=text))
        return {"dry_run": False, **result, **more}
    except typing_actions.NeedsMyOk as reason:  # the cursor is in Kairo's own code: nothing was typed
        why = str(reason)
    ticket = approvals.create("type_text", {"window": window.handle, "text": text, "enter": press_enter,
                                            "why": why, "request": request}, request=request)
    return {"needs_approval": True, "ticket": ticket.id, "waiting_for": approvals.describe(ticket).title,
            "why": why, "expires_in_minutes": APPROVAL_MINUTES, "note": approvals.CARD_NOTE}


def list_installed_apps(name_contains: str = "") -> dict[str, Any]:
    """READ: the programs in Settings → Apps, each with whether Kairo may uninstall it (and why not)."""
    return uninstall_actions.listing(name_contains)


def uninstall_app(name: str, request: str = "") -> dict[str, Any]:
    """DANGEROUS: ask me to approve uninstalling one program (D-55). Uninstalls NOTHING by itself.

    Finds the program, checks every rule (never Windows' parts, drivers, runtimes, or what Kairo runs on) and
    stores the exact plan as an approval ticket. Only my click or typed "yes" starts its uninstaller.
    """
    ticket = approvals.create("uninstall", {"name": name}, request=request)
    plan = ticket.plan
    return {"needs_approval": True, "ticket": ticket.id, "waiting_for": approvals.describe(ticket).title,
            "program": {"name": plan["name"], "publisher": plan["publisher"], "version": plan["version"]},
            "expires_in_minutes": APPROVAL_MINUTES, "note": approvals.CARD_NOTE}


def app_names(apps: dict[str, str] | None = None) -> list[str]:
    """The names open_app accepts, for the tool's description and its error message."""
    return list(APPS if apps is None else apps)


# ---------- The parts that touch Windows (tests replace these) ----------


def start_app(app_id: str) -> None:
    """Start an app by its Windows app ID, the way the Start menu does. No shell, no command line."""
    subprocess.Popen(["explorer.exe", rf"shell:AppsFolder\{app_id}"], creationflags=NO_CONSOLE_WINDOW)


def read_volume() -> tuple[int, bool]:
    """(volume 0-100, muted?) of the default speakers."""
    return _with_speakers(lambda volume: (round(volume.GetMasterVolumeLevelScalar() * 100), bool(volume.GetMute())))


def write_volume(level: int, unmute: bool = False) -> None:
    def change(volume: Any) -> None:
        volume.SetMasterVolumeLevelScalar(level / 100, None)
        if unmute:
            volume.SetMute(0, None)
    _with_speakers(change)


def press_key(code: int) -> None:
    """Press and release one key, as if on the keyboard."""
    user32 = ctypes.windll.user32
    user32.keybd_event(code, 0, KEYEVENTF_EXTENDEDKEY, 0)
    user32.keybd_event(code, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)


def lock_workstation() -> None:
    if not ctypes.windll.user32.LockWorkStation():
        raise DesktopToolError("Windows did not lock the screen.")


def launch_explorer(arguments: str) -> None:
    """File Explorer with arguments Kairo built itself: a quoted folder, or /select,"file". No shell."""
    subprocess.Popen(f"explorer.exe {arguments}", creationflags=NO_CONSOLE_WINDOW)


def start_file(path: Path) -> None:
    """Open a file in its usual app, like a double-click (Windows' "open" action)."""
    try:
        os.startfile(str(path))  # type: ignore[attr-defined]  # Windows only
    except OSError as error:
        raise DesktopToolError(f"Windows could not open {path.name}: {error.strerror or error}") from error


# ---------- Helpers ----------


def _existing(path: Any, allowed_roots: list[Path] | None) -> Path:
    """The same gate as the READ tools (allowed roots, blocked areas), never a link, and it must exist."""
    if not isinstance(path, str) or not path.strip():
        raise DesktopToolError("Give the full path of a file or folder, like C:\\Users\\...\\Downloads.")
    roots = ALLOWED_ROOTS if allowed_roots is None else allowed_roots
    full_path = check_path(path, roots)
    given = Path(path.strip())
    candidate = given if given.is_absolute() else roots[0] / given
    if candidate.is_symlink() or candidate.is_junction():
        raise DesktopToolError(f"Refused: {candidate} is a link to {full_path}. Ask for the real place instead.")
    if not full_path.exists():
        raise DesktopToolError(f"Not found: {full_path}")
    return full_path


def _find_app(name: str, apps: dict[str, str]) -> tuple[str, str]:
    """The app's name as written in config.py, and its app ID. Anything not on the list is refused."""
    wanted = name.strip().casefold() if isinstance(name, str) else ""
    for app_name, app_id in apps.items():
        if app_name.casefold() == wanted:
            return app_name, app_id
    raise DesktopToolError(f"{name!r} is not on Kairo's list of apps. It can open: {', '.join(apps)}. "
                           "The list is in config.py, which only the user can change.")


def my_windows() -> list[app_windows.AppWindow]:
    """The open windows, minus Chrome windows of someone else's profile on this laptop (D-67): for Kairo they
    are not there, so it never lists, shows or types into them. Unreadable profile = not mine."""
    return [window for window in app_windows.open_windows()
            if window.program != screen_rules.CHROME or screen_rules.is_my_profile(screen.chrome_profile(window.handle))]


def _window(window: app_windows.AppWindow) -> dict[str, Any]:
    return {"window": window.handle, "app": window.app, "title": window.title, "minimized": window.minimized}


def _find_window(to: str, windows: list[app_windows.AppWindow]) -> tuple[app_windows.AppWindow, int]:
    """The window `to` means, and how many windows matched as well as it did (D-46): a number from
    list_windows; "previous" (the one in front before, like Alt+Tab); or words from its app or title,
    where the window matching the most words wins, and among equals the one used most recently."""
    wanted = to.strip().lower()
    if not windows:
        raise DesktopToolError("No app windows are open.")
    if wanted.isdigit():
        for window in windows:
            if window.handle == int(wanted):
                return window, 1
        raise DesktopToolError(f"Window {to} is not open any more. Call list_windows again.")
    if wanted in FRONT_WORDS:
        return windows[0], 1
    if wanted in BACK_WORDS:
        if len(windows) < 2:
            raise DesktopToolError("There is no other window to go back to.")
        return windows[1], 1
    found: list[str] = re.findall(r"\w+", wanted)
    words = [WINDOW_ALIASES.get(word, word) for word in found if word not in WINDOW_NOISE and len(word) > 1]
    scores = [sum(word in f"{window.app} {window.title}".lower() for word in words) for window in windows]
    best = max(scores, default=0)
    if best == 0:
        raise DesktopToolError(f"No open window matches {to!r}. Call list_windows to see the open windows.")
    return windows[scores.index(best)], scores.count(best)


def _with_speakers[Result](job: Callable[[Any], Result]) -> Result:
    """Run one job on the speakers' volume control. Windows' audio (COM) must be set up in the thread
    that uses it, and MCP runs tools in worker threads, so the job gets a fresh thread of its own."""
    def in_own_thread() -> Result:
        from _ctypes import COMError  # Python's own; comtypes only passes it on

        import comtypes
        from pycaw.pycaw import AudioUtilities

        comtypes.CoInitialize()
        try:
            speakers = AudioUtilities.GetSpeakers()
            if speakers is None:
                raise DesktopToolError(NO_SPEAKERS)
            return job(speakers.EndpointVolume)
        except COMError as error:  # not an OSError, so the line below would miss it (DK-37)
            if error.hresult == NO_AUDIO_DEVICE:
                raise DesktopToolError(NO_SPEAKERS) from error
            raise DesktopToolError(f"Windows could not reach the speakers' volume: {error}") from error
        finally:
            comtypes.CoUninitialize()

    with ThreadPoolExecutor(max_workers=1) as worker:
        try:
            return worker.submit(in_own_thread).result()
        except OSError as error:
            raise DesktopToolError(f"Windows could not reach the speakers' volume: {error}") from error
