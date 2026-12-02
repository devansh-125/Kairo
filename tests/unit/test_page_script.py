"""Unit tests for the REAL browser_extension/page.js, run in Node on a pretend page (tests/js/page_harness.js).

Cases BR-29, BR-30, BR-34, BR-36 to BR-38 in docs/TEST_CASES.md. The Python FakeChrome cannot find these bugs: it compares dicts,
where key order never matters. Chrome's Native Messaging sorts the keys of every message, and page.js
compared JSON strings, so every real click failed with "The page changed" (DEVLOG 2026-11-30).
"""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
HARNESS = Path(__file__).resolve().parent.parent / "js" / "page_harness.js"


def run(scenario: str) -> Any:
    """Run one scenario of the harness and return what it printed."""
    done = subprocess.run(["node", str(HARNESS), scenario], capture_output=True, text=True, encoding="utf-8",
                          check=True, timeout=30)
    return json.loads(done.stdout)


def test_a_click_works_after_chrome_sorted_the_keys() -> None:
    """BR-29: the element comes back from Chrome with its keys in another order, and is still the same element."""
    answer = run("click-after-chrome-sorts-keys")
    assert answer["order_differs"] is True  # what Chrome really does: the old string check failed here
    assert answer["result"] == {"done": True} and answer["clicked"] is True
    assert answer["pointed"] is True  # the purple box showed what Kairo clicked


def test_a_page_that_changed_is_still_never_clicked() -> None:
    """BR-13, BR-29: the order no longer matters, but the words still do."""
    answer = run("click-after-the-page-changed")
    assert "page changed" in answer["result"]["error"] and answer["clicked"] is False


def test_a_long_name_is_never_cut_inside_an_emoji() -> None:
    """BR-29: half an emoji cannot travel through Chrome's messages, so it would never match again."""
    answer = run("a-long-name-with-an-emoji")
    assert answer["half_an_emoji"] is False and answer["characters"] == 100
    assert answer["name"].endswith("🍀")


def test_media_play_pause_skip_mute() -> None:
    """BR-30: each action, and the state the AI hears back."""
    steps = run("media")
    normal = {"fullscreen": False, "picture_in_picture": False, "speed": 1}
    assert steps["play 10"] == {"playing": True, "muted": False, "time": 0, "duration": 245, **normal}
    assert steps["forward 30"]["time"] == 30 and steps["back 10"]["time"] == 20
    assert steps["pause 10"]["playing"] is False
    assert steps["mute 10"]["muted"] is True and steps["unmute 10"]["muted"] is False
    assert steps["forward 9999"]["time"] == 245  # never past the end
    assert steps["restart 10"] == {"playing": True, "muted": False, "time": 0, "duration": 245, **normal}


def test_media_that_chrome_will_not_play_asks_for_a_person() -> None:
    """BR-30, BR-36: Chrome's autoplay rule. The page says so; background.js then acts as a person (D-41)."""
    assert run("media-blocked-by-chrome") == {
        "needs_person": True, "why": "Chrome lets only a person start the sound on a page nobody has clicked yet."}


def test_media_on_a_page_without_a_video() -> None:
    """BR-30"""
    assert "no video or song" in run("media-on-a-page-without-video")["error"]


def test_an_old_copy_of_the_page_tools_is_replaced() -> None:
    """After an extension update, a page that still holds the old tools gets the new ones."""
    assert run("an-old-copy-is-replaced") == {"version": 11, "has_media": True}


# ---------- You watch each step (BR-34, D-39) ----------


def test_the_page_changing_while_you_watch_stops_the_click() -> None:
    """BR-34: Kairo points for almost a second, then checks AGAIN: "Next video" became "Delete video"."""
    answer = run("the-page-changes-while-you-watch")
    assert "page changed" in answer["result"]["error"] and answer["clicked"] is False
    assert answer["box_gone"] is True


def test_typing_shows_letter_by_letter() -> None:
    """BR-34: the box shows i, is, ish, ishq, after the purple box pointed at it."""
    answer = run("type-letter-by-letter")
    assert answer["result"] == {"done": True} and answer["typed"] == ["i", "is", "ish", "ishq"]
    assert answer["pointed"] is True and answer["ms"] < 2000


def test_a_long_text_is_typed_in_pieces_within_seconds() -> None:
    """BR-34: 600 letters are not 600 pauses: at most about 43 steps, and all of the text arrives."""
    answer = run("type-a-long-text")
    assert answer["steps"] <= 43 and answer["last_is_all"] is True and answer["ms"] < 3500


