"""Unit tests for the file tools that change things (servers/files_logic.py): delete_files,
delete_matching, undo_delete and recent_changes. Cases F-DEL-01 to F-DEL-13 in docs/TEST_CASES.md.

Nothing real is deleted: a temporary sandbox (write_sandbox) and a fake Recycle Bin (fake_windows).
"""

import ctypes
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agent import approvals
from servers import files_logic
from servers.files_logic import FileToolError
from servers.path_safety import PathNotAllowedError


def test_delete_files_only_asks(write_sandbox: Path, fake_windows: dict) -> None:
    """F-DEL-01: the AI is told nothing was deleted, that it waits for me, and that it cannot approve."""
    result = files_logic.delete_files(["Docs/notes.txt"], request="q1")
    assert result["needs_approval"] is True and result["expires_in_minutes"] == 10
    assert "Nothing has been deleted" in result["note"] and "You cannot approve it" in result["note"]
    assert approvals.get(result["ticket"]).request == "q1"
    assert (write_sandbox / "Docs" / "notes.txt").exists()


def test_delete_reaches_where_read_reaches_never_blocked_areas(fake_windows: dict, tmp_path: Path) -> None:
    """F-DEL-02 (D-27): with my approval, delete may reach anywhere READ can look (like this temp
    folder), never a blocked area. And asking still deletes nothing."""
    elsewhere = tmp_path / "elsewhere.txt"
    elsewhere.write_text("not in the sandbox")
    ticket = files_logic.delete_files([str(elsewhere)])["ticket"]
    assert approvals.get(ticket).status == "waiting" and elsewhere.exists()
    with pytest.raises(PathNotAllowedError, match="may hold secrets"):
        files_logic.delete_files([str(Path.home() / "AppData" / "Roaming" / "notes.txt")])


def test_recent_changes_then_undo(write_sandbox: Path, fake_windows: dict) -> None:
    """F-DEL-03 and F-DEL-04: after an approved delete, the change is listed and can be put back."""
    ticket = files_logic.delete_files(["Docs/notes.txt"])["ticket"]
    approvals.approve(ticket, by="panel")
    [change] = files_logic.recent_changes()["changes"]
    notes = str(write_sandbox / "Docs" / "notes.txt")
    assert (change["action"], change["path"], change["went_to"], change["undone"]) == (
        "delete", notes, "Windows Recycle Bin", False)
    assert files_logic.undo_delete(change["change_id"])["restored"] == notes
    assert (write_sandbox / "Docs" / "notes.txt").read_text() == "hello"
    assert files_logic.recent_changes()["changes"][0]["undone"] is True


@pytest.mark.parametrize("limit", [0, 51])
def test_recent_changes_limit(limit: int) -> None:
    """F-DEL-05"""
    with pytest.raises(FileToolError, match="between 1 and 50"):
        files_logic.recent_changes(limit)


# ---------- delete_matching: many files by a rule, in ONE approval (D-28) ----------


def make_shots(folder: Path, count: int) -> list[Path]:
    """`count` screenshots, one minute apart: "Screenshot 00.png" is the oldest."""
    folder.mkdir(parents=True, exist_ok=True)
    start = time.time() - count * 60
    shots = []
    for number in range(count):
        shot = folder / f"Screenshot {number:02}.png"
        shot.write_bytes(b"x" * 10)
        os.utime(shot, (start + number * 60, start + number * 60))
        shots.append(shot)
    return shots


def test_delete_matching_keeps_the_newest(write_sandbox: Path, fake_windows: dict) -> None:
    """F-DEL-08: "delete my screenshots but keep the 10 newest" is ONE ticket for all the rest,
    and ONE Windows call when I approve."""
    shots = make_shots(write_sandbox / "Screenshots", 25)
    answer = files_logic.delete_matching("Screenshots", keep_newest=10)
    assert answer["items"] == 15 and answer["about"]["kept_count"] == 10
    assert answer["about"]["kept"][0] == "Screenshot 24.png"  # the newest is kept
    assert "keeping the 10 newest" in answer["about"]["rule"]
    paths = approvals.get(answer["ticket"]).arguments["paths"]
    assert sorted(Path(path).name for path in paths) == [shot.name for shot in shots[:15]]
    assert all(shot.exists() for shot in shots)  # asking deletes nothing
    approvals.approve(answer["ticket"], by="panel")
    assert [shot.exists() for shot in shots] == [False] * 15 + [True] * 10
    assert fake_windows["calls"] == [15]


