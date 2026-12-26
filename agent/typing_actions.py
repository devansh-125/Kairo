"""Typing into any window, the way I would on my keyboard, with Kairo's checks (D-47).

Layer 3 (safety). Kairo types where that window's cursor is. Text appears at once; Enter (and a line break,
which can send in a chat) waits COUNTDOWN_SECONDS first (agent/countdown.py, D-64), so I can still say no: the
text is typed, "Sending in 3..." shows, then Enter. Every time, before a single key is pressed:
- never a terminal or command window (Windows Terminal, PowerShell, cmd, VS Code's terminal panel), the Run
  box or Windows' system tools: typed text there can run commands;
- the cursor must be in a text box (UI Automation says so), never a password field: on a button, a typed
  space would press it ("Send");
- in a browser, the address bar is read: never a bank, payment, trading or password site (web_rules.py),
  and if Kairo cannot read it, it does not type;
- the window must really be in front; if I switch away or press the kill switch, Kairo stops at once;
- a code editor on Kairo's own folder (VS Code's Monaco) needs my card: with auto-save, typing there changes
  Kairo's files. Its chat box or any other text box there does not.
Typed text is never logged (tool_runner.py keeps only its length). That one card ("type_text" in approvals.py)
shows the window and the exact text, and runs the same checks again after my OK.
Tests: DK-25 to DK-35 in TEST_CASES.md.
"""

import re
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from agent import killswitch, web_rules
from agent.countdown import CANCELLED_NOTE
from config import PROJECT_ROOT
from servers import app_windows, chrome_window, keyboard
from servers.app_windows import AppWindow

MAX_TYPED = 2000
BATCH = 40                  # characters typed at once; between batches Kairo checks I have not taken over
BATCH_PAUSE_SECONDS = 0.01  # a breath between batches, so slow apps never lose letters
TERMINALS = {"windowsterminal.exe", "wt.exe", "openconsole.exe", "conhost.exe", "cmd.exe", "powershell.exe",
             "pwsh.exe", "powershell_ise.exe", "wsl.exe", "bash.exe", "mintty.exe", "alacritty.exe",
             "wezterm-gui.exe", "putty.exe", "kitty.exe", "hyper.exe", "tabby.exe", "warp.exe"}
SYSTEM_TOOLS = {"regedit.exe", "mmc.exe", "taskmgr.exe", "control.exe", "gpedit.exe"}
TERMINAL_CLASSES = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow"}
RUN_BOX = ("#32770", "Run")
TERMINAL_SPOT = re.compile(r"xterm|terminal", re.IGNORECASE)  # VS Code's terminal panel is xterm.js
BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe", "vivaldi.exe"}
# A window on Kairo's own folder (VS Code shows "brain.py - kairo - Visual Studio Code"), and a code editor in it
# (VS Code's Monaco editor). A chat box or a search box there is free; the code editor needs my card.
KAIRO_FOLDER = re.compile(rf"\b{re.escape(PROJECT_ROOT.name)}\b", re.IGNORECASE)
CODE_EDITOR = re.compile(r"\binputarea\b|native-edit-context", re.IGNORECASE)
KAIRO_CODE = ("the cursor is in a code editor on Kairo's own folder, and with auto-save typing there changes "
              "Kairo's files; Kairo never changes itself without your OK")


class TypingError(ValueError):
    """Kairo did not type, and the message says why (written for the model and for me)."""


class NeedsMyOk(Exception):
    """Nothing was typed: this needs my card first (the reason is the message)."""


def on_kairos_folder(window: AppWindow) -> bool:
    return bool(KAIRO_FOLDER.search(window.title))


def check_text(text: Any) -> str:
    """1 to 2,000 characters of text. Line breaks are fine (they need a card); Tab and other keys never:
    Tab moves to a button, and a space then presses it."""
    if not isinstance(text, str) or not text or len(text) > MAX_TYPED:
        raise TypingError(f"The text to type must be 1 to {MAX_TYPED:,} characters.")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if any((ord(character) < 32 and character != "\n") or ord(character) == 127 for character in text):
        raise TypingError("Kairo types letters, words and line breaks only, never Tab or other keys.")
    return text


def check_window(window: AppWindow) -> None:
    """Never a terminal, the Run box or Windows' system tools."""
    if window.program in TERMINALS or window.kind in TERMINAL_CLASSES:
        raise TypingError(f"Refused: {window.app} is a terminal, where typed text can run commands. "
                          "Kairo never types there.")
    if (window.kind, window.title) == RUN_BOX or window.program in SYSTEM_TOOLS:
        raise TypingError(f"Refused: {window.title or window.app} can run programs or change Windows. "
                          "Kairo never types there.")


def check_spot(spot: keyboard.Spot, window: AppWindow) -> None:
    """The cursor must be in a text box: not a password field, not a terminal panel, not a button."""
    if spot.password:
        raise TypingError("Refused: the cursor is in a password field. Kairo never types passwords; please type "
                          "it yourself.")
    if TERMINAL_SPOT.search(spot.class_name) or TERMINAL_SPOT.search(spot.name):
        raise TypingError(f"Refused: the cursor in {window.app} is in a terminal, where typed text can run "
                          "commands. Ask the user to click into the editor or the chat box first.")
    if not spot.is_text:
        raise TypingError(f"The cursor in {window.app} is not in a text box, so Kairo typed nothing. Ask the user "
                          "to click where the text should go, then try again.")


