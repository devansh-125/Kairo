"""Unit tests for typing into any window (D-47): agent/typing_actions.py (the checks and the card),
desktop_logic.type_text (the countdown before Enter, D-64, and the one card left) and servers/keyboard.py
(Windows' key records). Cases DK-25 to DK-35 in TEST_CASES.md.

Every part that touches Windows is a fake: nothing is typed on my keyboard, no window moves, my screen
is never read. Approval tests use the temporary tickets database (tests/conftest.py).
"""

import ctypes
from typing import Any

import pytest

from agent import approvals, countdown, killswitch, taint, typing_actions
from agent.typing_actions import TypingError
from config import PROJECT_ROOT
from servers import app_windows, chrome_window, desktop_logic, keyboard
from servers import screen as screen_adapter
from servers.app_windows import AppWindow
from servers.keyboard import DOCUMENT, EDIT, Spot

NOTEPAD = AppWindow(201, "Notepad", "shopping.txt - Notepad", False, "notepad.exe", "Notepad")
# VS Code open on Kairo's own folder, whatever that folder is called: "kairo" on my laptop, "Kairo" on GitHub,
# anything in a fresh copy (D-49).
KAIRO_CODE = AppWindow(202, "Visual Studio Code", f"brain.py - {PROJECT_ROOT.name} - Visual Studio Code", False,
                       "code.exe", "Chrome_WidgetWin_1")
CHROME = AppWindow(203, "Google Chrome", "Kesariya - YouTube - Google Chrome", False, "chrome.exe",
                   "Chrome_WidgetWin_1")
TERMINAL = AppWindow(204, "Windows Terminal", "PowerShell", False, "windowsterminal.exe",
                     "CASCADIA_HOSTING_WINDOW_CLASS")
RUN = AppWindow(205, "Windows Explorer", "Run", False, "explorer.exe", "#32770")
REGEDIT = AppWindow(206, "Registry Editor", "Registry Editor", False, "regedit.exe", "RegEdit_RegEdit")
TEXT_BOX = Spot(EDIT, "messageInput_cKsPxg", "Message", False)


