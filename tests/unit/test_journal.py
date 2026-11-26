"""Unit tests for agent/journal.py, the undo journal. Cases J-01 to J-04 in docs/TEST_CASES.md."""

from datetime import datetime
from pathlib import Path

from agent import journal


def test_record_and_read_back(temporary_data_dir: Path) -> None:
    """J-01: one change, stored in Kairo's data folder (a temporary one in tests)."""
    change_id = journal.record("delete", Path(r"C:\sandbox\a.txt"), Path(r"C:\$Recycle.Bin\x\$RAB12.txt"),
                               "recycle_bin", now=datetime(2026, 11, 26, 14, 30, 5))
    change = journal.get(change_id)
    assert change is not None
    assert (change.action, change.old_path, change.place, change.undone) == (
        "delete", Path(r"C:\sandbox\a.txt"), "recycle_bin", False)
    assert change.time == datetime(2026, 11, 26, 14, 30, 5)
    assert journal.journal_file() == temporary_data_dir / "journal.db"


def test_newest_first(temporary_data_dir: Path) -> None:
    """J-02"""
    first = journal.record("delete", Path("a"), Path("x"), "kairo_trash")
    second = journal.record("delete", Path("b"), Path("y"), "kairo_trash")
    assert [change.id for change in journal.latest()] == [second, first]


def test_undone_changes_are_hidden_unless_asked(temporary_data_dir: Path) -> None:
    """J-03"""
    change_id = journal.record("delete", Path("a"), Path("x"), "kairo_trash")
    journal.mark_undone(change_id)
    assert journal.latest() == []
    assert journal.latest(include_undone=True)[0].undone is True


def test_journal_is_outside_the_kairo_folder_by_default(monkeypatch) -> None:
    """J-04 (D-24): the real journal lives in AppData: never pushed to GitHub, and blocked for Kairo's tools."""
    from config import DATA_DIR, PROJECT_ROOT
    from servers.path_safety import blocked_reason

    monkeypatch.delenv("KAIRO_DATA_DIR")
    assert journal.journal_file() == DATA_DIR / "journal.db"
    assert not DATA_DIR.is_relative_to(PROJECT_ROOT)
    assert blocked_reason(DATA_DIR / "journal.db") is not None
