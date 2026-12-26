"""Kairo's memory of me: facts I asked it to remember, found again by meaning (Phase 4, D-61).

Layer 3 (agent core). Plain functions over one SQLite file, %LOCALAPPDATA%\\Kairo\\memory.db, which Kairo's tools
can never open (AppData is blocked). servers/memory_logic.py and memory_server.py are the tools on top.
- remember(): one fact, checked (not empty, not too long, never a secret), with its embedding if Ollama is there.
  The same words twice = the same fact. Numbers are never reused, so "forget #2" can never hit a newer fact.
- search(): by meaning (embeddings, agent/embeddings.py) when Ollama is there, else by words (SQLite FTS5).
  Facts saved without an embedding, or with another model's, are embedded again first.
- profile(): every fact, newest first. forget(): really deletes one fact, by number.
- The "remember" card (approvals.py, D-61): when the conversation touched private data, the AI cannot save a fact
  by itself (memory poisoning). prepare/run/describe/outcome below are that card.
Tests: MEM-01 to MEM-13 in TEST_CASES.md.
"""

import os
import re
import sqlite3
import struct
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from agent import journal
from agent.embeddings import (
    DOCUMENT,
    QUERY,
    Embedder,
    EmbeddingsOff,
    OffEmbedder,
    OllamaEmbedder,
    similarity,
)
from config import MEMORY_FACT_CHARS, MEMORY_MIN_SCORE
from servers.secret_text import secret_spans

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,  -- AUTOINCREMENT: a forgotten number is never used again
    text    TEXT NOT NULL,
    key     TEXT NOT NULL UNIQUE,               -- the words in small letters, single spaces: finds the same fact
    created TEXT NOT NULL,
    vector  BLOB,                               -- the embedding (floats), or NULL if Ollama was not there
    model   TEXT                                -- which embedding model made it
);
CREATE VIRTUAL TABLE IF NOT EXISTS fact_words USING fts5(text, content='facts', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS fact_added AFTER INSERT ON facts BEGIN
    INSERT INTO fact_words(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS fact_forgotten AFTER DELETE ON facts BEGIN
    INSERT INTO fact_words(fact_words, rowid, text) VALUES ('delete', old.id, old.text);
END;
"""
SEARCH_LIMIT = 20
# Little words that are in almost every fact: a word search ignores them (unless the query has nothing else).
STOP_WORDS = frozenset(["a", "an", "and", "are", "at", "be", "by", "do", "does", "for", "from", "has", "have", "how", "i", "in", "is", "it", "me", "my", "of", "on", "or", "the", "to", "was", "what", "when", "where", "which", "who", "why", "will", "with", "you", "your"])
# Never in memory, beyond the keys and passwords secret_text.py finds: a PIN, OTP, CVV or passcode with its number,
# and a card number (13 to 19 digits, spaces or dashes allowed).
NEVER_REMEMBERED = re.compile(r"\b(?:pin|otp|cvv|passcode)\b\D{0,20}\d{3,}|\b(?:\d[ -]?){12,18}\d\b", re.IGNORECASE)


class MemoryToolError(ValueError):
    """A fact Kairo will not remember, or a number it does not know. Written for the model and for me."""


def embedder() -> Embedder:
    """The embedder memory uses: Ollama on this laptop, or none with KAIRO_EMBEDDINGS=off (the tests set it, so
    no test ever calls the real Ollama, also in a server started as its own program)."""
    return OffEmbedder() if os.environ.get("KAIRO_EMBEDDINGS") == "off" else OllamaEmbedder()


# ---------- Remember, search, show, forget ----------


def check_fact(text: Any) -> str:
    """One fact of 1 to MEMORY_FACT_CHARS characters, never a secret."""
    if not isinstance(text, str) or not text.strip():
        raise MemoryToolError("The fact to remember is empty. Say what Kairo should remember.")
    fact = " ".join(text.split())
    if len(fact) > MEMORY_FACT_CHARS:
        raise MemoryToolError(f"A fact can be at most {MEMORY_FACT_CHARS} characters. Remember one short fact.")
    if secret_spans(fact) or NEVER_REMEMBERED.search(fact):
        raise MemoryToolError("Refused: this looks like a password, key, PIN or card number. Kairo never keeps "
                              "secrets in its memory; they belong in Windows Credential Manager.")
    return fact


def remember(text: Any, dry_run: bool = False, use: Embedder | None = None,
             now: datetime | None = None) -> dict[str, Any]:
    """Save one fact (or say it is already known). The embedding is made now if Ollama is there, else later."""
    fact = check_fact(text)
    with closing(_connect()) as database:
        known = database.execute("SELECT id FROM facts WHERE key = ?", (_key(fact),)).fetchone()
    if known:
        return {"remembered": known[0], "fact": fact, "already_known": True}
    if dry_run:
        return {"dry_run": True, "would_remember": fact}
    vector, model = _embed_one(fact, use)
    with closing(_connect()) as database, database:
        cursor = database.execute("INSERT INTO facts (text, key, created, vector, model) VALUES (?, ?, ?, ?, ?)",
                                  (fact, _key(fact), _iso(now), vector, model))
    return {"remembered": int(cursor.lastrowid or 0), "fact": fact, "already_known": False,
            "by_meaning": vector is not None}


def search(query: Any, limit: int = 5, use: Embedder | None = None) -> dict[str, Any]:
    """The facts that best match the query: by meaning if Ollama is there, else by words."""
    if not isinstance(query, str) or not query.strip():
        raise MemoryToolError("Say what to look for in Kairo's memory.")
    limit = max(1, min(int(limit), SEARCH_LIMIT))
    try:
        return {"found_by": "meaning", "facts": _by_meaning(query.strip(), limit, use or embedder())}
    except EmbeddingsOff as error:
        return {"found_by": "words", "facts": _by_words(query, limit), "note": str(error)}


def profile() -> dict[str, Any]:
    """Everything Kairo remembers about me, newest first."""
    with closing(_connect()) as database:
        rows = database.execute("SELECT id, text, created FROM facts ORDER BY id DESC").fetchall()
    return {"count": len(rows), "facts": [{"number": row[0], "fact": row[1], "saved": row[2]} for row in rows]}


def forget(number: Any, dry_run: bool = False) -> dict[str, Any]:
    """Delete one fact for good, by its number (never by words, so the AI cannot guess the wrong one)."""
    if isinstance(number, bool) or not isinstance(number, int):
        raise MemoryToolError("forget takes a fact's number, from show_profile or search_memory.")
    with closing(_connect()) as database, database:
        row = database.execute("SELECT text FROM facts WHERE id = ?", (number,)).fetchone()
        if row is None:
            raise MemoryToolError(f"No fact #{number}. Use show_profile to see the numbers.")
        if dry_run:
            return {"dry_run": True, "would_forget": number, "fact": row[0]}
        database.execute("DELETE FROM facts WHERE id = ?", (number,))
    return {"forgot": number, "fact": row[0]}


# ---------- The "remember" card (approvals.py) ----------

POISON_WHY = ("this chat read a file, a picture or a web page, and text there could make the AI remember something "
              "false that steers Kairo later")


def prepare(arguments: dict[str, Any], _roots: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Check the fact again and make the plan I am shown. Saves nothing."""
    fact = check_fact(arguments.get("fact"))
    return {"fact": fact}, {"fact": fact}


def run(exact: dict[str, Any], _roots: Any, _ticket_id: int) -> dict[str, Any]:
    """Remember exactly the approved fact."""
    return remember(exact["fact"])


def describe(plan: dict[str, Any]) -> tuple[str, list[str], str]:
    return ("Remember a fact about you", ["Kairo will remember exactly this:", plan["fact"]],
            f"Kairo asks because {POISON_WHY}. You can see and forget it later (show my profile).")


def outcome(result: dict[str, Any]) -> str:
    if result.get("already_known"):
        return f"Kairo already knew this (fact #{result['remembered']})."
    return f"Kairo remembered it as fact #{result['remembered']}."


# ---------- Helpers ----------


def memory_file() -> Path:
    return journal.data_dir() / "memory.db"


def _connect() -> sqlite3.Connection:
    memory_file().parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(memory_file())
    database.executescript(SCHEMA)
    return database


def _key(fact: str) -> str:
    return " ".join(fact.lower().split())


def _iso(now: datetime | None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


def _embed_one(fact: str, use: Embedder | None) -> tuple[bytes | None, str | None]:
    """The fact's embedding and the model's name, or (None, None) if Ollama is not there (made later)."""
    try:
        chosen = use or embedder()
        return _pack(chosen.embed([fact], DOCUMENT)[0]), chosen.name
    except EmbeddingsOff:
        return None, None


def _by_meaning(query: str, limit: int, use: Embedder) -> list[dict[str, Any]]:
    """Embed the facts that need it, then score every fact against the query and keep the best."""
    wanted = use.embed([query], QUERY)[0]  # first: if Ollama is off, nothing below runs
    _embed_missing(use)
    with closing(_connect()) as database:
        rows = database.execute("SELECT id, text, created, vector FROM facts WHERE model = ?", (use.name,)).fetchall()
    scored = [(similarity(wanted, _unpack(row[3])), row) for row in rows]
    best = sorted((pair for pair in scored if pair[0] >= MEMORY_MIN_SCORE), key=lambda pair: pair[0], reverse=True)
    return [{"number": row[0], "fact": row[1], "saved": row[2], "score": round(score, 2)}
            for score, row in best[:limit]]


def _embed_missing(use: Embedder) -> None:
    """Facts saved while Ollama was off, or embedded by another model, get this model's embedding now."""
    with closing(_connect()) as database:
        rows = database.execute("SELECT id, text FROM facts WHERE vector IS NULL OR model IS NOT ?",
                                (use.name,)).fetchall()
    if not rows:
        return
    vectors = use.embed([row[1] for row in rows], DOCUMENT)
    with closing(_connect()) as database, database:
        database.executemany("UPDATE facts SET vector = ?, model = ? WHERE id = ?",
                             [(_pack(vector), use.name, row[0]) for vector, row in zip(vectors, rows, strict=True)])


def _by_words(query: str, limit: int) -> list[dict[str, Any]]:
    """Keyword search (SQLite FTS5): facts with any of the query's words, best first."""
    every_word = re.findall(r"\w+", query.lower())
    words = [word for word in every_word if word not in STOP_WORDS] or every_word  # "is", "the" match everything
    if not words:
        return []
    match = " OR ".join(f'"{word}"' for word in words)  # quoted, so a word is never read as FTS5 syntax
    with closing(_connect()) as database:
        rows = database.execute(
            "SELECT facts.id, facts.text, facts.created FROM fact_words JOIN facts ON facts.id = fact_words.rowid "
            "WHERE fact_words MATCH ? ORDER BY bm25(fact_words) LIMIT ?", (match, limit)).fetchall()
    return [{"number": row[0], "fact": row[1], "saved": row[2]} for row in rows]


def _pack(vector: list[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def _unpack(blob: bytes) -> list[float]:
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))
