"""Unit tests for the dashboard's plain functions (no window opens). Cases D-01 to D-06."""

import json
from datetime import date, datetime
from pathlib import Path

from config import SANDBOX
from interfaces.dashboard import (
    LogReader,
    access_lines,
    describe_event,
    parse_lines,
    status_line,
    today_counts,
)

NOW = datetime(2026, 11, 24, 15, 0, 0)


def event(kind: str, time: str = "2026-11-24T14:59:50", **fields) -> dict:
    return {"time": time, "event": kind, **fields}


def test_wake_word_rows_never_show_words() -> None:
    """WK-07: the Activity tab says when and how Kairo woke up, never what anyone said."""
    woke = describe_event(event("wake", action="woke", seconds=1.4, check_ms=183))
    assert woke == ("14:59:50", "👂 wake word", "", "heard “Wake up Kairo”, checked in 183 ms")
    ready = describe_event(event("wake", action="ready", mic="Microphone Array", model="small.en", device="GPU"))
    assert ready[3] == "listening on Microphone Array (small.en on the GPU)"
    off = describe_event(event("wake", status="error", action="off", reason="no built-in microphone"))
    assert off[2:] == ("! error", "no built-in microphone")
    assert describe_event(event("wake", action="switched", on=False))[3] == "turned off by you"


def write_lines(path: Path, *events: dict, end: str = "\n") -> None:
    with path.open("a", encoding="utf-8") as file:
        file.write("".join(json.dumps(item) + end for item in events))


# ---------- Reading the log ----------


def test_reader_returns_only_new_lines(tmp_path: Path) -> None:
    """D-01: each read gives only what was written since the last read."""
    log = tmp_path / "activity.jsonl"
    reader = LogReader(log)
    assert reader.read_new() == []  # no log yet: no crash
    write_lines(log, event("question", text="one"))
    assert [item["text"] for item in reader.read_new()] == ["one"]
    write_lines(log, event("question", text="two"))
    assert [item["text"] for item in reader.read_new()] == ["two"]
    assert reader.read_new() == []


def test_half_written_line_waits(tmp_path: Path) -> None:
    """D-02: a line still being written is read later, not lost or broken."""
    log = tmp_path / "activity.jsonl"
    log.write_text('{"time": "2026-11-24T14:00:00", "event": "quest', encoding="utf-8")
    reader = LogReader(log)
    assert reader.read_new() == []
    with log.open("a", encoding="utf-8") as file:
        file.write('ion", "text": "hi"}\n')
    assert reader.read_new()[0]["text"] == "hi"


def test_reader_starts_over_after_rotation(tmp_path: Path) -> None:
    log = tmp_path / "activity.jsonl"
    reader = LogReader(log)
    write_lines(log, event("question", text="old " * 20))
    reader.read_new()
    log.write_text(json.dumps(event("question", text="new")) + "\n", encoding="utf-8")  # smaller new log
    assert reader.read_new()[0]["text"] == "new"


def test_broken_lines_are_skipped() -> None:
    text = 'not json\n{"time": "2026-11-24T14:00:00", "event": "tool"}\n{"no_event": 1}\n'
    assert len(parse_lines(text)) == 1


# ---------- What the window shows ----------


def test_status_idle_when_nothing_happened() -> None:
    """D-03"""
    assert status_line([], NOW) == ("No activity yet", False)


def test_status_busy_while_question_has_no_answer() -> None:
    """D-04: shows the question and the newest tool step."""
    events = [event("question", text="find my resume"), event("tool", tool="search_files")]
    text, busy = status_line(events, NOW)
    assert busy is True
    assert 'Working on: "find my resume"' in text and "search_files" in text


def test_status_idle_after_answer() -> None:
    events = [event("question", text="hi"), event("answer", time="2026-11-24T14:59:58", status="ok")]
    assert status_line(events, NOW) == ("Last activity 14:59:58", False)


def test_old_unanswered_question_is_not_busy() -> None:
    """If Kairo was closed mid-question, the dashboard does not say 'working' forever."""
    events = [event("question", time="2026-11-24T10:00:00", text="hi")]
    assert status_line(events, NOW)[1] is False


