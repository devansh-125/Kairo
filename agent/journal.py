"""Kairo's undo journal: one row for every change Kairo makes, so it can be undone (D-24).

Layer 3 (safety). A small SQLite database at %LOCALAPPDATA%\\Kairo\\journal.db:
outside the kairo folder (never pushed to GitHub) and inside AppData, which Kairo's
tools can never open, so Kairo cannot edit or erase its own history. I can read it.
Tests set KAIRO_DATA_DIR to a temporary folder, so they never touch the real journal.
Tests: J-01 to J-04 in TEST_CASES.md.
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
    action    TEXT NOT NULL,   -- "delete" (later also "move", "rename", "create_folder")
    old_path  TEXT NOT NULL,   -- where the file was
    new_path  TEXT NOT NULL,   -- where it went (inside the Recycle Bin, or Kairo's trash)
    place     TEXT NOT NULL,   -- "recycle_bin" or "kairo_trash"
    undone_at TEXT             -- when it was undone (empty = not undone)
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


def data_dir() -> Path:
    """Kairo's data folder. KAIRO_DATA_DIR replaces it in tests."""
    return Path(os.environ.get("KAIRO_DATA_DIR") or DATA_DIR)


def journal_file() -> Path:
    return data_dir() / "journal.db"


def record(action: str, old_path: Path, new_path: Path, place: str, now: datetime | None = None) -> int:
    """Write one change. Returns its id (the number used to undo it)."""
    when = (now or datetime.now()).isoformat(timespec="seconds")
    with closing(_connect()) as database, database:
        cursor = database.execute(
            "INSERT INTO changes (time, action, old_path, new_path, place) VALUES (?, ?, ?, ?, ?)",
            (when, action, str(old_path), str(new_path), place))
        return int(cursor.lastrowid or 0)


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


def mark_undone(change_id: int, now: datetime | None = None) -> None:
    when = (now or datetime.now()).isoformat(timespec="seconds")
    with closing(_connect()) as database, database:
        database.execute("UPDATE changes SET undone_at = ? WHERE id = ?", (when, change_id))


def _connect() -> sqlite3.Connection:
    """Open the journal, creating the folder and the table the first time."""
    journal_file().parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(journal_file())
    database.row_factory = sqlite3.Row
    database.execute(SCHEMA)
    return database


def _to_change(row: sqlite3.Row) -> Change:
    return Change(id=row["id"], time=datetime.fromisoformat(row["time"]), action=row["action"],
                  old_path=Path(row["old_path"]), new_path=Path(row["new_path"]), place=row["place"],
                  undone=row["undone_at"] is not None)
