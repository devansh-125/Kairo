"""Unit tests for agent/approvals.py: approval tickets (D-25). Cases AP-01 to AP-16 in docs/TEST_CASES.md.

The Recycle Bin is faked (fake_windows, tests/fakes.py) and the sandbox is a temporary folder
(write_sandbox replaces APPROVAL_ROOTS), so nothing real is ever deleted.
"""

import json
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from agent import approvals, journal, trash
from agent.approvals import ApprovalError, Ticket, approve, create, deny
from config import PROJECT_ROOT
from servers.path_safety import PathNotAllowedError, blocked_reason


def ask(*paths: str, request: str = "q1", now: datetime | None = None) -> Ticket:
    """What delete_files does: ask for a ticket to delete these paths."""
    return create("delete", {"paths": list(paths)}, request=request, now=now)


# ---------- Asking changes nothing ----------


def test_asking_only_makes_a_ticket(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-01: the exact plan is stored with exact full paths; nothing is deleted or journaled."""
    ticket = ask("Docs/notes.txt")
    notes = str(write_sandbox / "Docs" / "notes.txt")
    assert (ticket.status, ticket.request, ticket.action) == ("waiting", "q1", "delete")
    assert ticket.arguments == {"paths": [notes]}  # the full path, never just "Docs/notes.txt"
    [item] = ticket.plan["items"]
    assert (item["path"], item["kind"], item["size_bytes"], item["place"]) == (notes, "file", 5, "recycle_bin")
    assert ticket.expires - ticket.created == timedelta(minutes=10)
    assert (write_sandbox / "Docs" / "notes.txt").exists()
    assert journal.latest() == [] and list(fake_windows["bin"].iterdir()) == []


# ---------- Deciding ----------


def test_approve_runs_exactly_the_plan(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-02: after my OK, both files go to the Recycle Bin, the journal knows, the ticket is closed."""
    ticket = ask("Docs/notes.txt", "Docs/plan.txt")
    result = approve(ticket.id, by="panel")
    assert not (write_sandbox / "Docs" / "notes.txt").exists() and not (write_sandbox / "Docs" / "plan.txt").exists()
    first, second = result["done"]
    assert journal.get(first["change_id"]).old_path == write_sandbox / "Docs" / "notes.txt"
    closed = approvals.get(ticket.id)
    assert (closed.status, closed.decided_by) == ("done", "panel")
    assert approvals.status_text(closed) == (f"Approved and done. notes.txt and plan.txt went to the Recycle Bin "
                                             f"(undo numbers {first['change_id']}, {second['change_id']}).")


def test_saying_no_changes_nothing_for_good(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-03: refused means nothing runs, and the ticket can never be approved later."""
    ticket = ask("Docs/notes.txt")
    deny(ticket.id, by="terminal")
    assert (write_sandbox / "Docs" / "notes.txt").exists()
    assert approvals.get(ticket.id).status == "denied"
    with pytest.raises(ApprovalError, match="already said no"):
        approve(ticket.id, by="panel")


def test_a_ticket_works_only_once(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-04: a double click, or a second window, can never run it twice."""
    ticket = ask("Docs/notes.txt")
    approve(ticket.id, by="panel")
    with pytest.raises(ApprovalError, match="already used"):
        approve(ticket.id, by="terminal")
    with pytest.raises(ApprovalError, match="already used"):
        deny(ticket.id, by="terminal")
    assert len(journal.latest()) == 1


def test_an_old_ticket_expires(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-05: after 10 minutes without a decision, it can never run."""
    fresh = ask("Docs/plan.txt", now=datetime.now() - timedelta(minutes=9))
    old = ask("Docs/notes.txt", now=datetime.now() - timedelta(minutes=11))
    assert [ticket.id for ticket in approvals.waiting()] == [fresh.id]
    with pytest.raises(ApprovalError, match="expired"):
        approve(old.id, by="panel")
    assert (write_sandbox / "Docs" / "notes.txt").exists()
    assert approvals.get(old.id).status == "expired"


def grow(root: Path, windows: dict) -> None:
    (root / "Docs" / "notes.txt").write_text("much longer than before")


def fill_the_bin(root: Path, windows: dict) -> None:
    windows["settings"] = (0, False)  # the Recycle Bin can no longer keep it: it would go to Kairo's trash


def remove(root: Path, windows: dict) -> None:
    (root / "Docs" / "notes.txt").unlink()


def add_a_file(root: Path, windows: dict) -> None:
    (root / "Docs" / "new.txt").write_text("x")


@pytest.mark.parametrize(("path", "change", "reason"), [
    ("Docs/notes.txt", grow, "its size changed"),
    ("Docs/notes.txt", fill_the_bin, "where it would go changed"),
    ("Docs/notes.txt", remove, "Not found"),
    ("Docs", add_a_file, "how many files it holds"),
])
def test_anything_changed_means_ask_again(write_sandbox: Path, fake_windows: dict, path: str,
                                          change: Callable[[Path, dict], None], reason: str) -> None:
    """AP-06: a fresh dry run must give exactly the plan I approved. Otherwise nothing runs."""
    ticket = ask(path)
    change(write_sandbox, fake_windows)
    with pytest.raises(ApprovalError, match=reason):
        approve(ticket.id, by="panel")
    assert journal.latest() == [] and list(fake_windows["bin"].iterdir()) == []
    assert approvals.get(ticket.id).status == "changed"


# ---------- What can never get a ticket ----------


@pytest.mark.parametrize(("paths", "error", "reason"), [
    ([], ApprovalError, "at least one path"),
    ("Docs/notes.txt", ApprovalError, "at least one path"),                 # one string, not a list
    ([f"file{number}.txt" for number in range(20_001)], ApprovalError, "At most 20,000"),  # D-28
    (["."], trash.TrashError, "whole allowed folder"),                       # the whole sandbox
    (["Docs/ghost.txt"], trash.TrashError, "Not found"),
    ([r"C:\Windows\notepad.exe"], PathNotAllowedError, "Refused"),
    ([str(PROJECT_ROOT / "config.py")], PathNotAllowedError, "Refused"),     # Kairo's own rules
    (["Docs", "Docs/notes.txt"], ApprovalError, "inside"),                   # would be deleted twice
])
def test_refused_requests_make_no_ticket(write_sandbox: Path, fake_windows: dict, paths: object,
                                         error: type, reason: str) -> None:
    """AP-07: the AI gets a clear reason, and there is nothing to approve."""
    with pytest.raises(error, match=reason):
        create("delete", {"paths": paths})
    assert approvals.waiting() == []


def test_the_same_item_twice_counts_once(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-08: a relative path and the same full path in other letter case are one item."""
    ticket = ask("Docs/notes.txt", str(write_sandbox / "DOCS" / "NOTES.TXT"))
    assert len(ticket.plan["items"]) == 1


def test_only_kairos_own_windows_can_decide(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-09: approvals come from the panel or the terminal, nothing else; unknown things are refused."""
    ticket = ask("Docs/notes.txt")
    with pytest.raises(ValueError, match="Only these can approve"):
        approve(ticket.id, by="model")
    with pytest.raises(ApprovalError, match="no DANGEROUS action"):
        create("format_disk", {})
    with pytest.raises(ApprovalError, match="no approval number 99"):
        approve(99, by="panel")
    assert approvals.get(ticket.id).status == "waiting"


def test_tickets_live_where_kairo_cannot_reach(monkeypatch: pytest.MonkeyPatch) -> None:
    """AP-10: the real tickets are in AppData: outside the repo, and blocked for Kairo's tools."""
    monkeypatch.delenv("KAIRO_DATA_DIR")
    assert not approvals.ticket_file().is_relative_to(PROJECT_ROOT)
    assert blocked_reason(approvals.ticket_file()) is not None


# ---------- Each window, and the AI ----------


def test_each_question_sees_only_its_own_tickets(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-11: the panel and the terminal never show each other's tickets."""
    first = ask("Docs/notes.txt", request="question-1")
    second = ask("Docs/plan.txt", request="question-2")
    assert [ticket.id for ticket in approvals.waiting(request="question-1")] == [first.id]
    assert [ticket.id for ticket in approvals.waiting()] == [first.id, second.id]


def test_the_ai_is_told_what_happened_once(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-12: decided tickets become Kairo's notes before my next question, exactly once."""
    approved, refused, waiting = ask("Docs/notes.txt"), ask("Docs/plan.txt"), ask("Docs")
    approvals.link_to_conversation("q1", "session-1")
    approve(approved.id, by="panel")
    deny(refused.id, by="panel")
    news = approvals.news_for("session-1")
    assert [ticket.id for ticket in news] == [approved.id, refused.id]  # a waiting one is not news yet
    text = approvals.with_notes("and now?", news)
    assert text.startswith(f"[Kairo: approval {approved.id} (delete 1 item): Approved and done. notes.txt went to")
    assert f"[Kairo: approval {refused.id} (delete 1 item): Refused, so nothing was changed.]" in text
    assert text.endswith("\n\nand now?")
    approvals.mark_reported([ticket.id for ticket in news])
    assert approvals.news_for("session-1") == []
    assert approvals.with_notes("hi", []) == "hi"
    assert approvals.get(waiting.id).status == "waiting"


# ---------- Doing it ----------


def test_one_failure_does_not_stop_the_others(write_sandbox: Path, fake_windows: dict,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """AP-13: a locked file is reported; the other item is still deleted."""
    fake_send = trash.send_to_recycle_bin

    def plan_is_locked(paths: list[Path]) -> None:  # like Windows: it moves what it can, then fails
        fake_send([path for path in paths if path.name != "plan.txt"])
        if any(path.name == "plan.txt" for path in paths):
            raise trash.TrashError("Windows could not move all 2 items to the Recycle Bin (error 32).")

    monkeypatch.setattr(trash, "send_to_recycle_bin", plan_is_locked)
    ticket = ask("Docs/notes.txt", "Docs/plan.txt")
    result = approve(ticket.id, by="panel")
    assert [Path(item["path"]).name for item in result["done"]] == ["notes.txt"]
    assert [Path(item["path"]).name for item in result["failed"]] == ["plan.txt"]
    assert (write_sandbox / "Docs" / "plan.txt").exists()
    assert "Not deleted: plan.txt (Windows could not move" in approvals.status_text(approvals.get(ticket.id))


def test_decisions_are_logged_with_who_decided(write_sandbox: Path, fake_windows: dict,
                                              temporary_activity_log: Path) -> None:
    """AP-14: the log says what happened and who decided, never what is inside the file."""
    (write_sandbox / "Docs" / "notes.txt").write_text("TOP SECRET")
    ticket = ask("Docs/notes.txt")
    approve(ticket.id, by="terminal")
    log_text = temporary_activity_log.read_text(encoding="utf-8")
    line = [json.loads(text) for text in log_text.splitlines() if '"approval"' in text][-1]
    assert (line["ticket"], line["action"], line["status"], line["by"]) == (ticket.id, "delete", "done", "terminal")
    assert "notes.txt went to the Recycle Bin" in line["summary"]
    assert "TOP SECRET" not in log_text


def test_a_group_bigger_than_the_recycle_bin_is_refused(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-18 (D-28): when the Recycle Bin goes over its limit, Windows erases its OLDEST items for good,
    so a group bigger than the bin would erase part of itself. Each file fits alone; together they do not."""
    fake_windows["settings"] = (1, False)  # a 1 MB Recycle Bin
    for name in ("a.bin", "b.bin"):
        (write_sandbox / name).write_bytes(b"x" * 600_000)
    with pytest.raises(ApprovalError, match="more than the Recycle Bin on"):
        ask("a.bin", "b.bin")
    assert ask("a.bin").plan["items"][0]["place"] == "recycle_bin"  # one alone is fine


def test_a_big_delete_is_one_card_and_one_short_sentence(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-19 (D-28): 30 files: one line per file on the card; the outcome is one short sentence;
    the AI's note says how to put them all back."""
    shots = write_sandbox / "Shots"
    shots.mkdir()
    for number in range(30):
        (shots / f"shot{number:02}.png").write_bytes(b"x")
    ticket = ask(*(f"Shots/shot{number:02}.png" for number in range(30)))
    description = approvals.describe(ticket)
    assert description.lines[:3] == ["Total: 30 items, 30 bytes, all to the Windows Recycle Bin",
                                      f"In {shots} (30 items):", "      shot00.png   (1 byte)"]
    assert len(description.lines) == 32
    numbers = [item["change_id"] for item in approve(ticket.id, by="panel")["done"]]
    assert approvals.status_text(approvals.get(ticket.id)) == (
        f"Approved and done. 30 items went to the Recycle Bin (undo numbers {min(numbers)} to {max(numbers)}).")
    approvals.link_to_conversation("q1", "session-1")
    note = approvals.with_notes("all good?", approvals.news_for("session-1"))
    assert f"call undo_change with approval={ticket.id}" in note


def test_after_my_turn_in_chrome_the_ai_hears_it_too() -> None:
    """AP-35 (found 2026-11-30): a done hand-over has no list of files ("done": True), and its note
    crashed the next question, so the chat stayed on "Wait...". Now it is one plain line."""
    ticket = create("browser_handoff", {"task": "log in to LinkedIn", "tab": 1}, request="q1")
    approve(ticket.id, by="panel")
    approvals.link_to_conversation("q1", "session-1")
    note = approvals.with_notes("go on", approvals.news_for("session-1"))
    assert note.startswith(f"[Kairo: approval {ticket.id} (") and note.endswith("]\n\ngo on")
    assert "undo_change" not in note


# ---------- In words ----------


def test_the_card_text_comes_from_the_plan(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-15: a folder on a drive without a Recycle Bin: Kairo's trash, with the reason, size and files."""
    fake_windows["type"] = 2  # like a USB stick
    description = approvals.describe(ask("Docs"))
    assert description.title == "Delete 1 item"
    assert description.lines[0] == "Docs   (folder, 2 files, 9 bytes)"
    assert description.lines[1].strip() == str(write_sandbox / "Docs")
    assert "→ Kairo's trash for 24 hours, because" in description.lines[2]
    assert "not a fixed drive" in description.lines[2]
    assert "removes items for good after 24 hours" in description.footer


@pytest.mark.parametrize(("size", "text"), [(1, "1 byte"), (900, "900 bytes"), (3_500_000, "3.3 MB"),
                                            (5 * 1024**4, "5,120.0 GB")])
def test_sizes_in_words(size: int, text: str) -> None:
    """AP-16"""
    assert approvals._bytes_text(size) == text
