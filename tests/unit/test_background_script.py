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
