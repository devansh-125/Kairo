"""Unit tests for agent/countdown.py: sending waits a few seconds, and only my "no" stops it (D-64).

Cases CD-01 to CD-08 in docs/TEST_CASES.md. The countdowns file lives in the temporary data folder
(tests/conftest.py), never in the real %LOCALAPPDATA%\\Kairo.
"""

import json
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta

import pytest

from agent import countdown, killswitch
from agent.activity_log import log_file
from agent.countdown import CountdownStopped


def wait_in_background(what: str = "Click “Send” on whatsapp.com", detail: str = "hi rahul",
                       seconds: float = 2.0) -> tuple[threading.Thread, list[bool | Exception]]:
    """Start a countdown the way a tool does, in another thread; its answer lands in the list."""
    answers: list[bool | Exception] = []

    def run() -> None:
        try:
            answers.append(countdown.wait(what, detail=detail, seconds=seconds))
        except CountdownStopped as error:
            answers.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    give_up = time.monotonic() + 2
    while not countdown.active() and time.monotonic() < give_up:
        time.sleep(0.01)
    return thread, answers


def countdown_lines() -> list[dict]:
    lines = [json.loads(line) for line in log_file().read_text(encoding="utf-8").splitlines()]
    return [line for line in lines if line["event"] == "countdown"]


def test_nobody_says_no_so_it_goes() -> None:
    """CD-01: after the seconds it says go; the text is wiped and never logged."""
    assert countdown.wait("Press Enter in Notepad", detail="secret plans", seconds=0.2) is True
    assert countdown.active() == []
    assert [line["status"] for line in countdown_lines()] == ["started", "went"]
    assert "secret plans" not in log_file().read_text(encoding="utf-8")
    with closing(countdown._connect()) as database:
        assert tuple(database.execute("SELECT detail, status FROM countdowns").fetchone()) == ("", "went")


def test_while_it_counts_the_panel_sees_what_and_the_text() -> None:
    """CD-02: what Kairo's window shows: what will happen, the text, and the seconds left."""
    thread, _answers = wait_in_background(seconds=1.0)
    [waiting] = countdown.active()
    assert (waiting.what, waiting.detail) == ("Click “Send” on whatsapp.com", "hi rahul")
    assert 0 < waiting.seconds_left() <= 1.0
    thread.join()


def test_my_cancel_stops_it() -> None:
    """CD-03: my Cancel click (or a spoken no) from Kairo's window: nothing is sent."""
    thread, answers = wait_in_background()
    assert countdown.cancel("panel") == 1
    thread.join(timeout=2)
    assert answers == [False] and countdown.active() == []
    assert countdown_lines()[-1]["status"] == "cancelled"


def test_the_kill_switch_stops_it_and_the_tool() -> None:
    """CD-04: Stop during the countdown raises, so the whole tool ends; before it, nothing even starts."""
    thread, answers = wait_in_background()
    killswitch.stop("hotkey")
    thread.join(timeout=2)
    assert isinstance(answers[0], CountdownStopped) and "kill switch" in str(answers[0])
    with pytest.raises(CountdownStopped):
        countdown.wait("Press Enter in Notepad", seconds=0)


def test_only_kairos_own_windows_can_cancel() -> None:
    """CD-05: never the AI, never a tool."""
    with pytest.raises(ValueError, match="Only Kairo's own windows"):
        countdown.cancel("ai")


def test_cancel_one_leaves_the_other() -> None:
    """CD-06"""
    first, first_answers = wait_in_background(what="Click “Send” on a.com")
    second, second_answers = wait_in_background(what="Click “Post” on b.com")
    give_up = time.monotonic() + 2
    while len(countdown.active()) < 2 and time.monotonic() < give_up:  # the second one may start a moment later
        time.sleep(0.01)
    one, _other = countdown.active()
    assert countdown.cancel("voice", one.id) == 1
    first.join(timeout=3)
    second.join(timeout=3)
    assert first_answers == [False] and second_answers == [True]


def test_a_cancel_in_the_last_moment_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """CD-07: a "no" that lands just as the time runs out is still a no."""
    real_start = countdown._start

    def start_then_cancel(*args: object) -> int:
        number = real_start(*args)  # type: ignore[arg-type]
        countdown.cancel("panel")
        return number

    monkeypatch.setattr(countdown, "_start", start_then_cancel)
    monkeypatch.setattr(countdown, "_status", lambda number: "counting")  # the check just missed it
    assert countdown.wait("Press Enter in Notepad", seconds=0) is False


def test_a_row_left_by_a_crashed_tool_is_not_shown() -> None:
    """CD-08: a countdown whose tool died never stays on screen."""
    long_ago = datetime.now() - timedelta(minutes=5)
    countdown._start("Click “Send” on x.com", "", long_ago, 3)
    assert countdown.active() == []
