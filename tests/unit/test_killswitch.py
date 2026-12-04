"""Unit tests for agent/killswitch.py and the places that obey it (D-31). Cases K-01 to K-10, K-14 to K-16.

Every test has its own temporary data folder (tests/conftest.py), so the stop file of one test
never stops another test, and the real Kairo is never stopped.
"""

import os
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from agent import approvals, killswitch, trash
from agent.approvals import ApprovalError
from config import ALLOWED_ROOTS, PROJECT_ROOT
from servers import tool_runner
from servers.path_safety import PathNotAllowedError, check_path


def ok_tool() -> dict:
    """A harmless tool for the runner tests."""
    return {"type": "file", "path": "a.txt"}


def ask_to_delete(*paths: str) -> approvals.Ticket:
    return approvals.create("delete", {"paths": list(paths)})


# ---------- The switch itself ----------


def test_stop_latches_and_another_process_sees_it(temporary_data_dir: Path) -> None:
    """K-01: stopped, with who and when, and a brand-new Python process sees it too."""
    killswitch.stop("panel")
    current = killswitch.state()
    assert (current.stopped, current.by) == (True, "panel")
    assert killswitch.stop_file().parent == temporary_data_dir
    seen = subprocess.run([sys.executable, "-c", "from agent import killswitch; print(killswitch.is_stopped())"],
                          cwd=PROJECT_ROOT, capture_output=True, text=True, check=True,
                          env={**os.environ, "KAIRO_DATA_DIR": str(temporary_data_dir)})
    assert seen.stdout.strip() == "True"


def test_pressing_twice_keeps_the_first_stop() -> None:
    first = killswitch.stop("hotkey")
    assert killswitch.stop("panel") == first


def test_resume_and_resume_twice() -> None:
    """K-02: running again; the time of the latest stop is still remembered."""
    stopped = killswitch.stop("panel")
    killswitch.resume("terminal")
    killswitch.resume("terminal")
    current = killswitch.state()
    assert current.stopped is False
    assert current.last_stop == stopped.last_stop


def test_never_stopped_means_running() -> None:
    assert killswitch.state() == killswitch.State(stopped=False)
    assert killswitch.stopped_since(datetime(2020, 1, 1)) is False


# ---------- Another part of Kairo reading the switch at the same moment (K-14 to K-16) ----------


def test_stop_works_while_another_part_of_kairo_reads_the_switch() -> None:
    """K-14: found by the CI rehearsal (D-49). On Windows a file that is open cannot be replaced, so Stop
    failed with "Access is denied" if the wake listener was reading stop.json at that moment."""
    killswitch.stop("panel")
    killswitch.resume("panel")  # stop.json exists now, like on a laptop that was stopped once
    reader = killswitch.stop_file().open(encoding="utf-8")
    threading.Timer(0.2, reader.close).start()
    try:
        killswitch.stop("hotkey")
    finally:
        reader.close()
    assert killswitch.state().stopped is True


def test_a_read_during_a_replace_tries_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """K-15: a file in the middle of being replaced cannot be opened for a moment."""
    killswitch.stop("panel")
    real_read = Path.read_text
    failures = [PermissionError(13, "Access is denied")]

    def read_text(path: Path, *arguments: object, **options: object) -> str:
        if path == killswitch.stop_file() and failures:
            raise failures.pop()
        return real_read(path, *arguments, **options)

    monkeypatch.setattr(Path, "read_text", read_text)
    assert killswitch.state().stopped is True and failures == []


def test_a_switch_that_stays_locked_is_never_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    """K-16: after the retry time the error is raised, so the press is never silently lost."""
    monkeypatch.setattr(killswitch, "RETRY_SECONDS", 0.05)
    killswitch.stop("panel")
    killswitch.resume("panel")
    with killswitch.stop_file().open(encoding="utf-8"), pytest.raises(PermissionError):
        killswitch.stop("hotkey")


@pytest.mark.parametrize("by", ["ai", "model", "file", ""])
def test_only_kairos_own_windows_can_press_it(by: str) -> None:
    """K-03"""
    with pytest.raises(killswitch.KillSwitchError, match="Only Kairo's own windows"):
        killswitch.stop(by)
    with pytest.raises(killswitch.KillSwitchError):
        killswitch.resume(by)


def test_work_from_before_a_stop_stays_stopped_after_resume() -> None:
    """The one rule: something that began before the latest stop may not go on, even after Resume."""
    began = datetime.now()
    killswitch.stop("panel")
    killswitch.resume("panel")
    assert killswitch.stopped_since(began) is True
    assert killswitch.stopped_since(datetime.now()) is False


def test_the_message_says_who_and_how_to_go_on() -> None:
    killswitch.stop("hotkey")
    text = killswitch.message()
    assert "Ctrl+Alt+K" in text and "Nothing was done" in text and "Resume" in text


