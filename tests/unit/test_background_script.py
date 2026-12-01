"""Unit tests for the REAL browser_extension/background.js, run in Node with a pretend Chrome
(tests/js/background_harness.js). Cases BR-31 and BR-33 in docs/TEST_CASES.md.

The pretend window 1 (minimized) has my Gmail, my WhatsApp (showing) and Kairo's YouTube tab;
window 2 has a Google Docs tab.
"""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
HARNESS = Path(__file__).resolve().parent.parent / "js" / "background_harness.js"


def run(scenario: str) -> Any:
    """Run one scenario of the harness and return what it printed."""
    done = subprocess.run(["node", str(HARNESS), scenario], capture_output=True, text=True, encoding="utf-8",
                          check=True, timeout=30)
    return json.loads(done.stdout)


def test_switching_tabs_like_a_person() -> None:
    """BR-33: each switch really changes the tab that is showing, in the window it is in."""
    steps = run("switch-like-a-person")
    assert steps["next"] == {"tab": 13, "site": "www.youtube.com", "title": "ishq - YouTube", "position": 3, "of": 3,
                             "kairo_tab": True, "showing": 13}
    assert steps["previous"]["showing"] == 12 and steps["previous"]["kairo_tab"] is False
    assert steps["1"]["site"] == "mail.google.com" and steps["1"]["showing"] == 11
    assert steps["last"]["showing"] == 13
    assert steps["whatsapp web"]["showing"] == 12  # every word, in the name or the address
    assert steps["docs"]["showing"] == 21  # a tab in my other Chrome window


def test_a_minimized_chrome_comes_back_and_to_the_front() -> None:
    """BR-31: out of the taskbar first, then in front."""
    assert run("the-first-switch-brings-the-minimized-window-back") == [
        {"window": 1, "state": "normal"}, {"window": 1, "focused": True}]


def test_a_dry_run_switches_nothing() -> None:
    """BR-33"""
    answer = run("a-dry-run-switches-nothing")
    assert answer["answer"]["tab"] == 11 and answer["showing"] == 12 and answer["window_changes"] == 0


def test_tabs_that_are_not_there() -> None:
    """BR-33: clear messages for the AI."""
    errors = run("tabs-that-are-not-there")
    assert errors["number"]["error"] == "This Chrome window has 3 tabs, so there is no tab 7."
    assert "netflix" in errors["words"]["error"] and "Say which tab" in errors["empty"]["error"]


# ---------- Acting as a person through Chrome's debugger (BR-36, BR-37, D-41) ----------


def test_full_screen_borrows_one_real_moment_and_lets_go() -> None:
    """BR-36: the page said "needs a person": attach, one userGesture moment, ask again, detach."""
    answer = run("fullscreen-as-a-person")
    assert answer["state"]["fullscreen"] is True
    assert answer["debugger"] == [["attach", 13, "1.3"], ["Runtime.evaluate", {"expression": "0", "userGesture": True}],
                                  ["detach", 13]]


def test_what_kairo_can_do_itself_never_uses_the_debugger() -> None:
    """BR-36: no bar "Kairo started debugging this browser" when it is not needed."""
    assert run("play-needs-no-person")["debugger"] == []


def test_before_i_allow_it_the_ai_is_told_where() -> None:
    """BR-36, BR-41: my switch is off: the debugger is never touched, and the message says where to turn it on."""
    answer = run("fullscreen-before-i-allowed-it")
    assert "“Act as a person”" in answer["error"] and "Kairo icon" in answer["error"] and "full screen" in answer["error"]
    assert answer["debugger"] == []


def test_only_a_switch_that_is_exactly_on_counts() -> None:
    """BR-41 (D-44): missing, or anything but true (like the text "true"), is off: no debugger at all."""
    answer = run("a-switch-that-is-not-exactly-on")
    assert len(answer["answers"]) == 4 and all("“Act as a person”" in each["error"] for each in answer["answers"])
    assert answer["debugger"] == []


def test_web_pages_can_never_reach_my_switches() -> None:
    """BR-41 (D-44): the extension locks its storage to its own pages and service worker at once, so page.js
    (which runs inside web pages) can never read or flip "act as a person"."""
    assert run("storage-is-locked")["accessLevels"] == [{"accessLevel": "TRUSTED_CONTEXTS"}]


def test_a_click_as_a_person_is_a_real_mouse_click_at_the_middle() -> None:
    """BR-37: move, press, release at the point page.js aimed at; then the debugger lets go."""
    log = run("click-as-a-person")["debugger"]
    assert [entry[0] for entry in log] == ["attach", "Input.dispatchMouseEvent", "Input.dispatchMouseEvent",
                                           "Input.dispatchMouseEvent", "detach"]
    assert [entry[1]["type"] for entry in log[1:4]] == ["mouseMoved", "mousePressed", "mouseReleased"]
    assert all((entry[1]["x"], entry[1]["y"]) == (170, 110) for entry in log[1:4])


def test_a_covered_click_clicks_nothing_and_still_lets_go() -> None:
    """BR-37: a pop-up on top: no mouse event at all, and the debugger is detached anyway."""
    answer = run("a-covered-click-still-lets-go-of-the-debugger")
    assert "covers" in answer["error"] and answer["debugger"] == [["attach", 13, "1.3"], ["detach", 13]]


def test_reload_answers_first_then_loads_the_newest_files() -> None:
    """BR-39 (D-42): Kairo gets its answer before the extension restarts, then Chrome reloads it."""
    answer = run("reload-answers-first-then-reloads")
    assert answer == {"answer": {"reloading": True}, "reloaded_before_answering": False, "reloaded_after": True}
