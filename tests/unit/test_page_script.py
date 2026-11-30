"""Unit tests for the REAL browser_extension/page.js, run in Node on a pretend page (tests/js/page_harness.js).

Cases BR-29, BR-30 and BR-34 in docs/TEST_CASES.md. The Python FakeChrome cannot find these bugs: it compares dicts,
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
    assert steps["play 10"] == {"playing": True, "muted": False, "time": 0, "duration": 245}
    assert steps["forward 30"]["time"] == 30 and steps["back 10"]["time"] == 20
    assert steps["pause 10"]["playing"] is False
    assert steps["mute 10"]["muted"] is True and steps["unmute 10"]["muted"] is False
    assert steps["forward 9999"]["time"] == 245  # never past the end
    assert steps["restart 10"] == {"playing": True, "muted": False, "time": 0, "duration": 245}


def test_media_that_chrome_will_not_play_says_what_to_do() -> None:
    """BR-30: Chrome's autoplay rule; the media key counts as the user, so the AI is told to use it."""
    assert "media_control" in run("media-blocked-by-chrome")["error"]


def test_media_on_a_page_without_a_video() -> None:
    """BR-30"""
    assert "no video or song" in run("media-on-a-page-without-video")["error"]


def test_an_old_copy_of_the_page_tools_is_replaced() -> None:
    """After an extension update, a page that still holds the old tools gets the new ones."""
    assert run("an-old-copy-is-replaced") == {"version": 3, "has_media": True}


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
