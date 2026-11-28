"""Unit tests for agent/journal.py, the undo journal. Cases J-01 to J-06 in docs/TEST_CASES.md."""

import sqlite3
from contextlib import closing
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


def test_many_changes_from_one_approval(temporary_data_dir: Path) -> None:
    """J-05 (D-28): thousands of changes are written at once, each knows its approval, and are undone at once."""
    rows = [("delete", Path(f"a{number}.txt"), Path(f"$R{number}.txt"), "recycle_bin") for number in range(3)]
    ids = journal.record_many(rows, approval=8)
    assert [change.id for change in journal.for_approval(8)] == ids
    journal.mark_undone_many(ids[:2])
    assert [change.undone for change in journal.for_approval(8)] == [True, True, False]


def test_an_old_journal_gets_the_new_column(temporary_data_dir: Path) -> None:
    """J-06 (D-28): my real journal was made before approvals were remembered. It still opens,
    its old rows still read, and new rows remember their approval."""
    with closing(sqlite3.connect(temporary_data_dir / "journal.db")) as database, database:
        database.execute("CREATE TABLE changes (id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL, "
                         "action TEXT NOT NULL, old_path TEXT NOT NULL, new_path TEXT NOT NULL, place TEXT NOT NULL, "
                         "undone_at TEXT)")
        database.execute("INSERT INTO changes (time, action, old_path, new_path, place) "
                         "VALUES ('2026-11-26T10:00:00', 'delete', 'a.txt', '$RA.txt', 'recycle_bin')")
    assert journal.get(1).approval is None
    assert journal.get(journal.record("delete", Path("b.txt"), Path("$RB.txt"), "recycle_bin", approval=5)).approval == 5
