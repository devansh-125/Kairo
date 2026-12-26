"""What memory_server's tools do (D-61), as plain functions, so they can be tested without MCP.

Layer 2 (MCP server logic). The store is agent/memory.py. remember() saves at once, also after the conversation
read a file or a page (D-64: only deleting asks me now); memory.check_fact still refuses secrets and empty facts,
and every fact can be seen (show_profile) and forgotten.
search_memory also returns files Kairo read before (D-62), with a note on how to use them.
Tests: MEM-11 to MEM-13 and FM-04 in TEST_CASES.md.
"""

from pathlib import Path
from typing import Any

from agent import memory


def remember(fact: str, request: str = "", session: str | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Remember a fact now (D-61, D-64). A secret or an empty fact is refused (memory.check_fact)."""
    return memory.remember(fact, dry_run=dry_run)


SCORES_NOTE = ("Scores only mean something compared with each other: use the facts and files that really answer the "
               "question, and ignore the others, even with a fair score.")
FILES_NOTE = ("Files are ones Kairo read before; only what they are about was kept, never their text. Check "
              "'modified' for dates, and read_file the path to see what is inside now.")


def search_memory(query: str, limit: int = 5, roots: list[Path] | None = None) -> dict[str, Any]:
    """Facts and files (D-62) that match, with notes that tell the model how to use them."""
    result = memory.search(query, limit, roots=roots)
    notes = [result["note"]] if result.get("note") else []
    if (result["facts"] or result["files"]) and result["found_by"] == "meaning":
        notes = [SCORES_NOTE]  # a small model's scores are close together (MEMORY_MIN_SCORE in config.py)
    if result["files"]:
        notes.append(FILES_NOTE)
    if not result["facts"] and not result["files"]:
        notes.append("Nothing matching is remembered. Kairo only knows what the user asked it to remember and "
                     "files it read before.")
    result["note"] = " ".join(notes)
    return result


def show_profile() -> dict[str, Any]:
    result = memory.profile()
    if not result["facts"]:
        result["note"] = "Kairo remembers nothing yet. Say 'remember that ...' to add a fact."
    return result


def forget(number: int, dry_run: bool = False, kind: str = "fact") -> dict[str, Any]:
    return memory.forget(number, dry_run=dry_run, kind=kind)
