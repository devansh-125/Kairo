"""Has this conversation touched my private data? And which sites has it used? (D-37)

Layer 3 (safety). The "lethal trifecta" rule (PROJECT_PLAN section 7): once a conversation has
read my files or pictures, or read a page in my logged-in Chrome, a web page could trick the AI
into sending that data out (in a link it opens, or text it types). So from then on, each NEW site
and any typed text needs my card. Sites the conversation already used stay free.
Each question has its own id (brain.py, "--request"); after the answer, brain.py links it to the
conversation (like approval tickets), so a later question in the same chat still knows. A new chat
starts clean. Stored in %LOCALAPPDATA%\\Kairo\\conversations.db, which Kairo's tools can never open.
Tests: BR-08 in TEST_CASES.md.
"""

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from agent import journal

# Marks that are not untrusted content: titles of my own windows (desktop_logic, D-46) and Kairo's own memory
# (D-61). Typing ignores titles (D-47); remembering ignores both (an AI that read them cannot be "poisoned" by them).
SAW_TITLES, SAW_A_TITLE = "saw the titles of my windows", "saw the title of one of my windows"
READ_MEMORY = "read Kairo's memory of me"

SCHEMA = """
CREATE TABLE IF NOT EXISTS marks (
    request TEXT NOT NULL,   -- the question that made the mark
    session TEXT,            -- its conversation, filled in after the answer
    kind    TEXT NOT NULL,   -- "private" (it touched my data) or "site" (it used this website)
    detail  TEXT NOT NULL,   -- what: "read_file", "a page on mail.google.com", "youtube.com"
    at      TEXT NOT NULL
)
"""


def mark_private(request: str, what: str) -> None:
    """This question touched my private data (a file, a picture, a page in my logged-in Chrome)."""
    _add(request, "private", what)


def remember_site(request: str, site: str) -> None:
    """This question used a website, so the conversation may come back to it without a card."""
    _add(request, "site", site)


def is_private(request: str, session: str | None, ignoring: tuple[str, ...] = ()) -> bool:
    """True if this question, or any earlier one in the same conversation, touched private data.
    `ignoring`: marks that do not count here (typing ignores window titles, D-47)."""
    return any(detail not in ignoring for detail in _details(request, session, "private"))


def sites(request: str, session: str | None) -> set[str]:
    """Every site this conversation has used so far."""
    return set(_details(request, session, "site"))


def link_to_conversation(request: str, session: str) -> None:
    """brain.py, after each answer: this question belongs to that conversation."""
    with closing(_connect()) as database, database:
        database.execute("UPDATE marks SET session = ? WHERE request = ?", (session, request))


def marks_file() -> Path:
    return journal.data_dir() / "conversations.db"


# ---------- Helpers ----------


def _add(request: str, kind: str, detail: str) -> None:
    with closing(_connect()) as database, database:
        database.execute("INSERT INTO marks (request, kind, detail, at) VALUES (?, ?, ?, ?)",
                         (request, kind, detail, datetime.now().isoformat(timespec="seconds")))


def _details(request: str, session: str | None, kind: str) -> list[str]:
    with closing(_connect()) as database:
        rows = database.execute(
            "SELECT detail FROM marks WHERE kind = ? AND (request = ? OR (? IS NOT NULL AND session = ?))",
            (kind, request, session, session)).fetchall()
    return [row[0] for row in rows]


def _connect() -> sqlite3.Connection:
    marks_file().parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(marks_file())
    database.execute(SCHEMA)
    return database
