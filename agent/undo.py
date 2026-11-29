"""Undo: put back any change Kairo made, by its number in the undo journal (D-24, D-32).

Layer 3 (safety). It takes a journal number (or an approval number), NEVER a path, so it can
only reverse Kairo's own changes, back to exactly where they were, and it never overwrites
anything. That is why it needs no approval itself.
- delete: back from the Recycle Bin or Kairo's trash (agent/trash.py)
- move, rename: moved back to the old place (agent/moves.py)
- create_folder: removed, but only while it is still empty: undo never deletes my files
Tests: U-01 to U-07, T-02, T-07, T-13, T-27 in TEST_CASES.md.
"""

from datetime import datetime
from pathlib import Path
from typing import Any

from agent import journal, moves, trash


class UndoError(ValueError):
    """Nothing to undo, an unknown number, or already undone. The message is written for the model."""


def undo(change_id: int | None = None, allowed_roots: list[Path] | None = None,
         now: datetime | None = None) -> dict[str, Any]:
    """Undo one change. Without a number: the newest change not undone yet ("undo that")."""
    roots = trash.APPROVAL_ROOTS if allowed_roots is None else allowed_roots
    change = _change_to_undo(change_id)
    _reverse(change, roots)
    journal.mark_undone(change.id, now)
    if change.action == "create_folder":
        return {"removed_folder": str(change.old_path), "change_id": change.id}
    return {"restored": str(change.old_path), "from": change.place, "change_id": change.id}


def undo_approval(approval: int, allowed_roots: list[Path] | None = None,
                  now: datetime | None = None) -> dict[str, Any]:
    """Undo EVERYTHING one approval did, newest change first (files go back before their new
    folder is removed). One that cannot be undone is reported; the others are still undone."""
    roots = trash.APPROVAL_ROOTS if allowed_roots is None else allowed_roots
    changes = [change for change in reversed(journal.for_approval(approval)) if not change.undone]
    if not changes:
        raise UndoError(f"Nothing from approval {approval} is left to undo.")
    restored, failed = [], []
    for change in changes:
        try:
            _reverse(change, roots)
        except (ValueError, OSError) as error:
            failed.append({"path": str(change.old_path), "error": str(error)})
        else:
            restored.append(change.id)
    journal.mark_undone_many(restored, now)
    return {"approval": approval, "restored_count": len(restored), "failed": failed}


def _reverse(change: journal.Change, roots: list[Path]) -> None:
    """Put one change back, the right way for its kind."""
    if change.action == "delete":
        trash.restore_deleted(change, roots)
    elif change.action in ("move", "rename"):
        moves.move_back(change, roots)
    elif change.action == "create_folder":
        moves.remove_new_folder(change, roots)
    else:
        raise UndoError(f"Change {change.id} is a '{change.action}', which Kairo cannot undo.")


def _change_to_undo(change_id: int | None) -> journal.Change:
    if change_id is None:
        newest = journal.latest(limit=1)
        if not newest:
            raise UndoError("There is nothing to undo.")
        return newest[0]
    change = journal.get(change_id)
    if change is None:
        raise UndoError(f"There is no change number {change_id} in the undo journal.")
    if change.undone:
        raise UndoError(f"Change {change_id} was already undone.")
    return change
