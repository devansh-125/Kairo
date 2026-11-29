"""Unit tests for move_files, rename_file and create_folder, and the bulk limit (D-32).

Cases F-MV, F-RN, F-CF and BL in docs/TEST_CASES.md. Two zones in pytest's tmp_path:
"Desktop" (WRITE_ROOTS: changes happen at once) and "Downloads" (only with my OK on a card).
"""

import subprocess
from pathlib import Path

import pytest

from agent import approvals, journal, killswitch, moves, trash
from agent.approvals import ApprovalError
from agent.moves import MoveError
from servers import files_logic
from servers.path_safety import PathNotAllowedError


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake Desktop (changes at once) with a.txt, b.pdf and a Docs folder."""
    desktop = tmp_path / "Desktop"
    (desktop / "Docs").mkdir(parents=True)
    (desktop / "a.txt").write_text("a")
    (desktop / "b.pdf").write_text("b")
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    monkeypatch.setattr(trash, "APPROVAL_ROOTS", [desktop, downloads])  # where READ and delete reach
    monkeypatch.setattr(moves, "WRITE_ROOTS", [desktop])                # where changes happen at once
    return desktop


@pytest.fixture
def downloads(desk: Path) -> Path:
    """A fake Downloads folder: changes there need my OK."""
    folder = desk.parent / "Downloads"
    for name in ("x.pdf", "y.pdf", "z.jpg"):
        (folder / name).write_text(name)
    return folder


def move(*pairs: tuple[str, str], request: str = "q1", **options: object) -> dict:
    """Call move_files like the AI does, with (path, to) pairs."""
    return files_logic.move_files([{"path": path, "to": to} for path, to in pairs], request=request, **options)


def make_files(folder: Path, count: int, prefix: str = "f") -> list[str]:
    folder.mkdir(exist_ok=True)
    for number in range(count):
        (folder / f"{prefix}{number:02}.txt").write_text("x")
    return [str(folder / f"{prefix}{number:02}.txt") for number in range(count)]


# ---------- Moves on the Desktop: at once ----------


def test_move_on_the_desktop_happens_at_once(desk: Path) -> None:
    """F-MV-01: moved, with an undo number, and no card."""
    result = move(("a.txt", "Docs"))
    assert result["dry_run"] is False
    [done] = result["done"]
    assert (done["action"], done["path"], done["to"]) == ("move", str(desk / "a.txt"), str(desk / "Docs" / "a.txt"))
    assert (desk / "Docs" / "a.txt").read_text() == "a" and not (desk / "a.txt").exists()
    assert journal.get(done["change_id"]).action == "move"
    assert approvals.waiting() == []


def test_dry_run_changes_nothing(desk: Path) -> None:
    """F-MV-02"""
    result = move(("a.txt", "Docs"), dry_run=True)
    assert result["dry_run"] is True and result["changes"] == 1 and result["would_need_approval"] is None
    assert result["items"][0]["to"] == str(desk / "Docs" / "a.txt")
    assert (desk / "a.txt").exists() and journal.latest() == []


def test_one_bad_item_means_nothing_moves(desk: Path) -> None:
    """F-MV-03: the whole call is planned first."""
    with pytest.raises(MoveError, match="Not found:.*ghost.txt"):
        move(("a.txt", "Docs"), ("ghost.txt", "Docs"), ("b.pdf", "Docs"))
    assert (desk / "a.txt").exists() and (desk / "b.pdf").exists() and journal.latest() == []


def test_a_taken_name_gets_a_number_and_nothing_is_overwritten(desk: Path) -> None:
    """F-MV-04"""
    (desk / "Docs" / "a.txt").write_text("old")
    (desk / "Other").mkdir()
    (desk / "Other" / "a.txt").write_text("other")
    result = move(("a.txt", "Docs"), ("Other/a.txt", "Docs"))
    assert [Path(item["to"]).name for item in result["done"]] == ["a (1).txt", "a (2).txt"]
    assert (desk / "Docs" / "a.txt").read_text() == "old"
    assert (desk / "Docs" / "a (2).txt").read_text() == "other"


@pytest.mark.parametrize(("path", "to", "reason"), [
    (".ssh/key", "Docs", "may hold secrets"),
    ("a.txt", r"C:\Windows", "outside the allowed folders|Windows system folder"),
    ("../a.txt", "Docs", "outside the allowed folders"),
])
def test_blocked_or_outside_is_refused(desk: Path, path: str, to: str, reason: str) -> None:
    """F-MV-05 and F-MV-06"""
    (desk / ".ssh").mkdir()
    (desk / ".ssh" / "key").write_text("secret")
    with pytest.raises(PathNotAllowedError, match=reason):
        move((path, to))


def test_unicode_names_work(desk: Path) -> None:
    """F-MV-07"""
    (desk / "नोट्स.pdf").write_text("hindi")
    move(("नोट्स.pdf", "Docs"))
    assert (desk / "Docs" / "नोट्स.pdf").read_text(encoding="utf-8") == "hindi"


def test_missing_destination_is_an_error_unless_asked_to_create_it(desk: Path) -> None:
    """F-MV-08 and F-MV-09 (D-05): a typo never makes a wrong folder silently."""
    with pytest.raises(MoveError, match="Folder not found.*create_folders=true"):
        move(("a.txt", "NewFolder"))
    assert (desk / "a.txt").exists()
    result = move(("a.txt", "NewFolder/Inner"), create_folders=True)
    assert [Path(folder["path"]).name for folder in result["new_folders"]] == ["NewFolder", "Inner"]
    assert (desk / "NewFolder" / "Inner" / "a.txt").exists()
    assert [change.action for change in journal.latest(limit=5)] == ["move", "create_folder", "create_folder"]


def test_a_folder_cannot_go_into_itself(desk: Path) -> None:
    """F-MV-11"""
    (desk / "Docs" / "Sub").mkdir()
    with pytest.raises(MoveError, match="into itself"):
        move(("Docs", "Docs/Sub"))


def test_an_installed_apps_folder_is_never_moved_or_renamed(desk: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """F-MV-15 (D-35): moving it would break the app too, so the same guard as delete."""
    app = trash.installed_apps.InstalledApp(desk / "Docs", "Windows Subsystem for Android")
    monkeypatch.setattr(trash.installed_apps, "installed_apps", lambda: [app])
    with pytest.raises(trash.TrashError, match="Kairo will not move it: the app would break"):
        move(("Docs", str(desk.parent / "Downloads")))
    with pytest.raises(trash.TrashError, match="an installed app"):
        files_logic.rename_file("Docs", "Android old")
    assert (desk / "Docs").is_dir()


def test_links_main_folders_and_whole_roots_are_refused(desk: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """F-MV-12: the same guards as delete (D-27), with "move" in the words."""
    subprocess.run(["cmd", "/c", "mklink", "/J", str(desk / "link"), str(desk / "Docs")], check=True, capture_output=True)
    with pytest.raises(trash.TrashError, match="does not move links"):
        move(("link", "Docs"))
    monkeypatch.setattr(trash, "main_folders", lambda: frozenset({str(desk / "Docs").lower()}))
    with pytest.raises(trash.TrashError, match="Kairo can move what is inside it, never the folder itself"):
        move(("Docs", str(desk.parent / "Downloads")))
    with pytest.raises(trash.TrashError, match="whole allowed folder"):
        move((str(desk), str(desk.parent / "Downloads")))


def test_already_there_or_not_a_folder(desk: Path) -> None:
    """F-MV-13"""
    with pytest.raises(MoveError, match="already in"):
        move(("a.txt", "."))
    with pytest.raises(MoveError, match="Not a folder"):
        move(("a.txt", "b.pdf"))


def test_the_same_item_twice_or_inside_a_moved_folder(desk: Path) -> None:
    (desk / "Docs" / "inner.txt").write_text("i")
    (desk / "Box").mkdir()
    with pytest.raises(MoveError, match="twice"):
        move(("a.txt", "Box"), ("a.txt", "Box"))
    with pytest.raises(MoveError, match="is inside .*Docs"):
        move(("Docs", "Box"), ("Docs/inner.txt", "Box"))


# ---------- Outside the Desktop: ONE card ----------


def test_moves_in_downloads_wait_for_one_card(desk: Path, downloads: Path) -> None:
    """F-MV-10: nothing moves until I approve; then all of it, journaled with the approval."""
    result = move((str(downloads / "x.pdf"), str(downloads / "PDFs")), (str(downloads / "y.pdf"), str(downloads / "PDFs")),
                  create_folders=True)
    assert result["needs_approval"] is True and result["items"] == 3  # 2 moves + 1 new folder
    assert "outside your Desktop" in result["why"] and "Nothing has been changed" in result["note"]
    assert not (downloads / "PDFs").exists()
    ticket = approvals.get(result["ticket"])
    card = approvals.describe(ticket)
    assert card.title == "Move 2 items into 1 new folder"
    assert card.lines[0] == f"New folder: {downloads / 'PDFs'}"
    assert f"From {downloads}" in card.lines and "      x.pdf   (5 bytes)" in card.lines
    outcome = approvals.approve(ticket.id, by="panel")
    assert sorted(path.name for path in (downloads / "PDFs").iterdir()) == ["x.pdf", "y.pdf"]
    assert {change.approval for change in journal.for_approval(ticket.id)} == {ticket.id}
    assert len(outcome["done"]) == 2
    assert approvals.status_text(approvals.get(ticket.id)).startswith("Approved and done. Moved x.pdf and y.pdf")


def test_dry_run_says_a_card_would_be_needed(desk: Path, downloads: Path) -> None:
    result = move((str(downloads / "x.pdf"), str(desk / "Docs")), dry_run=True)
    assert "outside your Desktop" in result["would_need_approval"]
    assert approvals.waiting() == []


def test_things_changed_before_approval(desk: Path, downloads: Path) -> None:
    """F-MV-14: a new file took the planned name, so the old card cannot run. Nothing moves."""
    result = move((str(downloads / "x.pdf"), str(desk / "Docs")))
    (desk / "Docs" / "x.pdf").write_text("new")
    with pytest.raises(ApprovalError, match="its new place changed"):
        approvals.approve(result["ticket"], by="panel")
    assert (downloads / "x.pdf").exists() and (desk / "Docs" / "x.pdf").read_text() == "new"


# ---------- Rename and new folders ----------


def test_rename_and_change_only_the_case(desk: Path) -> None:
    """F-RN-01"""
    result = files_logic.rename_file("a.txt", "notes.txt", request="q1")
    assert result["done"][0]["action"] == "rename" and (desk / "notes.txt").read_text() == "a"
    files_logic.rename_file("notes.txt", "NOTES.txt", request="q1")
    assert "NOTES.txt" in [path.name for path in desk.iterdir()]


def test_rename_never_overwrites(desk: Path) -> None:
    """F-RN-02"""
    with pytest.raises(MoveError, match="already exists.*never overwrites"):
        files_logic.rename_file("a.txt", "b.pdf", request="q1")
    assert (desk / "b.pdf").read_text() == "b"


@pytest.mark.parametrize(("name", "reason"), [
    ("a/b.txt", "characters Windows does not allow"), ("a:b.txt", "characters Windows does not allow"),
    ("CON", "Windows keeps for itself"), ("con.txt", "Windows keeps for itself"), ("", "empty"),
    ("name.", "ends with a dot"), ("..", "not a name"), ("x" * 256, "longer than 255"),
])
def test_bad_names_are_refused(desk: Path, name: str, reason: str) -> None:
    """F-RN-03"""
    with pytest.raises(MoveError, match=reason):
        files_logic.rename_file("a.txt", name, request="q1")


def test_create_folder_with_missing_parents(desk: Path) -> None:
    """F-CF-01: both folders are made and journaled, outermost first."""
    result = files_logic.create_folder("Projects/2026", request="q1")
    assert [Path(folder["path"]).name for folder in result["new_folders"]] == ["Projects", "2026"]
    assert (desk / "Projects" / "2026").is_dir()


def test_create_folder_that_exists(desk: Path) -> None:
    """F-CF-02"""
    with pytest.raises(MoveError, match="already exists"):
        files_logic.create_folder("Docs", request="q1")
    with pytest.raises(MoveError, match="A file called a.txt"):
        files_logic.create_folder("a.txt", request="q1")
    assert journal.latest() == []


def test_create_folder_in_downloads_needs_a_card(desk: Path, downloads: Path) -> None:
    """F-CF-03"""
    result = files_logic.create_folder(str(downloads / "Old"), request="q1")
    assert result["needs_approval"] is True
    assert approvals.describe(approvals.get(result["ticket"])).title == "Create 1 folder"
    assert not (downloads / "Old").exists()


# ---------- The bulk limit (BL) ----------


def test_twenty_changes_happen_at_once(desk: Path) -> None:
    """BL-01"""
    paths = make_files(desk / "Many", 20)
    result = files_logic.move_files([{"path": path, "to": str(desk / "Docs")} for path in paths], request="q1")
    assert len(result["done"]) == 20


def test_twenty_one_changes_make_one_card_with_all_of_them(desk: Path) -> None:
    """BL-02: one card that lists every item."""
    paths = make_files(desk / "Many", 21)
    result = files_logic.move_files([{"path": path, "to": str(desk / "Docs")} for path in paths], request="q1")
    assert result["needs_approval"] is True and result["items"] == 21
    assert "bulk limit" in result["why"] and "ONE call" in result["note"]
    card = approvals.describe(approvals.get(result["ticket"]))
    assert sum(line.startswith("      f") for line in card.lines) == 21
    assert not any((desk / "Docs").iterdir())


def test_the_limit_counts_across_calls_in_one_question(desk: Path) -> None:
    """BL-03: 15, then 10 more in the same question: the second call needs a card."""
    paths = make_files(desk / "Many", 25)
    first = files_logic.move_files([{"path": path, "to": str(desk / "Docs")} for path in paths[:15]], request="q1")
    second = files_logic.move_files([{"path": path, "to": str(desk / "Docs")} for path in paths[15:]], request="q1")
    assert len(first["done"]) == 15
    assert second["needs_approval"] is True and "25 things" in second["why"]


def test_a_new_question_starts_a_new_count(desk: Path) -> None:
    """BL-04"""
    paths = make_files(desk / "Many", 30)
    files_logic.move_files([{"path": path, "to": str(desk / "Docs")} for path in paths[:15]], request="q1")
    second = files_logic.move_files([{"path": path, "to": str(desk / "Docs")} for path in paths[15:]], request="q2")
    assert len(second["done"]) == 15


def test_undo_is_not_counted_and_the_count_lives_in_the_journal(desk: Path) -> None:
    """BL-05 and BL-06: undoing needs no card; a new server for the same question still sees 20."""
    paths = make_files(desk / "Many", 20)
    result = files_logic.move_files([{"path": path, "to": str(desk / "Docs")} for path in paths], request="q1")
    for done in result["done"][:5]:
        assert "restored" in files_logic.undo_change(done["change_id"])
    assert journal.count_for_request("q1") == 20
    assert move((str(desk / "Many" / "f00.txt"), "Docs"))["needs_approval"] is True


def test_changes_by_hand_use_their_own_count(desk: Path) -> None:
    """The MCP Inspector gives no question id: one is made for that server process."""
    files_logic.move_files([{"path": "a.txt", "to": "Docs"}])
    assert journal.count_for_request(files_logic.PROCESS_REQUEST) == 1


# ---------- Kill switch (D-31) ----------


def test_an_approved_move_stops_at_the_kill_switch(desk: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Like K-09: after a press, no more items are moved, and what was moved can be undone."""
    paths = make_files(desk / "Many", 3)
    real_move = moves.move

    def move_then_press(source: Path, target: Path) -> None:
        real_move(source, target)
        killswitch.stop("hotkey")

    monkeypatch.setattr(moves, "move", move_then_press)
    result = moves.run(moves.plan_moves([{"path": path, "to": str(desk / "Docs")} for path in paths]), request="q1")
    assert len(result["done"]) == 1 and len(result["failed"]) == 2
    assert all("kill switch" in item["error"] for item in result["failed"])
