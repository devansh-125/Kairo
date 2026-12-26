"""What memory_server's tools do (D-61), as plain functions, so they can be tested without MCP.

Layer 2 (MCP server logic). The store is agent/memory.py; this adds the one rule of the tools themselves:
memory poisoning. Once the conversation touched private data (a file, a picture, a page: the D-37 mark), text the
AI read could tell it to "remember" something false. Then remember() saves nothing: it makes a "remember" card
(approvals.py) that shows me the exact fact, and Kairo saves it only after my OK. Window titles and Kairo's own
memory do not count: they are not text from outside.
Tests: MEM-11 to MEM-13 in TEST_CASES.md.
"""

from typing import Any

from agent import approvals, memory, taint
from config import APPROVAL_MINUTES

# Marks that do not make remembering need a card (agent/taint.py).
NOT_UNTRUSTED = (taint.SAW_TITLES, taint.SAW_A_TITLE, taint.READ_MEMORY)


def needs_card(request: str, session: str | None) -> bool:
    """True when this conversation read something from outside (a file, a picture, a page)."""
    return bool(request) and taint.is_private(request, session, ignoring=NOT_UNTRUSTED)


def remember(fact: str, request: str = "", session: str | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Remember a fact now, or, after private data, make a card that shows it (D-61)."""
    if not needs_card(request, session):
        return memory.remember(fact, dry_run=dry_run)
    exact = memory.check_fact(fact)  # a secret or an empty fact is refused here, before any card
    if dry_run:
        return {"dry_run": True, "would_remember": exact, "needs_approval": False, "would_need_card": True}
    ticket = approvals.create("remember", {"fact": exact}, request=request)
    return {"needs_approval": True, "ticket": ticket.id, "waiting_for": approvals.describe(ticket).title,
            "why": memory.POISON_WHY, "expires_in_minutes": APPROVAL_MINUTES, "note": approvals.CARD_NOTE}


SCORES_NOTE = ("Scores only mean something compared with each other: use the facts that really answer the question, "
               "and ignore the others, even with a fair score.")


def search_memory(query: str, limit: int = 5) -> dict[str, Any]:
    result = memory.search(query, limit)
    if result["facts"] and result["found_by"] == "meaning":
        result["note"] = SCORES_NOTE  # a small model's scores are close together (MEMORY_MIN_SCORE in config.py)
    if not result["facts"]:
        result["note"] = (result.get("note", "") + " Nothing matching is remembered. Kairo only knows what the "
                          "user asked it to remember.").strip()
    return result


def show_profile() -> dict[str, Any]:
    result = memory.profile()
    if not result["facts"]:
        result["note"] = "Kairo remembers nothing yet. Say 'remember that ...' to add a fact."
    return result


def forget(number: int, dry_run: bool = False) -> dict[str, Any]:
    return memory.forget(number, dry_run=dry_run)
