"""Kairo's undo journal: one row for every change Kairo makes, so it can be undone (D-24).

Layer 3 (safety). A small SQLite database at %LOCALAPPDATA%\\Kairo\\journal.db:
outside the kairo folder (never pushed to GitHub) and inside AppData, which Kairo's
tools can never open, so Kairo cannot edit or erase its own history. I can read it.
Each row also remembers the approval that made it, so one undo can put back everything
one approval did (D-28), and the question that made it without asking, for the bulk limit (D-32).
Tests set KAIRO_DATA_DIR to a temporary folder, so they never touch the real journal.
Tests: J-01 to J-06 in TEST_CASES.md.
"""

import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from config import DATA_DIR

SCHEMA = """
CREATE TABLE IF NOT EXISTS changes (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    time      TEXT NOT NULL,   -- when, local time like 2026-11-26T14:30:05
    action    TEXT NOT NULL,   -- "delete", "move", "rename" or "create_folder"
    old_path  TEXT NOT NULL,   -- where the file was (for a new folder: the folder)
    new_path  TEXT NOT NULL,   -- where it went (the Recycle Bin, Kairo's trash, or its new place)
    place     TEXT NOT NULL,   -- "recycle_bin", "kairo_trash", "moved" or "created"
    undone_at TEXT,            -- when it was undone (empty = not undone)
    approval  INTEGER,         -- the approval ticket that made this change (D-28)
    request   TEXT             -- the question that made it WITHOUT asking (D-32; no bulk limit since D-64)
)
"""


@dataclass
class Change:
    """One row of the journal."""

    id: int
    time: datetime
    action: str
    old_path: Path
    new_path: Path
    place: str
    undone: bool
    approval: int | None = None


def data_dir() -> Path:
    """Kairo's data folder. KAIRO_DATA_DIR replaces it in tests."""
    return Path(os.environ.get("KAIRO_DATA_DIR") or DATA_DIR)


def journal_file() -> Path:
    return data_dir() / "journal.db"


def record(action: str, old_path: Path, new_path: Path, place: str, now: datetime | None = None,
           approval: int | None = None, request: str | None = None) -> int:
    """Write one change. Returns its id (the number used to undo it)."""
    return record_many([(action, old_path, new_path, place)], now, approval, request)[0]


def record_many(rows: list[tuple[str, Path, Path, str]], now: datetime | None = None,
                approval: int | None = None, request: str | None = None) -> list[int]:
    """Write many changes in ONE transaction (thousands take a moment, not minutes). Returns their ids."""
    when = (now or datetime.now()).isoformat(timespec="seconds")
    with closing(_connect()) as database, database:
        return [int(database.execute(
            "INSERT INTO changes (time, action, old_path, new_path, place, approval, request) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (when, action, str(old_path), str(new_path), place, approval, request)).lastrowid or 0)
            for action, old_path, new_path, place in rows]


def count_for_request(request: str) -> int:
    """How many changes one question made WITHOUT asking me (D-32; shown, no longer limited since D-64)."""
    with closing(_connect()) as database:
        row = database.execute("SELECT COUNT(*) FROM changes WHERE request = ? AND approval IS NULL",
                               (request,)).fetchone()
    return int(row[0])


def get(change_id: int) -> Change | None:
    with closing(_connect()) as database:
        row = database.execute("SELECT * FROM changes WHERE id = ?", (change_id,)).fetchone()
    return _to_change(row) if row else None


def latest(limit: int = 10, include_undone: bool = False) -> list[Change]:
    """The newest changes first."""
    where = "" if include_undone else "WHERE undone_at IS NULL"
    with closing(_connect()) as database:
        rows = database.execute(f"SELECT * FROM changes {where} ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_to_change(row) for row in rows]


def for_approval(approval: int) -> list[Change]:
    """Every change one approval made, oldest first."""
    with closing(_connect()) as database:
        rows = database.execute("SELECT * FROM changes WHERE approval = ? ORDER BY id", (approval,)).fetchall()
    return [_to_change(row) for row in rows]


def mark_undone(change_id: int, now: datetime | None = None) -> None:
    mark_undone_many([change_id], now)


def mark_undone_many(change_ids: list[int], now: datetime | None = None) -> None:
    when = (now or datetime.now()).isoformat(timespec="seconds")
    with closing(_connect()) as database, database:
        database.executemany("UPDATE changes SET undone_at = ? WHERE id = ?", [(when, number) for number in change_ids])


def _connect() -> sqlite3.Connection:
    """Open the journal, creating the folder and the table the first time."""
    journal_file().parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(journal_file())
    database.row_factory = sqlite3.Row
    database.execute(SCHEMA)
    columns = {row["name"] for row in database.execute("PRAGMA table_info(changes)")}
    if "approval" not in columns:  # a journal made before D-28 gets the new column
        database.execute("ALTER TABLE changes ADD COLUMN approval INTEGER")
    if "request" not in columns:  # and one made before D-32 gets this one
        database.execute("ALTER TABLE changes ADD COLUMN request TEXT")
    return database


def _to_change(row: sqlite3.Row) -> Change:
    return Change(id=row["id"], time=datetime.fromisoformat(row["time"]), action=row["action"],
                  old_path=Path(row["old_path"]), new_path=Path(row["new_path"]), place=row["place"],
                  undone=row["undone_at"] is not None, approval=row["approval"])