# ---------- What Chrome lets only a person do (BR-36 to BR-38, D-41) ----------


def test_full_screen_without_a_person_says_so() -> None:
    """BR-36: no failed attempt: the page says Chrome wants a person, and background.js gives one."""
    assert run("fullscreen-without-a-person") == {"needs_person": True,
                                                  "why": "Chrome lets only a person turn on full screen."}


def test_full_screen_as_a_person_uses_the_players_own_button() -> None:
    """BR-36: like pressing YouTube's "Full screen (f)": the whole player, with its controls."""
    answer = run("fullscreen-as-a-person-uses-the-players-button")
    assert answer["state"]["fullscreen"] is True and answer["button_clicked"] is True and answer["whole_player"] is True


def test_a_slow_player_still_counts_as_full_screen() -> None:
    """BR-36: live on 2026-12-01, YouTube went full screen after Kairo's 1.5 s wait had already given up."""
    assert run("fullscreen-that-arrives-late")["fullscreen"] is True


def test_full_screen_without_a_player_button_uses_the_video_and_can_leave() -> None:
    """BR-36: any site's video; leaving full screen needs no person."""
    answer = run("fullscreen-as-a-person-without-a-button")
    assert answer["state"]["fullscreen"] is True and answer["left"]["fullscreen"] is False


def test_picture_in_picture_needs_a_person_and_speed_does_not() -> None:
    """BR-36"""
    answer = run("picture-in-picture-and-speed")
    assert answer["before"]["needs_person"] is True and answer["after"] is True and answer["speed"] == 1.5


def test_a_real_click_aims_at_the_middle_unless_something_covers_it() -> None:
    """BR-37: a real click lands on whatever is on top, so a pop-up over the button stops it."""
    answer = run("aim-a-real-click")
    assert answer["free"] == {"x": 170, "y": 110}
    assert "Something covers that element" in answer["covered"]["error"] and answer["clicked"] is False


def test_scroll_like_the_mouse_wheel() -> None:
    """BR-38: one screen (80%) at a time, never past the ends, and says when it is at the top or bottom."""
    steps = run("scroll-like-the-mouse-wheel")
    assert [step["at"] for step in steps.values()] == [800, 1600, 2000, 1200, 0]
    assert steps["2 bottom"]["at_bottom"] is True and steps["4 top"]["at_top"] is True


def test_whatsapp_chats_are_entries_named_by_their_first_line() -> None:
    """BR-44 (D-48): on 2026-12-02 Kairo found no chat to click in WhatsApp Web: its chats are cells of a grid's
    rows, not buttons or links. Only the innermost cell with words, inside a list; the empty row, a list item
    outside any list and the message rows are not entries."""
    assert run("whatsapp-chats-are-entries") == [
        {"kind": "field", "name": "Search or start a new chat", "role": "textbox"},
        {"kind": "entry", "name": "IIIT Lucknow 28", "more": "Pratibha: DP · 14:35", "role": "gridcell"},
        {"kind": "entry", "name": "Class Announcements", "more": "pay the fees by Friday", "role": "gridcell"},
        {"kind": "button", "name": "Delete chat"},
    ]


def test_a_click_presses_like_a_person_but_never_a_control_inside() -> None:
    """BR-45 (D-48): press, release, click on the part under the middle (WhatsApp opens a chat on the press);
    a different control there ("Delete chat") is never pressed: the element Kairo checked is."""
    answer = run("a-click-presses-like-a-person")
    assert answer["first"] == {"done": True} and answer["second"] == {"done": True}
    events = ["pointerdown", "mousedown", "pointerup", "mouseup", "click"]
    assert answer["on_the_name"] == events and answer["on_the_row"] == events and answer["on_delete"] == []


def test_scroll_a_panel_when_the_page_never_moves() -> None:
    """BR-46 (D-48): the biggest panel (the messages, scrolled up from the newest); with a chat, the chat list."""
    answer = run("scroll-a-panel-inside-an-app")
    assert answer["messages"]["area"] == "Messages" and answer["messages_at"] == 6560
    assert answer["list"]["area"] == "Chat list" and answer["list_at"] == 640


def test_a_covered_chrome_window_still_scrolls_all_the_way() -> None:
    """BR-46: Chrome pauses smooth scrolling in a covered window; Kairo jumps the rest and says how far it moved."""
    answer = run("a-covered-window-still-scrolls")
    assert answer["up_at"] == 6560 and answer["up"]["moved"] == -640
    assert answer["bottom_at"] == 7200 and answer["bottom"]["at_bottom"] is True and answer["bottom"]["moved"] == 640