@pytest.fixture
def screen(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A fake screen and keyboard: records what was brought forward, typed and pressed."""
    fake: dict[str, Any] = {"windows": [NOTEPAD, KAIRO_CODE, CHROME, TERMINAL, RUN, REGEDIT], "front": 0,
                            "spot": TEXT_BOX, "host": "www.youtube.com", "typed": [], "enters": 0,
                            "take_over_after": None}

    def raise_window(handle: int) -> bool:
        fake["front"] = handle
        return True

    def send_text(text: str) -> None:
        fake["typed"].append(text)
        if fake["take_over_after"] is not None and len(fake["typed"]) >= fake["take_over_after"]:
            fake["front"] = 999  # I clicked another window

    monkeypatch.setattr(app_windows, "open_windows", lambda: fake["windows"])
    monkeypatch.setattr(chrome_window, "raise_window", raise_window)
    monkeypatch.setattr(keyboard, "foreground_window", lambda: fake["front"])
    monkeypatch.setattr(keyboard, "focused_spot", lambda: fake["spot"])
    monkeypatch.setattr(keyboard, "browser_address", lambda handle: fake["host"])
    monkeypatch.setattr(screen_adapter, "chrome_profile", lambda handle: "Default")  # my own Chrome (D-67: HD-27 tests others)
    monkeypatch.setattr(keyboard, "send_text", send_text)
    monkeypatch.setattr(keyboard, "press_enter", lambda: fake.update(enters=fake["enters"] + 1))
    monkeypatch.setattr(typing_actions, "BATCH_PAUSE_SECONDS", 0)
    fake["countdowns"], fake["say_no"] = [], False

    def fake_countdown(what: str, detail: str = "") -> bool:
        """The countdown (D-64), without waiting: records what it showed and what was typed by then."""
        fake["countdowns"].append({"what": what, "detail": detail, "typed_by_then": "".join(fake["typed"])})
        return not fake["say_no"]

    monkeypatch.setattr(countdown, "wait", fake_countdown)
    return fake


def typed(screen: dict[str, Any]) -> str:
    return "".join(screen["typed"])


# ---------- Plain text: at once (DK-25) ----------


def test_plain_text_is_typed_at_once_where_the_cursor_is(screen: dict[str, Any]) -> None:
    """DK-25: the window comes to the front; no card; the answer counts the characters."""
    result = desktop_logic.type_text("notepad", "milk, eggs and bread")
    assert typed(screen) == "milk, eggs and bread" and screen["front"] == 201 and screen["enters"] == 0
    assert result["typed_characters"] == 20 and result["window"]["app"] == "Notepad" and not result["pressed_enter"]
    assert approvals.waiting() == []


def test_front_means_the_window_in_front(screen: dict[str, Any]) -> None:
    assert desktop_logic.type_text("front", "hi")["window"]["window"] == 201


# ---------- Enter waits a countdown (DK-26, DK-30, D-64) ----------


def test_enter_comes_after_the_countdown_and_the_text_before_it(screen: dict[str, Any]) -> None:
    """DK-26 (D-64): no card. The text is typed, then "Sending in 3..." (I see the text), then Enter."""
    result = desktop_logic.type_text("notepad", "hello", press_enter=True, request="q1")
    assert screen["countdowns"] == [{"what": "Press Enter in Notepad", "detail": "hello", "typed_by_then": "hello"}]
    assert typed(screen) == "hello" and screen["enters"] == 1 and result["pressed_enter"] is True
    assert approvals.waiting() == []


def test_a_line_break_waits_the_countdown_before_any_key(screen: dict[str, Any]) -> None:
    """DK-26 (D-64): in some chats a new line already sends, so the countdown comes first."""
    desktop_logic.type_text("notepad", "line one\nline two")
    assert screen["countdowns"][0]["typed_by_then"] == "" and typed(screen) == "line one\nline two"
    assert screen["enters"] == 0


def test_my_no_during_the_countdown_sends_nothing(screen: dict[str, Any]) -> None:
    """DK-36 (D-64): Cancel, a spoken "no" or Stop: Enter is never pressed, and the AI is told not to retry."""
    screen["say_no"] = True
    result = desktop_logic.type_text("notepad", "hello", press_enter=True)
    assert typed(screen) == "hello" and screen["enters"] == 0
    assert result["cancelled"] is True and result["pressed_enter"] is False and "Do not try again" in result["note"]
    nothing = desktop_logic.type_text("notepad", "a\nb")
    assert nothing["cancelled"] is True and typed(screen) == "hello"


def test_plain_text_needs_no_countdown(screen: dict[str, Any]) -> None:
    desktop_logic.type_text("notepad", "milk")
    assert screen["countdowns"] == []


def test_a_type_text_card_made_before_d64_still_types_and_presses_enter(screen: dict[str, Any]) -> None:
    """DK-26: Approve types exactly the card's text, line breaks as new lines, then Enter."""
    ticket = approvals.create("type_text", {"window": 201, "text": "dear team,\nsee you", "enter": True,
                                            "why": "pressing Enter can send", "request": "q1"}, request="q1")
    result = approvals.approve(ticket.id, "panel")
    assert typed(screen) == "dear team,\nsee you" and screen["enters"] == 1
    assert typing_actions.outcome(result) == "Typed 18 characters into Notepad and pressed Enter."


def test_private_data_in_the_chat_no_longer_needs_a_card(screen: dict[str, Any]) -> None:
    """DK-30 (D-64, was D-37): only deleting asks now; the typing itself is still checked as always."""
    taint.mark_private("q-file", "read a file")
    result = desktop_logic.type_text("notepad", "hi", request="q-file")
    assert result["typed_characters"] == 2 and approvals.waiting() == []


MONACO = Spot(EDIT, "inputarea monaco-mouse-cursor-text", "", False)  # VS Code's code editor (seen live)


def test_claudes_chat_box_in_kairos_vs_code_window_needs_no_card(screen: dict[str, Any]) -> None:
    """DK-31: on 2026-12-02 a card asked before typing into Claude's chat box in my kairo window: not wanted."""
    result = desktop_logic.type_text("kairo vs code", "what do we build next?")
    assert typed(screen) == "what do we build next?" and result["typed_characters"] == 22
    assert approvals.waiting() == []


def test_a_code_editor_on_kairos_own_folder_needs_a_card(screen: dict[str, Any]) -> None:
    """DK-31: with auto-save, typing there changes Kairo's own files; after my OK it types."""
    screen["spot"] = MONACO
    result = desktop_logic.type_text("kairo vs code", "x = 1")
    assert result["needs_approval"] is True and "code editor on Kairo's own folder" in result["why"]
    assert screen["typed"] == []
    [ticket] = approvals.waiting()
    approvals.approve(ticket.id, "panel")
    assert typed(screen) == "x = 1"


def test_a_code_editor_in_another_project_needs_no_card(screen: dict[str, Any]) -> None:
    screen["spot"] = MONACO
    screen["windows"] = [AppWindow(207, "Visual Studio Code", "app.py - college - Visual Studio Code", False,
                                   "code.exe", "Chrome_WidgetWin_1")]
    assert desktop_logic.type_text("college", "x = 1")["typed_characters"] == 5


def test_a_dry_run_on_kairos_folder_says_a_code_editor_would_need_a_card(screen: dict[str, Any]) -> None:
    result = desktop_logic.type_text("kairo vs code", "hi", dry_run=True)
    assert result["countdown_seconds"] == 0 and "code editor" in result["note"] and screen["front"] == 0


def test_dry_run_types_nothing_and_says_if_a_countdown_comes(screen: dict[str, Any]) -> None:
    result = desktop_logic.type_text("notepad", "hi", press_enter=True, dry_run=True)
    assert result == {"dry_run": True, "would_type_into": {"window": 201, "app": "Notepad",
                                                           "title": "shopping.txt - Notepad", "minimized": False},
                      "characters": 2, "press_enter": True, "countdown_seconds": 3}
    assert screen["typed"] == [] and screen["front"] == 0 and screen["countdowns"] == []


# ---------- Where it may type (DK-27 to DK-29) ----------


@pytest.mark.parametrize(("spot", "message"), [
    (Spot(EDIT, "", "Password", True), "password field"),
    (Spot(50000, "", "Send", False), "not in a text box"),       # a button: a space would press it
    (Spot(50008, "", "Files", False), "not in a text box"),      # a list
    (Spot(EDIT, "xterm-helper-textarea", "Terminal 1, powershell", False), "terminal"),  # VS Code's terminal
])
def test_only_into_a_text_box(screen: dict[str, Any], spot: Spot, message: str) -> None:
    """DK-27"""
    screen["spot"] = spot
    with pytest.raises(TypingError, match=message):
        desktop_logic.type_text("notepad", "hello")
    assert screen["typed"] == []


def test_a_document_counts_as_a_text_place(screen: dict[str, Any]) -> None:
    screen["spot"] = Spot(DOCUMENT, "", "Page 1", False)  # Word, the new Notepad
    assert desktop_logic.type_text("notepad", "hello")["typed_characters"] == 5


@pytest.mark.parametrize("window", ["powershell", "run", "registry"])
def test_never_a_terminal_the_run_box_or_system_tools(screen: dict[str, Any], window: str) -> None:
    """DK-28: refused before anything comes to the front."""
    with pytest.raises(TypingError, match="Refused"):
        desktop_logic.type_text(window, "del *")
    assert screen["typed"] == [] and screen["front"] == 0


def test_never_a_bank_or_payment_site(screen: dict[str, Any]) -> None:
    """DK-29: Kairo reads the browser's address bar; unreadable = refused."""
    assert desktop_logic.type_text("chrome", "lofi beats")["typed_characters"] == 10
    screen["host"] = "www.paypal.com"
    with pytest.raises(TypingError, match="bank, payment"):
        desktop_logic.type_text("chrome", "lofi beats")
    screen["host"] = None
    with pytest.raises(TypingError, match="could not read which site"):
        desktop_logic.type_text("chrome", "lofi beats")
    screen["host"], screen["spot"] = "", Spot(EDIT, "", "Address and search bar", False)
    with pytest.raises(TypingError, match="paypal.com is a bank"):
        desktop_logic.type_text("chrome", "paypal.com/send")
    assert screen["typed"] == ["lofi beats"]


# ---------- Stopping, the text, and cards made earlier (DK-32 to DK-34) ----------


def test_stops_at_once_when_i_take_over(screen: dict[str, Any]) -> None:
    """DK-32: I clicked another window after the first 40 characters."""
    screen["take_over_after"] = 1
    result = desktop_logic.type_text("notepad", "a" * 100)
    assert typed(screen) == "a" * 40 and result["stopped"] is True and result["typed_characters"] == 40


def test_stops_when_the_kill_switch_is_pressed(screen: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """DK-32"""
    def stop_after_first_part(text: str) -> None:
        screen["typed"].append(text)
        killswitch.stop("hotkey")

    monkeypatch.setattr(keyboard, "send_text", stop_after_first_part)
    result = desktop_logic.type_text("notepad", "b" * 100)
    assert typed(screen) == "b" * 40 and result["stopped"] is True


@pytest.mark.parametrize("text", ["नमस्ते, कैसे हो?", "ok 👍🏽 done", "x" * 2000])
def test_any_text_up_to_2000_characters(screen: dict[str, Any], text: str) -> None:
    """DK-33"""
    desktop_logic.type_text("notepad", text)
    assert typed(screen) == text


@pytest.mark.parametrize("text", ["name\tsend", "\x1b", "", "x" * 2001, None])
def test_tab_keys_and_too_long_are_refused(screen: dict[str, Any], text: Any) -> None:
    """DK-33: Tab moves to a button, and a space would then press it."""
    with pytest.raises(TypingError):
        desktop_logic.type_text("notepad", text)
    assert screen["typed"] == []


def test_a_card_whose_window_changed_types_nothing(screen: dict[str, Any]) -> None:
    """DK-34: a new title (another file in front) or a closed window: "things changed", ask again."""
    for text in ("hi", "bye"):
        approvals.create("type_text", {"window": 201, "text": text, "enter": True, "why": "", "request": "q1"})
    first, second = approvals.waiting()
    screen["windows"] = [AppWindow(201, "Notepad", "passwords.txt - Notepad", False, "notepad.exe", "Notepad")]
    with pytest.raises(approvals.ApprovalError, match="changed"):
        approvals.approve(first.id, "panel")
    screen["windows"] = []
    with pytest.raises(approvals.ApprovalError):
        approvals.approve(second.id, "panel")
    assert screen["typed"] == [] and screen["enters"] == 0


# ---------- Windows' own parts (DK-35) ----------


def test_key_records_for_letters_emoji_and_new_lines() -> None:
    """DK-35: each UTF-16 unit goes down and up (an emoji is two units); a line break is Shift+Enter."""
    records = keyboard.key_presses("a👍\n")
    assert ctypes.sizeof(keyboard.Input) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)
    unicode = [record.union.ki.wScan for record in records if record.union.ki.dwFlags & keyboard.KEYEVENTF_UNICODE]
    assert unicode == [ord("a"), ord("a"), 0xD83D, 0xD83D, 0xDC4D, 0xDC4D]
    keys = [(record.union.ki.wVk, bool(record.union.ki.dwFlags & keyboard.KEYEVENTF_KEYUP)) for record in records[-4:]]
    assert keys == [(keyboard.VK_SHIFT, False), (keyboard.VK_RETURN, False), (keyboard.VK_RETURN, True),
                    (keyboard.VK_SHIFT, True)]


@pytest.mark.parametrize(("address", "host"), [
    ("youtube.com/watch?v=1", "youtube.com"), ("https://www.PayPal.com/send", "www.paypal.com"),
    ("", ""), ("how to cook rice", ""),
])
def test_the_host_in_an_address_bar(address: str, host: str) -> None:
    assert keyboard.host_of(address) == host


def test_real_ui_automation_starts() -> None:
    """DK-35 canary: Windows' UI Automation opens through comtypes (nothing is read or typed)."""
    started, kinds = keyboard._with_automation(  # checked inside UI Automation's own thread
        lambda automation, uia: (automation is not None, (uia.UIA_EditControlTypeId, uia.UIA_DocumentControlTypeId)))
    assert started and kinds == (EDIT, DOCUMENT)
