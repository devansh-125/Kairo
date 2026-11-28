"""Unit tests for agent/activity_log.py. Cases L-01 to L-05 in docs/TEST_CASES.md."""

import json
from pathlib import Path

import pytest

from agent import activity_log
from agent.activity_log import DEFAULT_LOG_FILE, log_event
from servers.path_safety import PathNotAllowedError, check_path


def read_log(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_one_line_per_event(temporary_activity_log: Path) -> None:
    """L-01: each event is one JSON line with a time and the given fields."""
    log_event("tool", tool="list_folder", status="ok", ms=12)
    log_event("question", text="find my resume")
    first, second = read_log(temporary_activity_log)
    assert first["event"] == "tool" and first["tool"] == "list_folder" and first["ms"] == 12
    assert "time" in first
    assert second == {"time": second["time"], "event": "question", "text": "find my resume"}


def test_long_text_is_cut(temporary_activity_log: Path) -> None:
    """L-02: one line stays small, even for a very long question or path."""
    log_event("question", text="x" * 5000, args={"folder": "y" * 5000})
    line = read_log(temporary_activity_log)[0]
    assert len(line["text"]) == 203 and line["text"].endswith("...")
    assert len(line["args"]["folder"]) == 203


def test_numbers_and_none_are_kept(temporary_activity_log: Path) -> None:
    log_event("tool", args={"limit": 50, "modified_within_days": None, "flag": True})
    assert read_log(temporary_activity_log)[0]["args"] == {"limit": 50, "modified_within_days": None, "flag": True}


def test_long_lists_keep_their_first_items(temporary_activity_log: Path) -> None:
    """L-08 (D-25): delete_files can name 100 paths; the log keeps the first 10 and says how many more."""
    log_event("tool", args={"paths": [f"file{number}.txt" for number in range(25)]})
    paths = read_log(temporary_activity_log)[0]["args"]["paths"]
    assert paths[:2] == ["file0.txt", "file1.txt"]
    assert len(paths) == 11 and paths[-1] == "... 15 more"


def test_big_log_starts_a_new_file(temporary_activity_log: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """L-03: a log over the size limit is renamed to activity.old.jsonl."""
    monkeypatch.setattr(activity_log, "MAX_LOG_BYTES", 100)
    for number in range(5):
        log_event("question", text=f"question number {number}")
    assert temporary_activity_log.with_name("activity.old.jsonl").exists()
    assert len(read_log(temporary_activity_log)) < 5


def test_a_broken_log_never_crashes_a_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """L-04: if the log cannot be written (here: the path is a folder), the tool still works."""
    monkeypatch.setenv("KAIRO_LOG_FILE", str(tmp_path))
    log_event("tool", tool="list_folder")  # must not raise


def test_kairo_cannot_touch_its_own_log() -> None:
    """L-05: the real log is in the protected zone, so Kairo's tools can never read or erase it."""
    with pytest.raises(PathNotAllowedError, match="part of Kairo itself"):
        check_path(str(DEFAULT_LOG_FILE))