def check_site(window: AppWindow, spot: keyboard.Spot, text: str) -> None:
    """In a browser: never a bank, payment, trading or password site, and never type one into the address bar."""
    if window.program not in BROWSERS:
        return
    host = keyboard.browser_address(window.handle)
    if host is None:
        raise TypingError(f"Kairo could not read which site {window.app} shows, so it typed nothing.")
    if host and web_rules.is_blocked(host):
        raise TypingError(f"Refused: {host} is a bank, payment, trading or password site. Kairo never types there.")
    going_to = keyboard.host_of(text) if spot.name in keyboard.ADDRESS_BAR_NAMES else ""
    if going_to and web_rules.is_blocked(going_to):
        raise TypingError(f"Refused: {going_to} is a bank, payment, trading or password site.")


def find(handle: int) -> AppWindow:
    """The window with this number, if it is still open."""
    for window in app_windows.open_windows():
        if window.handle == handle:
            return window
    raise TypingError("That window is not open any more, so Kairo typed nothing.")


def type_into(window: AppWindow, text: str, enter: bool = False, keep_going: Callable[[], bool] = lambda: True,
              guard_kairo: bool = False, before_send: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Bring the window to the front, check everything, then type. Stops at once if I take over.
    guard_kairo: the cursor in a code editor on Kairo's own folder raises NeedsMyOk (a card has my OK already).
    before_send: the countdown (D-64), run right before the first key that could send: before typing a text with
    line breaks, else before Enter. False = I said no, so that key is never pressed."""
    check_window(window)
    if not chrome_window.raise_window(window.handle):
        raise TypingError(f"Windows did not let Kairo bring {window.app} to the front, so it typed nothing.")
    spot = keyboard.focused_spot()
    check_spot(spot, window)
    check_site(window, spot, text)
    if guard_kairo and on_kairos_folder(window) and CODE_EDITOR.search(spot.class_name):
        raise NeedsMyOk(KAIRO_CODE)
    if before_send and "\n" in text and not before_send():
        return _result(window, 0, False, cancelled=True)
    typed = 0
    for start in range(0, len(text), BATCH):
        if not _still_mine(window, keep_going):
            return _result(window, typed, False, stopped=True)
        keyboard.send_text(text[start:start + BATCH])
        typed = min(len(text), start + BATCH)
        time.sleep(BATCH_PAUSE_SECONDS)
    if enter:
        if before_send and "\n" not in text and not before_send():
            return _result(window, typed, False, cancelled=True)
        if not _still_mine(window, keep_going):
            return _result(window, typed, False, stopped=True)
        keyboard.press_enter()
    return _result(window, typed, enter)


# ---------- "type_text": the card (approvals.py) ----------


def prepare(arguments: dict[str, Any], _roots: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Check it again and make the plan I am shown. Types nothing. A closed window or a new title = a new plan."""
    window = find(int(arguments.get("window") or 0))
    check_window(window)
    text, enter = check_text(arguments.get("text")), bool(arguments.get("enter"))
    why, request = str(arguments.get("why") or ""), str(arguments.get("request") or "")
    exact = {"window": window.handle, "text": text, "enter": enter, "why": why, "request": request}
    plan = {"window": window.handle, "app": window.app, "title": window.title, "text": text, "enter": enter,
            "why": why}
    return exact, plan


def run(exact: dict[str, Any], _roots: Any, _ticket_id: int) -> dict[str, Any]:
    """Type exactly the approved text into exactly that window (all checks again, at the moment of typing)."""
    started = datetime.now()
    return type_into(find(exact["window"]), exact["text"], exact["enter"],
                     keep_going=lambda: not killswitch.stopped_since(started))


def describe(plan: dict[str, Any]) -> tuple[str, list[str], str]:
    enter = " and press Enter" if plan["enter"] else ""
    lines = [f"Window:  {plan['title']}", "", "Kairo will type exactly this, where the cursor is:",
             *plan["text"].split("\n")]
    if "\n" in plan["text"]:
        lines += ["", "Line breaks are typed as new lines (Shift+Enter), not as Enter."]
    if plan["enter"]:
        lines += ["", "Then it presses Enter (this can send or run it)."]
    because = f"Kairo asks because {plan['why']}. " if plan.get("why") else ""
    return (f"Type into {plan['app']}{enter}", lines,
            f"{because}It never types into a password field, a terminal, or a bank or payment site.")


def outcome(result: dict[str, Any]) -> str:
    app = result.get("window", {}).get("app", "the window")
    if result.get("stopped"):
        return f"Kairo stopped after {result['typed_characters']:,} characters: you switched away or pressed Stop."
    enter = " and pressed Enter" if result.get("pressed_enter") else ""
    return f"Typed {result['typed_characters']:,} characters into {app}{enter}."


# ---------- Helpers ----------


def _still_mine(window: AppWindow, keep_going: Callable[[], bool]) -> bool:
    """Still in front, and Kairo was not stopped: else I took over, and Kairo must stop typing."""
    return keyboard.foreground_window() == window.handle and keep_going()


def _result(window: AppWindow, typed: int, enter: bool, stopped: bool = False,
            cancelled: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {"typed_characters": typed, "pressed_enter": enter,
                              "window": {"window": window.handle, "app": window.app, "title": window.title}}
    if stopped:
        result.update(stopped=True, note="Kairo stopped typing: the user switched to another window or pressed Stop.")
    if cancelled:
        result.update(cancelled=True, note=CANCELLED_NOTE)
    return result