def test_rows_for_each_kind_of_event() -> None:
    """D-05"""
    assert describe_event(event("question", text="hi")) == ("14:59:50", "You asked", "", "hi")
    assert describe_event(event("answer", status="ok", seconds=8.2)) == (
        "14:59:50", "Kairo", "✓ ok", "answered in 8.2 s")
    tool_row = describe_event(event("tool", tool="search_files", status="ok", summary="4106 found",
                                    args={"folder": r"C:\Pics", "name_contains": "screenshot", "extension": ""}))
    assert tool_row == ("14:59:50", "search_files", "✓ ok", r"C:\Pics  (name: screenshot)  →  4106 found")
    refused = describe_event(event("tool", tool="list_folder", status="refused", summary="Refused",
                                   args={"folder": str(Path.home() / ".aws")}))
    assert refused[2] == "✗ refused" and refused[3].startswith("~\\.aws")  # home folder shown as ~


def test_voice_rows_show_numbers_for_tuning_the_call() -> None:
    """V-29: one row per call turn, so a missed interruption can be explained with real numbers."""
    row = describe_event(event("voice", result="heard", kairo_talked=True, interrupted=True,
                               loudest_while_kairo_talked=0.084, bar=0.02))
    assert row == ("14:59:50", "🎤 voice", "", "you interrupted Kairo · heard you  (mic 0.084, needed 0.02)")
    assert describe_event(event("voice", result="echo"))[3] == "ignored Kairo's own voice"


def test_approval_rows_say_what_happened_and_who_decided() -> None:
    """D-07 (D-25): asking shows "waiting"; my decision shows the outcome and where I decided."""
    asked = describe_event(event("tool", tool="delete_files", status="waiting", args={"paths": ["a.txt", "b.txt"]},
                                 summary="waiting for your approval (ticket 3, 2 items)"))
    assert asked[1:] == ("delete_files", "⏳ waiting", "a.txt  (+1 more)  →  waiting for your approval (ticket 3, 2 items)")
    done = describe_event(event("approval", ticket=3, status="done", by="panel",
                                summary="Approved and done. a.txt and b.txt went to the Recycle Bin (undo numbers 1, 2)."))
    assert done[1:] == ("approval 3", "✓ done",
                        "Approved and done. a.txt and b.txt went to the Recycle Bin (undo numbers 1, 2).  (by panel)")
    expired = describe_event(event("approval", ticket=4, status="expired", by=None, summary="Not decided..."))
    assert expired[1:] == ("approval 4", "⌛ expired", "Not decided...")


def test_plan_and_retry_rows_of_the_own_loop() -> None:
    """PL-16 (D-58): how many steps and what I said, never the steps' words; a retry is visible."""
    waiting = describe_event(event("loop_plan", status="waiting", steps=3))
    assert waiting[1:] == ("🧠 own loop", "⏳ waiting", "plan of 3 steps: waits for your ok")
    assert describe_event(event("loop_plan", status="ok", steps=3))[2:] == ("", "plan of 3 steps: you said ok")
    assert describe_event(event("loop_plan", status="change", steps=2))[3] == "plan of 2 steps: you asked for a change"
    retry = describe_event(event("loop_retry", reason="Ollama answered with an error (500): ..."))
    assert retry[1:] == ("🧠 own loop", "", "Ollama had a problem: asked once more")
    nudge = describe_event(event("loop_nudge", step=3))  # D-60
    assert nudge[1:] == ("🧠 own loop", "", "the model stopped too early: told once to finish")


def test_panel_error_rows_say_what_and_where() -> None:
    """A-08: an error inside the panel gets its own row, never just a blank 'panel_error'."""
    row = describe_event(event("panel_error", status="error", error="KeyError: 'move'", where="approval card 15"))
    assert row[1:] == ("⚠ panel", "! error", "KeyError: 'move'  (approval card 15)")


def test_today_counts() -> None:
    events = [
        event("question"), event("tool", status="ok"), event("tool", status="refused"),
        event("tool", time="2026-11-23T10:00:00", status="ok"),  # yesterday: not counted
    ]
    assert today_counts(events, date(2026, 11, 24)) == "Today:  1 questions   ·   2 tool calls   ·   1 refused"


def test_access_comes_from_config() -> None:
    """D-06: the dashboard shows the real settings (and has no way to change them)."""
    lines = dict(access_lines())
    assert lines["Can look in"] == "C:\\   D:\\"
    assert lines["Can delete"] == "C:\\   D:\\   (only after your OK)"  # D-27
    # D-26: inside my home folder a path is written with "~". Kairo may live anywhere: on my Desktop,
    # in a fresh copy, or outside any home folder on GitHub's computer, where it is shown in full (D-49).
    try:
        sandbox = "~\\" + str(SANDBOX.relative_to(Path.home()))
    except ValueError:
        sandbox = str(SANDBOX)
    assert lines["Can change"] == f"{sandbox}   ~\\Desktop   (without asking)"
    assert "secrets" in lines["Always blocked"]
