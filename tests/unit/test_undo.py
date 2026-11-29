"""Unit tests for agent/undo.py: undo any change by its number (D-32). Cases U-01 to U-06.

Deletes are undone in test_trash.py and test_delete_tools.py (U-07). Everything here happens
in pytest's tmp_path, on a fake Desktop where changes happen at once.
"""

from pathlib import Path

import pytest

from agent import approvals, moves, trash
from agent.moves import MoveError
from agent.undo import UndoError, undo, undo_approval
from servers import files_logic


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    desktop = tmp_path / "Desktop"
    (desktop / "Docs").mkdir(parents=True)
    (desktop / "a.txt").write_text("a")
    (desktop / "b.txt").write_text("b")
    monkeypatch.setattr(trash, "APPROVAL_ROOTS", [desktop])
    monkeypatch.setattr(moves, "WRITE_ROOTS", [desktop])
    return desktop


def move_a(desk: Path) -> int:
    """Move a.txt into Docs and return its undo number."""
    return files_logic.move_files([{"path": "a.txt", "to": "Docs"}], request="q1")["done"][0]["change_id"]


def test_undo_a_move(desk: Path) -> None:
    """U-01"""
    change_id = move_a(desk)
    assert undo(change_id) == {"restored": str(desk / "a.txt"), "from": "moved", "change_id": change_id}
    assert (desk / "a.txt").read_text() == "a" and not (desk / "Docs" / "a.txt").exists()


def test_undo_a_rename(desk: Path) -> None:
    """U-02"""
    change_id = files_logic.rename_file("a.txt", "renamed.txt", request="q1")["done"][0]["change_id"]
    undo(change_id)
    assert (desk / "a.txt").exists() and not (desk / "renamed.txt").exists()


def test_undo_a_new_folder_only_while_it_is_empty(desk: Path) -> None:
    """U-03: undo never deletes my files."""
    [first, second] = files_logic.create_folder("New", request="q1")["new_folders"] + \
        files_logic.create_folder("Full", request="q1")["new_folders"]
    assert undo(first["change_id"]) == {"removed_folder": str(desk / "New"), "change_id": first["change_id"]}
    assert not (desk / "New").exists()
    (desk / "Full" / "mine.txt").write_text("keep me")
    with pytest.raises(MoveError, match="not empty any more, and undo never deletes your files"):
        undo(second["change_id"])
    assert (desk / "Full" / "mine.txt").read_text() == "keep me"


def test_undo_a_whole_approval_newest_first(desk: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """U-04: the files go back first, then their new folders (now empty) are removed."""
    monkeypatch.setattr(moves, "WRITE_ROOTS", [])  # everything needs a card, like Downloads
    result = files_logic.move_files([{"path": "a.txt", "to": "Sorted/Text"}, {"path": "b.txt", "to": "Sorted/Text"}],
                                    create_folders=True, request="q1")
    approvals.approve(result["ticket"], by="panel")
    assert (desk / "Sorted" / "Text" / "b.txt").exists()
    assert undo_approval(result["ticket"]) == {"approval": result["ticket"], "restored_count": 4, "failed": []}
    assert (desk / "a.txt").exists() and (desk / "b.txt").exists() and not (desk / "Sorted").exists()


def test_undo_never_overwrites(desk: Path) -> None:
    """U-05: something new took the old name, so that item stays where it is."""
    change_id = move_a(desk)
    (desk / "a.txt").write_text("new")
    with pytest.raises(MoveError, match="already at .*never overwrites"):
        undo(change_id)
    assert (desk / "a.txt").read_text() == "new" and (desk / "Docs" / "a.txt").read_text() == "a"


def test_undo_that_means_the_newest_change(desk: Path) -> None:
    """U-06: whatever kind it was."""
    files_logic.create_folder("Box", request="q1")
    move_a(desk)
    assert undo()["restored"] == str(desk / "a.txt")
    assert "removed_folder" in undo()
    with pytest.raises(UndoError, match="nothing to undo"):
        undo()


def test_undo_twice_and_unknown_numbers(desk: Path) -> None:
    change_id = move_a(desk)
    undo(change_id)
    with pytest.raises(UndoError, match="already undone"):
        undo(change_id)
    with pytest.raises(UndoError, match="no change number 99"):
        undo(99)
