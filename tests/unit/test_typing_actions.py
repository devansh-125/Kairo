"""Unit tests for typing into any window (D-47): agent/typing_actions.py (the checks and the card),
desktop_logic.type_text (when a card is needed) and servers/keyboard.py (Windows' key records).
Cases DK-25 to DK-35 in TEST_CASES.md.

Every part that touches Windows is a fake: nothing is typed on my keyboard, no window moves, my screen
is never read. Approval tests use the temporary tickets database (tests/conftest.py).
"""

import ctypes
from typing import Any

import pytest

from agent import approvals, killswitch, taint, typing_actions
from agent.typing_actions import TypingError
from config import PROJECT_ROOT
from servers import app_windows, chrome_window, desktop_logic, keyboard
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
    monkeypatch.setattr(keyboard, "send_text", send_text)
    monkeypatch.setattr(keyboard, "press_enter", lambda: fake.update(enters=fake["enters"] + 1))
    monkeypatch.setattr(typing_actions, "BATCH_PAUSE_SECONDS", 0)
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


# ---------- Enter needs a card (DK-26, DK-30, DK-31) ----------


@pytest.mark.parametrize(("text", "enter", "why"), [
    ("hello", True, "pressing Enter"),
    ("line one\nline two", False, "line breaks"),
])
def test_enter_or_a_line_break_makes_one_card(screen: dict[str, Any], text: str, enter: bool, why: str) -> None:
    """DK-26: nothing typed yet; ONE card with the window and the exact text."""
    result = desktop_logic.type_text("notepad", text, press_enter=enter, request="q1")
    assert result["needs_approval"] is True and why in result["why"] and screen["typed"] == []
    [ticket] = approvals.waiting()
    card = approvals.describe(ticket)
    assert card.title == "Type into Notepad" + (" and press Enter" if enter else "")
    assert "Window:  shopping.txt - Notepad" in card.lines and all(line in card.lines for line in text.split("\n"))


def test_after_my_ok_the_card_types_and_presses_enter(screen: dict[str, Any]) -> None:
    """DK-26: Approve types exactly the card's text, line breaks as new lines, then Enter."""
    desktop_logic.type_text("notepad", "dear team,\nsee you", press_enter=True, request="q1")
    [ticket] = approvals.waiting()
    result = approvals.approve(ticket.id, "panel")
    assert typed(screen) == "dear team,\nsee you" and screen["enters"] == 1
    assert typing_actions.outcome(result) == "Typed 18 characters into Notepad and pressed Enter."


def test_after_private_data_typing_needs_a_card_but_window_titles_do_not_count(screen: dict[str, Any]) -> None:
    """DK-30 (D-37): a page or an app could pass on what is typed."""
    taint.mark_private("q-titles", desktop_logic.SAW_TITLES)
    assert "typed_characters" in desktop_logic.type_text("notepad", "hi", request="q-titles")
    taint.mark_private("q-file", "read a file")
    result = desktop_logic.type_text("notepad", "hi", request="q-file")
    assert result["needs_approval"] is True and "private data" in result["why"]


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
    assert result["needs_approval"] is False and "code editor" in result["note"] and screen["front"] == 0


def test_dry_run_types_nothing_and_says_if_a_card_is_needed(screen: dict[str, Any]) -> None:
    result = desktop_logic.type_text("notepad", "hi", press_enter=True, dry_run=True)
    assert result == {"dry_run": True, "would_type_into": {"window": 201, "app": "Notepad",
                                                           "title": "shopping.txt - Notepad", "minimized": False},
                      "characters": 2, "press_enter": True, "needs_approval": True}
    assert screen["typed"] == [] and screen["front"] == 0 and approvals.waiting() == []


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
    desktop_logic.type_text("notepad", "hi", press_enter=True)
    desktop_logic.type_text("notepad", "bye", press_enter=True)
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