def test_delete_matching_filters(write_sandbox: Path, fake_windows: dict) -> None:
    """F-DEL-09: name, type and age filters; subfolders only when asked."""
    folder = write_sandbox / "Downloads"
    shots = make_shots(folder, 3)
    (folder / "report.pdf").write_bytes(b"x")
    (folder / "Sub").mkdir()
    (folder / "Sub" / "Screenshot deep.png").write_bytes(b"x")
    os.utime(shots[0], (time.time() - 40 * 86400,) * 2)  # 40 days old
    assert files_logic.delete_matching("Downloads", extension="png")["items"] == 3  # not the one in Sub
    assert files_logic.delete_matching("Downloads", extension="png", include_subfolders=True)["items"] == 4
    assert files_logic.delete_matching("Downloads", older_than_days=30)["items"] == 1
    assert files_logic.delete_matching("Downloads", name_contains="REPORT")["items"] == 1


@pytest.mark.skipif(sys.platform != "win32", reason="the system mark and junctions are Windows features")
def test_delete_matching_skips_system_files_and_links(write_sandbox: Path, fake_windows: dict) -> None:
    """F-DEL-10: desktop.ini (Windows' system mark) and links are never picked; the card says what was skipped."""
    folder = write_sandbox / "Pics"
    make_shots(folder, 2)
    ini = folder / "desktop.ini"
    ini.write_text("[.ShellClassInfo]")
    ctypes.windll.kernel32.SetFileAttributesW(str(ini), stat.FILE_ATTRIBUTE_SYSTEM)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(folder / "link"), str(write_sandbox / "Docs")],
                   check=True, capture_output=True)
    answer = files_logic.delete_matching("Pics", include_subfolders=True)
    assert answer["items"] == 2
    assert answer["about"]["skipped"] == "1 Windows system file (like desktop.ini)"


@pytest.mark.parametrize(("arguments", "reason"), [
    ({"folder": "Docs", "keep_newest": 5}, "Nothing to delete: 2 files match"),
    ({"folder": "Docs", "extension": "jpg"}, "No files match"),
    ({"folder": "Docs", "keep_newest": -1}, "cannot be negative"),
    ({"folder": "Docs/notes.txt"}, "Not a folder"),
])
def test_delete_matching_refusals(write_sandbox: Path, fake_windows: dict, arguments: dict, reason: str) -> None:
    """F-DEL-11: clear reasons, and no ticket."""
    with pytest.raises(FileToolError, match=reason):
        files_logic.delete_matching(**arguments)
    assert approvals.waiting() == []


def test_delete_matching_has_a_limit(write_sandbox: Path, fake_windows: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """F-DEL-11: more matching files than one approval may hold: narrow the rule."""
    monkeypatch.setattr(approvals, "MAX_ITEMS", 1)
    with pytest.raises(FileToolError, match="more than 1 in one approval"):
        files_logic.delete_matching("Docs")


def test_the_ai_hears_a_summary_not_every_path(write_sandbox: Path, fake_windows: dict) -> None:
    """F-DEL-12: 25 files: the AI gets counts and 10 examples. Thousands of paths would flood it."""
    make_shots(write_sandbox / "Screenshots", 25)
    answer = files_logic.delete_matching("Screenshots")
    assert answer["items"] == 25 and answer["total_bytes"] == 250
    assert len(answer["examples"]) == 10 and "plan" not in answer


def test_undo_a_whole_approval(write_sandbox: Path, fake_windows: dict) -> None:
    """F-DEL-13: "undo that" after a big delete: everything from that approval comes back."""
    shots = make_shots(write_sandbox / "Screenshots", 12)
    ticket = files_logic.delete_matching("Screenshots", keep_newest=2)["ticket"]
    approvals.approve(ticket, by="panel")
    assert files_logic.undo_delete(approval=ticket) == {"approval": ticket, "restored_count": 10, "failed": []}
    assert all(shot.exists() for shot in shots)
    with pytest.raises(FileToolError, match="not both"):
        files_logic.undo_delete(change_id=1, approval=ticket)
