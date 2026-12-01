"""Which question is Kairo answering right now in a voice call? (D-43, stage 3)

Layer 3 (agent core). Outside a call, every question starts Claude Code and its tool servers again,
and each server is told its question's id on its command line ("--request <id>", brain.py).
In a call, ONE Claude Code stays running for the whole call (about 3 s faster per question), so its
servers start only once. They get "--call <id>" instead, and read the current question's id from this
board at each tool call. brain.py posts a new id before each question, so approval tickets (D-25),
the bulk limit (D-32) and the private-data rule (D-37) still belong to one question, like before.
The board is one small file in %LOCALAPPDATA%\\Kairo\\calls, which Kairo's tools can never open.
If it cannot be read, the tool does nothing (fail closed): a lost id would hide a card or lose a mark.
Tests: WB-03 and WB-04 in TEST_CASES.md.
"""

import os
import re
from pathlib import Path

from agent import journal

CALL_ID = re.compile(r"[0-9a-f]{16}")  # brain.py makes it with secrets.token_hex(8)
NO_QUESTION = ("Kairo could not tell which question this belongs to (its call board is missing), "
               "so it did nothing. Ask again.")


class NoQuestion(ValueError):
    """The board has no question for this call (or the call id is not one Kairo made)."""


def post(call: str, request: str) -> None:
    """brain.py, before each question in a call: this is the question being answered now."""
    board = board_file(call)
    board.parent.mkdir(parents=True, exist_ok=True)
    draft = board.with_suffix(".new")
    draft.write_text(request, encoding="utf-8")
    os.replace(draft, board)  # all at once: a server never reads half an id


def current(call: str) -> str:
    """A tool server, at each tool call: the id of the question being answered now."""
    try:
        request = board_file(call).read_text(encoding="utf-8").strip()
    except OSError as error:
        raise NoQuestion(NO_QUESTION) from error
    if not request:
        raise NoQuestion(NO_QUESTION)
    return request


def clear(call: str) -> None:
    """brain.py, after the call's Claude Code has ended: the board goes away."""
    board_file(call).unlink(missing_ok=True)


def board_file(call: str) -> Path:
    """The board's file. Only an id Kairo makes is accepted, so it can never point anywhere else."""
    if not CALL_ID.fullmatch(call):
        raise NoQuestion(f"{call!r} is not a call id Kairo made, so it was not used.")
    return journal.data_dir() / "calls" / f"{call}.txt"
