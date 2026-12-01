"""Unit tests for the REAL browser_extension/options.js (the extension's page), run in Node with a pretend
page and a pretend Chrome (tests/js/options_harness.js). Case BR-42 in docs/TEST_CASES.md (D-44)."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
HARNESS = Path(__file__).resolve().parent.parent / "js" / "options_harness.js"
WEBSITES = {"origins": ["http://*/*", "https://*/*"]}


def run(scenario: str) -> Any:
    done = subprocess.run(["node", str(HARNESS), scenario], capture_output=True, text=True, encoding="utf-8",
                          check=True, timeout=30)
    return json.loads(done.stdout)


def test_a_new_profile_starts_with_everything_off() -> None:
    """BR-42: "act as a person" is never on by itself; opening the page saves nothing and asks Chrome nothing."""
    page = run("opens-with-everything-off")
    assert page["person"] is False and page["websites"] is False
    assert page["stored"] == {} and page["permissionCalls"] == []
    assert page["state"] == "off" and "Not connected" in page["status"]
    assert page["version"] == "Running version 0.6.0."


def test_my_click_turns_act_as_a_person_on_and_off() -> None:
    """BR-42 (D-44): exactly true when on, false when off: what background.js checks before every use."""
    assert run("person-on-then-off") == {"on": True, "off": False, "person": False}


def test_when_chrome_says_no_the_switch_shows_off_and_says_why() -> None:
    """BR-42: the switch never claims access Chrome did not give."""
    page = run("websites-refused-by-chrome")
    assert page["permissionCalls"] == [["request", WEBSITES]]
    assert page["websites"] is False and "did not allow" in page["note"]


def test_turning_websites_off_takes_the_access_away() -> None:
    """BR-42: my switch works both ways."""
    page = run("websites-on-then-off")
    assert page["on"] is True and page["websites"] is False
    assert page["permissionCalls"] == [["request", WEBSITES], ["remove", WEBSITES]]


def test_saving_a_name() -> None:
    page = run("save-a-name")
    assert page["stored"] == {"name": "College"} and page["saved_shown"] is True


def test_connected_and_switched_on() -> None:
    """The page shows what is true: connected (green), my name, my switch on; the button loads the newest Kairo."""
    page = run("connected")
    assert page["state"] == "on" and page["status"] == "Connected to Kairo as “Personal”"
    assert page["name"] == "Personal" and page["person"] is True and page["reloaded"] is True