# ---------- Tools refuse (K-04) ----------


def test_every_tool_refuses_while_stopped(temporary_activity_log: Path) -> None:
    """K-04: the shared runner refuses before the tool runs, and logs "stopped"."""
    killswitch.stop("panel")
    with pytest.raises(ToolError, match="Kairo is stopped"):
        tool_runner.run_tool("kairo-files", ok_tool, "READ", lambda result: "ok")
    assert '"status": "stopped"' in temporary_activity_log.read_text(encoding="utf-8")


def test_a_server_from_before_the_stop_refuses_after_resume(monkeypatch: pytest.MonkeyPatch) -> None:
    """An old server belongs to a stopped question; a server started after Resume works."""
    monkeypatch.setattr(tool_runner, "STARTED", datetime.now())
    killswitch.stop("panel")
    killswitch.resume("panel")
    with pytest.raises(ToolError, match="stopped by the kill switch"):
        tool_runner.run_tool("kairo-files", ok_tool, "READ", lambda result: "ok")
    monkeypatch.setattr(tool_runner, "STARTED", datetime.now())  # a new question = a new server
    assert tool_runner.run_tool("kairo-files", ok_tool, "READ", lambda result: "ok") == ok_tool()


# ---------- Approvals (K-07, K-08) ----------


def test_stop_cancels_waiting_approvals(write_sandbox: Path, fake_windows: dict) -> None:
    """K-07: both cards are cancelled, and stay cancelled after Resume."""
    first, second = ask_to_delete("Docs/notes.txt"), ask_to_delete("Docs/plan.txt")
    killswitch.stop("hotkey")
    killswitch.resume("panel")
    assert approvals.waiting() == []
    assert [approvals.get(ticket.id).status for ticket in (first, second)] == ["stopped", "stopped"]
    with pytest.raises(ApprovalError, match="cancelled by the kill switch"):
        approvals.approve(first.id, by="panel")
    assert (write_sandbox / "Docs" / "notes.txt").exists()
    assert approvals.status_text(approvals.get(first.id)) == "Cancelled by the kill switch, so nothing was changed."


def test_no_approving_and_no_new_cards_while_stopped(write_sandbox: Path, fake_windows: dict) -> None:
    """K-08"""
    ticket = ask_to_delete("Docs/notes.txt")
    killswitch.stop("panel")
    with pytest.raises(ApprovalError, match="Kairo is stopped"):
        approvals.approve(ticket.id, by="panel")
    with pytest.raises(ApprovalError, match="Kairo is stopped"):
        ask_to_delete("Docs/plan.txt")
    assert (write_sandbox / "Docs" / "notes.txt").exists()


# ---------- A big approved job (K-09) ----------


def test_a_big_delete_stops_between_groups(write_sandbox: Path, fake_windows: dict,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """K-09: groups of 5; the switch is pressed after the first group. The other 7 are never touched."""
    for number in range(12):
        (write_sandbox / f"shot{number:02}.png").write_bytes(b"x")
    monkeypatch.setattr(trash, "RECYCLE_GROUP", 5)
    real_group = trash._recycle_group

    def group_then_press(*arguments: object) -> list:
        moved = real_group(*arguments)
        killswitch.stop("hotkey")
        return moved

    monkeypatch.setattr(trash, "_recycle_group", group_then_press)
    result = trash.delete_many([f"shot{number:02}.png" for number in range(12)])
    assert len(result["done"]) == 5
    assert len(result["failed"]) == 7
    assert all("kill switch" in item["error"] for item in result["failed"])
    assert sorted(path.name for path in write_sandbox.glob("shot*.png")) == [f"shot{n:02}.png" for n in range(5, 12)]


# ---------- Out of the AI's reach (K-10) ----------


def test_the_real_stop_file_is_where_no_tool_can_go(monkeypatch: pytest.MonkeyPatch) -> None:
    """K-10: in real use the stop file is in AppData, a blocked area (nothing is written here)."""
    monkeypatch.delenv("KAIRO_DATA_DIR")
    with pytest.raises(PathNotAllowedError, match="may hold secrets"):
        check_path(str(killswitch.stop_file()), ALLOWED_ROOTS)


def test_an_unexpected_crash_is_logged_with_a_reason(temporary_activity_log: Path) -> None:
    """A bug inside a tool (not an expected error) still writes its log line, and the AI gets the reason."""
    def broken_tool() -> dict:
        raise KeyError("speakers")

    with pytest.raises(ToolError, match=r"unexpected problem \(KeyError: 'speakers'\)"):
        tool_runner.run_tool("kairo-desktop", broken_tool, "WRITE", lambda result: "ok")
    assert "unexpected problem" in temporary_activity_log.read_text(encoding="utf-8")
