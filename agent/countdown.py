"""Countdowns (D-64): sending waits a few seconds on my screen, then goes, unless I cancel it. Like Skydive.

Layer 3 (safety). A click that sends, posts or submits, and Enter in a chat box or in another app, get no
approval card any more. Instead the tool itself pauses:
1. wait() writes one row "counting" to %LOCALAPPDATA%\\Kairo\\countdowns.db (what will happen, and the text).
2. Kairo's window sees it at once: "Sending in 3..." with a Cancel button, and in a call Kairo says
   "Sending. Say no to stop."
3. My Cancel click or a spoken "no" (cancel(), from the panel only): wait() says no, nothing is sent.
   The kill switch: wait() raises CountdownStopped, so the whole tool stops. Otherwise, after
   COUNTDOWN_SECONDS, wait() says go.
It is not an approval: nobody says yes, and no MCP tool can cancel or hurry a countdown. The text shown is
wiped from the file as soon as the countdown ends, and it is never logged.
Tests: CD-01 to CD-08 in TEST_CASES.md.
"""

import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from agent import journal, killswitch
from agent.activity_log import log_event
from config import COUNTDOWN_SECONDS

CHECK_SECONDS = 0.1          # how often wait() looks for my Cancel
LEFT_OVER_SECONDS = 10       # a row still "counting" this long after its end belongs to a crashed tool: ignored
MAX_DETAIL = 300             # characters of the text shown on the banner
CANCELLERS = ("panel", "voice", "terminal")  # Kairo's own windows. Never the AI, never an MCP tool.

CANCELLED_NOTE = ("The user cancelled this during the countdown, so nothing was sent. Do not try again unless they "
                  "ask; tell them in a few words that it was not sent.")

SCHEMA = """
CREATE TABLE IF NOT EXISTS countdowns (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    started  TEXT NOT NULL,
    ends     TEXT NOT NULL,
    what     TEXT NOT NULL,     -- "Click “Send” on web.whatsapp.com": never the typed text
    detail   TEXT NOT NULL,     -- the text that will be sent, for the banner; wiped when it ends
    status   TEXT NOT NULL,     -- counting, went, cancelled, stopped
    by       TEXT               -- who cancelled: panel, voice or terminal
)
"""


class CountdownStopped(ValueError):
    """The kill switch was pressed before or during the countdown: nothing is sent, and the tool stops."""


@dataclass(frozen=True)
class Countdown:
    """One send that is waiting: what, the text, and when it goes."""

    id: int
    what: str
    detail: str
    ends: datetime

    def seconds_left(self, now: datetime | None = None) -> float:
        return max(0.0, (self.ends - (now or datetime.now())).total_seconds())


def wait(what: str, detail: str = "", seconds: float | None = None,
         sleep: Callable[[float], None] = time.sleep) -> bool:
    """Show the countdown, wait, and say whether to go: True = go, False = I said no. The kill switch raises
    CountdownStopped. `what` is shown and logged, so it never holds typed text; `detail` (the text) is only shown."""
    if killswitch.is_stopped():
        raise CountdownStopped(killswitch.message())
    seconds = COUNTDOWN_SECONDS if seconds is None else seconds
    started = datetime.now()
    countdown_id = _start(what, detail, started, seconds)
    log_event("countdown", status="started", what=what, seconds=seconds)
    give_up_at = time.monotonic() + seconds
    while True:
        status = _status(countdown_id)
        if status == "cancelled":
            return _end(countdown_id, "cancelled", what)
        if killswitch.stopped_since(started):
            _end(countdown_id, "stopped", what)
            raise CountdownStopped(killswitch.message())
        if time.monotonic() >= give_up_at:
            return _end(countdown_id, "went", what)
        sleep(CHECK_SECONDS)


def cancel(by: str, countdown_id: int | None = None) -> int:
    """My no: cancel one countdown, or every one that is counting. Returns how many were cancelled.
    Only Kairo's own windows call this, after my click or my voice (D-64)."""
    if by not in CANCELLERS:
        raise ValueError(f"Only Kairo's own windows can cancel a countdown ({', '.join(CANCELLERS)}).")
    query, values = "UPDATE countdowns SET status = 'cancelled', by = ? WHERE status = 'counting'", [by]
    if countdown_id is not None:
        query, values = query + " AND id = ?", [by, countdown_id]
    with closing(_connect()) as database, database:
        return database.execute(query, values).rowcount


def active(now: datetime | None = None) -> list[Countdown]:
    """The countdowns counting right now, oldest first (what Kairo's window shows)."""
    oldest_end = (now or datetime.now()) - timedelta(seconds=LEFT_OVER_SECONDS)
    with closing(_connect()) as database:
        rows = database.execute("SELECT * FROM countdowns WHERE status = 'counting' AND ends >= ? ORDER BY id",
                                (_iso(oldest_end),)).fetchall()
    return [Countdown(id=row["id"], what=row["what"], detail=row["detail"],
                      ends=datetime.fromisoformat(row["ends"])) for row in rows]


def countdown_file() -> Path:
    return journal.data_dir() / "countdowns.db"


# ---------- Helpers ----------


def _start(what: str, detail: str, started: datetime, seconds: float) -> int:
    with closing(_connect()) as database, database:
        cursor = database.execute(
            "INSERT INTO countdowns (started, ends, what, detail, status) VALUES (?, ?, ?, ?, 'counting')",
            (_iso(started), _iso(started + timedelta(seconds=seconds)), what, detail[:MAX_DETAIL]))
        return int(cursor.lastrowid or 0)


def _status(countdown_id: int) -> str:
    with closing(_connect()) as database:
        row = database.execute("SELECT status FROM countdowns WHERE id = ?", (countdown_id,)).fetchone()
    return row["status"] if row else "cancelled"  # a row that vanished is never a yes


def _end(countdown_id: int, status: str, what: str) -> bool:
    """Close the countdown, wipe its text, log it (no text). True only when it went.
    A Cancel that lands in the same moment wins: only a row still "counting" can become "went"."""
    with closing(_connect()) as database, database:
        changed = database.execute("UPDATE countdowns SET status = ? WHERE id = ? AND status = 'counting'",
                                   (status, countdown_id)).rowcount
        database.execute("UPDATE countdowns SET detail = '' WHERE id = ?", (countdown_id,))
    final = status if changed else _status(countdown_id)
    log_event("countdown", status=final, what=what)
    return final == "went"


def _connect() -> sqlite3.Connection:
    countdown_file().parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(countdown_file())
    database.row_factory = sqlite3.Row
    database.execute(SCHEMA)
    return database


def _iso(when: datetime) -> str:
    return when.isoformat(timespec="milliseconds")
