"""Approval tickets: how Kairo asks me before a DANGEROUS action (D-25).

Layer 3 (safety). The model can never approve, and my approval never travels through it:
1. A DANGEROUS tool does not act. It calls create(), which makes the exact plan with a dry
   run (nothing changes) and stores it as a ticket "waiting" for me.
2. Kairo's own window (the panel's card, or the terminal) shows the plan FROM THE TICKET,
   never the AI's words, so I approve exactly what will run.
3. Only my click or my typed "yes" calls approve() or deny(). No MCP tool can.
4. approve() runs the action here, inside Kairo's window, and only if the ticket is still
   waiting (each ticket works once), has not expired (APPROVAL_MINUTES), and a fresh dry
   run gives exactly the same plan. If anything changed, Kairo must ask again.
Tickets live in %LOCALAPPDATA%\\Kairo\\approvals.db, which Kairo's tools can never open.
A new kind of action that needs my OK (uninstalling a program, D-55) = one more entry in ACTIONS. Since D-64 only
delete, uninstall, a browser click that deletes, and typing into Kairo's own code make new tickets; the other
kinds stay, so a card made just before that change can still be shown and decided.
Tests: AP-01 to AP-19 in TEST_CASES.md.
"""

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from agent import (
    browser_actions,
    journal,
    killswitch,
    memory,
    moves,
    trash,
    typing_actions,
    uninstall_actions,
)
from agent.activity_log import log_event
from config import APPROVAL_MINUTES, TRASH_KEEP_HOURS

# What a tool tells the AI when it made a card instead of acting.
CARD_NOTE = ("Nothing has been done yet. The user sees exactly this on a card in Kairo's window and approves or "
             "refuses it there. You cannot approve it. Tell the user in one short sentence what waits for their OK.")

# Where my approval can come from (later also Telegram and my voice PIN). Never the model,
# and never text inside a file, an email or a web page.
APPROVERS = ("panel", "terminal")

# The most items one approval may cover. Every one of them is listed on the card. delete_matching
# picks thousands by a rule (D-28), so 3,900 old screenshots are ONE approval, not 39.
MAX_ITEMS = 20_000

# Up to this many items, the card shows each with its full path; more are listed one per line.
DETAILED_ITEMS = 10

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created    TEXT NOT NULL,      -- when Kairo asked
    expires    TEXT NOT NULL,      -- after this it can never be approved
    request    TEXT NOT NULL,      -- the question that asked for it, so each window shows its own
    session    TEXT,               -- the conversation, so the AI can be told what I decided
    action     TEXT NOT NULL,      -- "delete" (later "send_email", ...)
    arguments  TEXT NOT NULL,      -- JSON: exactly what will run
    plan       TEXT NOT NULL,      -- JSON: the dry run I am shown, and approve
    status     TEXT NOT NULL,      -- waiting, running, done, denied, expired, changed, failed, stopped
    decided    TEXT,               -- when I approved or refused
    decided_by TEXT,               -- "panel" or "terminal"
    result     TEXT,               -- JSON: what happened, or why not
    reported   INTEGER NOT NULL DEFAULT 0   -- 1 once the AI has been told what happened
)
"""

NOT_WAITING = {
    "running": "Kairo is doing this right now.",
    "done": "This approval was already used. Each approval works only once.",
    "denied": "You already said no to this, so nothing was changed.",
    "expired": f"This approval expired after {APPROVAL_MINUTES} minutes, so nothing was changed. Ask Kairo again.",
    "changed": "This approval was closed because things changed. Ask Kairo again.",
    "failed": "This approval was already tried, and it failed.",
    "stopped": "This approval was cancelled by the kill switch, so nothing was changed. Ask Kairo again.",
}

# For "things changed since Kairo asked": which part of an item's plan changed.
CHANGE_WORDS = {"size_bytes": "its size", "files": "how many files it holds", "place": "where it would go",
                "kind": "its type", "to": "its new place"}


class ApprovalError(ValueError):
    """An approval that cannot go ahead (expired, already used, things changed). Written for me."""


@dataclass
class Ticket:
    """One request for my approval."""

    id: int
    created: datetime
    expires: datetime
    request: str
    action: str
    arguments: dict[str, Any]
    plan: dict[str, Any]
    status: str
    decided_by: str | None
    result: dict[str, Any] | None


@dataclass
class Description:
    """What the card and the terminal show: a title, the whole plan line by line, and a footer."""

    title: str
    lines: list[str]
    footer: str


@dataclass(frozen=True)
class Action:
    """One kind of DANGEROUS action, as four plain functions:
    prepare: check the arguments and make the plan with a dry run -> (exact arguments, plan). Changes nothing.
    run: do it (with the ticket's number, for the journal). Only approve() ever calls this.
    describe: the plan in words. outcome: the result in words.
    """

    prepare: Callable[[dict[str, Any], list[Path] | None], tuple[dict[str, Any], dict[str, Any]]]
    run: Callable[[dict[str, Any], list[Path] | None, int], dict[str, Any]]
    describe: Callable[[dict[str, Any]], Description]
    outcome: Callable[[dict[str, Any]], str]


# ---------- Asking ----------


def create(action: str, arguments: dict[str, Any], request: str = "",
           allowed_roots: list[Path] | None = None, now: datetime | None = None) -> Ticket:
    """Make the plan with a dry run (nothing changes) and store it as a ticket waiting for me.

    A refused path or a bad argument raises here, so the AI gets the reason and no ticket is made.
    """
    if killswitch.is_stopped():
        raise ApprovalError(killswitch.message())
    exact, plan = _action(action).prepare(arguments, allowed_roots)
    created = now or datetime.now()
    with closing(_connect()) as database, database:
        cursor = database.execute(
            "INSERT INTO tickets (created, expires, request, action, arguments, plan, status) "
            "VALUES (?, ?, ?, ?, ?, ?, 'waiting')",
            (_iso(created), _iso(created + timedelta(minutes=APPROVAL_MINUTES)), request, action,
             json.dumps(exact), json.dumps(plan)))
        ticket_id = int(cursor.lastrowid or 0)
    return _load(ticket_id)


def get(ticket_id: int) -> Ticket | None:
    with closing(_connect()) as database:
        row = database.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
    return _to_ticket(row) if row else None


def waiting(request: str | None = None, now: datetime | None = None) -> list[Ticket]:
    """Tickets still waiting for me, oldest first: all of them, or only those one question made."""
    expire_old(now)
    query, values = "SELECT * FROM tickets WHERE status = 'waiting'", ()
    if request is not None:
        query, values = query + " AND request = ?", (request,)
    with closing(_connect()) as database:
        rows = database.execute(query + " ORDER BY id", values).fetchall()
    return [_to_ticket(row) for row in rows]


def expire_old(now: datetime | None = None) -> None:
    """Waiting tickets older than APPROVAL_MINUTES expire, and tickets made before the latest press of
    the kill switch are cancelled (D-31): neither can ever be approved any more."""
    last_stop = killswitch.state().last_stop
    with closing(_connect()) as database, database:
        closed = database.execute(
            "UPDATE tickets SET status = 'expired' WHERE status = 'waiting' AND expires <= ? RETURNING id",
            (_iso(now or datetime.now()),)).fetchall()
        if last_stop is not None:
            closed += database.execute(
                "UPDATE tickets SET status = 'stopped' WHERE status = 'waiting' AND created <= ? RETURNING id",
                (_iso(last_stop),)).fetchall()
    for row in closed:
        _log(_load(row["id"]), None)


# ---------- Deciding: only Kairo's own window calls these, after my click or my typed "yes" ----------


def approve(ticket_id: int, by: str, allowed_roots: list[Path] | None = None,
            now: datetime | None = None) -> dict[str, Any]:
    """I approved: run exactly the plan I was shown. Refused if expired, already used, or anything changed."""
    ticket = _decide(ticket_id, by, "running", now)  # waiting -> running happens once, even with a double click
    action = _action(ticket.action)
    try:
        exact, fresh_plan = action.prepare(ticket.arguments, allowed_roots)
        if _as_json(fresh_plan) != ticket.plan:
            raise ApprovalError(_what_changed(ticket.plan, fresh_plan))
    except (ValueError, OSError) as error:  # gone, refused now, or a different plan
        closed = _finish(ticket, "changed", {"error": str(error)})
        raise ApprovalError(f"{status_text(closed)} Ask Kairo again.") from error
    try:
        result = action.run(exact, allowed_roots, ticket.id)
    except Exception as error:  # anything unexpected is still recorded, so a ticket never stays "running"
        failed = _finish(ticket, "failed", {"error": str(error)})
        raise ApprovalError(status_text(failed)) from error
    _finish(ticket, "done", result)
    return result


def deny(ticket_id: int, by: str, now: datetime | None = None) -> None:
    """I said no: nothing runs, and this ticket can never be approved later."""
    _log(_decide(ticket_id, by, "denied", now), by)


# ---------- Telling the AI what I decided ----------


def link_to_conversation(request: str, session: str) -> None:
    """Remember which conversation a question's tickets belong to (brain.py, after each answer)."""
    with closing(_connect()) as database, database:
        database.execute("UPDATE tickets SET session = ? WHERE request = ?", (session, request))


def news_for(session: str, now: datetime | None = None) -> list[Ticket]:
    """This conversation's tickets that were decided (or expired), which the AI has not been told about."""
    expire_old(now)
    with closing(_connect()) as database:
        rows = database.execute(
            "SELECT * FROM tickets WHERE session = ? AND reported = 0 AND status NOT IN ('waiting', 'running') "
            "ORDER BY id", (session,)).fetchall()
    return [_to_ticket(row) for row in rows]


def mark_reported(ticket_ids: list[int]) -> None:
    with closing(_connect()) as database, database:
        database.executemany("UPDATE tickets SET reported = 1 WHERE id = ?", [(ticket_id,) for ticket_id in ticket_ids])


def with_notes(question: str, tickets: list[Ticket]) -> str:
    """Put Kairo's notes before my next question, so the AI knows what happened to what it asked for."""
    if not tickets:
        return question
    return "\n".join(_note(ticket) for ticket in tickets) + f"\n\n{question}"


def _note(ticket: Ticket) -> str:
    """One line for the AI about one approval. After a big delete it also says how to undo all of it."""
    note = f"[Kairo: approval {ticket.id} ({describe(ticket).title.lower()}): {status_text(ticket)}"
    changed = (ticket.result or {}).get("done")  # a list of files; a hand-over's is just True (DEVLOG 2026-11-30)
    if ticket.status == "done" and isinstance(changed, list) and len(changed) > 1:
        note += f" To put them all back, call undo_change with approval={ticket.id}."
    return note + "]"


# ---------- In words: the same text on the card, in the terminal and in the AI's notes ----------


def describe(ticket: Ticket) -> Description:
    return _action(ticket.action).describe(ticket.plan)


def status_text(ticket: Ticket) -> str:
    """What happened to a ticket, in a sentence or two."""
    error = (ticket.result or {}).get("error", "")
    if ticket.status == "done":
        return "Approved and done. " + _action(ticket.action).outcome(ticket.result or {})
    return {
        "waiting": "Waiting for approval.",
        "running": "Approved. Kairo is doing it now.",
        "denied": "Refused, so nothing was changed.",
        "expired": f"Not decided within {APPROVAL_MINUTES} minutes, so it expired and nothing was changed.",
        "changed": f"Approved, but not done, because things changed since Kairo asked ({error}). "
                   "Nothing was changed.",
        "failed": f"Approved, but something went wrong ({error}). Check recent changes to see what was done.",
        "stopped": "Cancelled by the kill switch, so nothing was changed.",
    }.get(ticket.status, ticket.status)


# ---------- The DANGEROUS actions Kairo knows ----------


def _prepare_delete(arguments: dict[str, Any], roots: list[Path] | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Check every path and plan where each item would go (Recycle Bin or Kairo's trash). Changes nothing."""
    paths = arguments.get("paths")
    if not isinstance(paths, list) or not paths or not all(isinstance(path, str) for path in paths):
        raise ApprovalError("Give at least one path to delete.")
    if len(paths) > MAX_ITEMS:
        raise ApprovalError(f"At most {MAX_ITEMS:,} items in one approval. Ask for the rest in a second one.")
    items: dict[str, dict[str, Any]] = {}
    for path in paths:
        item = trash.delete(path, dry_run=True, allowed_roots=roots)  # the same gate and checks as a real delete
        del item["dry_run"]
        items.setdefault(os.path.normcase(item["path"]), item)  # the same file named twice counts once
    plan_items = list(items.values())
    _refuse_nested(plan_items)
    _refuse_more_than_the_bin_holds(plan_items)
    exact: dict[str, Any] = {"paths": [item["path"] for item in plan_items]}
    plan: dict[str, Any] = {"items": plan_items}
    if isinstance(arguments.get("about"), dict):  # how Kairo chose the files (delete_matching), for the card
        exact["about"] = plan["about"] = arguments["about"]
    return exact, plan


def _run_delete(arguments: dict[str, Any], roots: list[Path] | None, ticket_id: int) -> dict[str, Any]:
    """Delete every item. The Recycle Bin gets them in big groups, so thousands take a minute, not an
    hour (D-28). One that fails (a file open in another program) never stops the others."""
    return trash.delete_many(arguments["paths"], allowed_roots=roots, approval=ticket_id)


def _describe_delete(plan: dict[str, Any]) -> Description:
    items = plan["items"]
    about = _about_lines(plan.get("about") or {})
    if len(items) <= DETAILED_ITEMS:
        lines = about + _detailed_lines(items)
    else:
        total, *listing = _compact_lines(items)
        lines = [total, *about, *listing]  # the total first: how much, and where it all goes
    footer = "Kairo can put everything back later (undo)."
    if any(item["place"] == "kairo_trash" for item in items):
        footer += f" Kairo's trash removes items for good after {TRASH_KEEP_HOURS} hours."
    return Description(f"Delete {_count(len(items), 'item')}", lines, footer)


def _detailed_lines(items: list[dict[str, Any]]) -> list[str]:
    """A few items: each one with its full path and where it goes."""
    lines: list[str] = []
    for item in items:
        lines.append(f"{Path(item['path']).name}   ({_size_words(item)})")
        lines.append(f"      {item['path']}")
        if item["place"] == "recycle_bin":
            lines.append("      → Windows Recycle Bin")
        else:
            lines.append(f"      → Kairo's trash for {item['kept_for_hours']} hours, because {item['why']}")
    return lines


def _compact_lines(items: list[dict[str, Any]]) -> list[str]:
    """Many items (D-28): the total, then every item on one short line, grouped by folder."""
    in_bin = sum(item["place"] == "recycle_bin" for item in items)
    where = ("all to the Windows Recycle Bin" if in_bin == len(items) else
             f"{in_bin:,} to the Windows Recycle Bin, {len(items) - in_bin:,} to Kairo's trash for "
             f"{TRASH_KEEP_HOURS} hours")
    lines = [f"Total: {_count(len(items), 'item')}, {_bytes_text(sum(item['size_bytes'] for item in items))}, {where}"]
    by_folder: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        by_folder.setdefault(str(Path(item["path"]).parent), []).append(item)
    for folder, group in by_folder.items():
        lines.append(f"In {folder} ({_count(len(group), 'item')}):")
        for item in group:
            exception = "" if item["place"] == "recycle_bin" else f"   → Kairo's trash, because {item['why']}"
            lines.append(f"      {Path(item['path']).name}   ({_size_words(item)}){exception}")
    return lines


def _about_lines(about: dict[str, Any]) -> list[str]:
    """How Kairo chose the files (delete_matching): the rule, what is kept, what was skipped."""
    lines = []
    if about.get("rule"):
        lines.append(f"Rule: {about['rule']}")
    kept_count = about.get("kept_count", 0)
    if kept_count:
        names = about.get("kept", [])
        more = f" and {kept_count - len(names):,} more" if kept_count > len(names) else ""
        lines.append(f"Kept, never deleted ({kept_count:,}): {', '.join(names)}{more}")
    if about.get("skipped"):
        lines.append(f"Skipped: {about['skipped']}")
    return lines


def _delete_outcome(result: dict[str, Any]) -> str:
    """Like 'notes.txt went to the Recycle Bin (undo number 12).' Thousands of items stay one short line."""
    sentences = []
    done = result.get("done", [])
    for place, words in (("recycle_bin", "the Recycle Bin"),
                         ("kairo_trash", f"Kairo's trash for {TRASH_KEEP_HOURS} hours")):
        moved = [item for item in done if item["place"] == place]
        if moved:
            numbers = _undo_numbers([item["change_id"] for item in moved])
            sentences.append(f"{_names(moved)} went to {words} ({numbers}).")
    failed = result.get("failed", [])
    if failed:
        shown = "; ".join(f"{Path(item['path']).name} ({item['error']})" for item in failed[:5])
        more = f"; and {len(failed) - 5:,} more" if len(failed) > 5 else ""
        sentences.append(f"Not deleted: {shown}{more}")
    return " ".join(sentences) or "Nothing was deleted."


# Moves, renames and new folders (D-32): before D-64 they needed a card outside my Desktop or past the bulk limit.
# Each "prepare" is the planner from agent/moves.py; "run" plans again (approve() has just checked
# that the plan is unchanged) and does it, journaled with this ticket's number.

def _planner(make_plan: Callable[..., dict[str, Any]], *names: str) -> Callable[..., tuple[dict[str, Any], dict[str, Any]]]:
    """prepare() for one kind of change: keep only the arguments it takes, and make the plan."""
    def prepare(arguments: dict[str, Any], roots: list[Path] | None) -> tuple[dict[str, Any], dict[str, Any]]:
        exact = {name: arguments.get(name) for name in names if name in arguments}
        return exact, make_plan(*(exact.get(name) for name in names), allowed_roots=roots)
    return prepare


def _change_runner(prepare: Callable[..., tuple[dict[str, Any], dict[str, Any]]]) -> Callable[..., dict[str, Any]]:
    def run(arguments: dict[str, Any], roots: list[Path] | None, ticket_id: int) -> dict[str, Any]:
        _exact, plan = prepare(arguments, roots)
        return moves.run(plan, approval=ticket_id, allowed_roots=roots)
    return run


def _describe_changes(plan: dict[str, Any]) -> Description:
    """New folders first, then each move grouped by where it comes from and goes to, then renames."""
    folders, items = plan["folders"], plan["items"]
    lines = [f"New folder: {folder}" for folder in folders]
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in (item for item in items if item["action"] == "move"):
        groups.setdefault((str(Path(item["path"]).parent), str(Path(item["to"]).parent)), []).append(item)
    for (source, target), group in groups.items():
        lines.append(f"From {source}")
        lines.append(f"  into {target} ({_count(len(group), 'item')}):")
        lines += [f"      {_change_words(item)}" for item in group]
    for item in (item for item in items if item["action"] == "rename"):
        lines.append(f"{_change_words(item)}   in {Path(item['path']).parent}")
    return Description(_changes_title(plan), lines, "Nothing is overwritten. Kairo can put everything back later (undo).")


def _changes_title(plan: dict[str, Any]) -> str:
    """'Move 37 items', 'Rename 1 item', 'Create 2 folders', 'Move 12 items into 3 new folders'."""
    moved = sum(item["action"] == "move" for item in plan["items"])
    renamed = len(plan["items"]) - moved
    folders = len(plan["folders"])
    if moved:
        return f"Move {_count(moved, 'item')}" + (f" into {_count(folders, 'new folder')}" if folders else "")
    if renamed:
        return f"Rename {_count(renamed, 'item')}"
    return f"Create {_count(folders, 'folder')}"


def _change_words(item: dict[str, Any]) -> str:
    """'a.pdf   (12.0 KB)', 'a.pdf → a (1).pdf   (12.0 KB)' when the name had to change."""
    old, new = Path(item["path"]).name, Path(item["to"]).name
    name = old if old == new else f"{old} → {new}"
    return f"{name}   ({_size_words(item)})"


def _changes_outcome(result: dict[str, Any]) -> str:
    """Like 'Moved 37 items (undo numbers 210 to 246). Made 1 new folder (undo number 209).'"""
    sentences = []
    for action, verb in (("move", "Moved"), ("rename", "Renamed")):
        done = [item for item in result.get("done", []) if item["action"] == action]
        if done:
            sentences.append(f"{verb} {_names(done)} ({_undo_numbers([item['change_id'] for item in done])}).")
    folders = result.get("new_folders", [])
    if folders:
        sentences.append(f"Made {_count(len(folders), 'new folder')} "
                         f"({_undo_numbers([folder['change_id'] for folder in folders])}).")
    failed = result.get("failed", [])
    if failed:
        shown = "; ".join(f"{Path(item['path']).name} ({item['error']})" for item in failed[:5])
        more = f"; and {len(failed) - 5:,} more" if len(failed) > 5 else ""
        sentences.append(f"Not done: {shown}{more}")
    return " ".join(sentences) or "Nothing was changed."


_prepare_move = _planner(moves.plan_moves, "moves", "create_folders")
_prepare_rename = _planner(moves.plan_rename, "path", "new_name")
_prepare_new_folder = _planner(moves.plan_new_folder, "path")

ACTIONS: dict[str, Action] = {
    "delete": Action(prepare=_prepare_delete, run=_run_delete, describe=_describe_delete, outcome=_delete_outcome),
    "move": Action(prepare=_prepare_move, run=_change_runner(_prepare_move), describe=_describe_changes,
                   outcome=_changes_outcome),
    "rename": Action(prepare=_prepare_rename, run=_change_runner(_prepare_rename), describe=_describe_changes,
                     outcome=_changes_outcome),
    "create_folder": Action(prepare=_prepare_new_folder, run=_change_runner(_prepare_new_folder),
                            describe=_describe_changes, outcome=_changes_outcome),
    # My own Chrome (D-36, D-37): one browser action that needs my card, and "your turn in Chrome".
    "browser": Action(prepare=browser_actions.prepare, run=browser_actions.run,
                      describe=lambda plan: Description(*browser_actions.describe(plan)),
                      outcome=browser_actions.outcome),
    "browser_handoff": Action(prepare=browser_actions.prepare_handoff, run=browser_actions.run_handoff,
                              describe=lambda plan: Description(*browser_actions.describe_handoff(plan)),
                              outcome=browser_actions.outcome_handoff),
    # Typing into any window at its cursor (D-47): Enter, a line break, or private data in the chat.
    "type_text": Action(prepare=typing_actions.prepare, run=typing_actions.run,
                        describe=lambda plan: Description(*typing_actions.describe(plan)),
                        outcome=typing_actions.outcome),
    # Uninstalling one program with Windows' own uninstaller (D-55): always a card.
    "uninstall": Action(prepare=uninstall_actions.prepare, run=uninstall_actions.run,
                        describe=lambda plan: Description(*uninstall_actions.describe(plan)),
                        outcome=uninstall_actions.outcome),
    # Remembering a fact after the chat read a file or a page (D-61): memory poisoning.
    "remember": Action(prepare=memory.prepare, run=memory.run,
                       describe=lambda plan: Description(*memory.describe(plan)), outcome=memory.outcome),
}


# ---------- Helpers ----------


def ticket_file() -> Path:
    return journal.data_dir() / "approvals.db"


def _connect() -> sqlite3.Connection:
    """Open the tickets database, creating the folder and the table the first time."""
    ticket_file().parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(ticket_file())
    database.row_factory = sqlite3.Row
    database.execute(SCHEMA)
    return database


def _action(name: str) -> Action:
    if name not in ACTIONS:
        raise ApprovalError(f"Kairo has no DANGEROUS action called '{name}'.")
    return ACTIONS[name]


def _decide(ticket_id: int, by: str, new_status: str, now: datetime | None) -> Ticket:
    """waiting -> running (approved) or denied. Only one decision ever wins, even across two windows."""
    if by not in APPROVERS:
        raise ValueError(f"Only these can approve: {', '.join(APPROVERS)}.")
    if new_status == "running" and killswitch.is_stopped():
        raise ApprovalError(killswitch.message())
    expire_old(now)
    with closing(_connect()) as database, database:
        decided = database.execute(
            "UPDATE tickets SET status = ?, decided = ?, decided_by = ? WHERE id = ? AND status = 'waiting'",
            (new_status, _iso(now or datetime.now()), by, ticket_id)).rowcount
    ticket = _load(ticket_id)
    if not decided:
        raise ApprovalError(NOT_WAITING.get(ticket.status, "This approval is closed."))
    return ticket


def _finish(ticket: Ticket, status: str, result: dict[str, Any]) -> Ticket:
    with closing(_connect()) as database, database:
        database.execute("UPDATE tickets SET status = ?, result = ? WHERE id = ?",
                         (status, json.dumps(result), ticket.id))
    finished = _load(ticket.id)
    _log(finished, finished.decided_by)
    return finished


def _log(ticket: Ticket, by: str | None) -> None:
    """One line in the activity log: what happened and who decided. Paths only, never file contents."""
    log_event("approval", ticket=ticket.id, action=ticket.action, status=ticket.status, by=by,
              summary=status_text(ticket))


def _load(ticket_id: int) -> Ticket:
    ticket = get(ticket_id)
    if ticket is None:
        raise ApprovalError(f"There is no approval number {ticket_id}.")
    return ticket


def _to_ticket(row: sqlite3.Row) -> Ticket:
    return Ticket(id=row["id"], created=datetime.fromisoformat(row["created"]),
                  expires=datetime.fromisoformat(row["expires"]), request=row["request"], action=row["action"],
                  arguments=json.loads(row["arguments"]), plan=json.loads(row["plan"]), status=row["status"],
                  decided_by=row["decided_by"], result=json.loads(row["result"]) if row["result"] else None)


def _what_changed(old: dict[str, Any], new: dict[str, Any]) -> str:
    """A short reason, like 'notes.txt: its size and where it would go changed'."""
    for before, after in zip(old.get("items", []), new.get("items", []), strict=False):
        changed = [words for key, words in CHANGE_WORDS.items() if before.get(key) != after.get(key)]
        if changed:
            return f"{Path(before['path']).name}: {' and '.join(changed)} changed"
    return "the plan is different now"


def _refuse_nested(items: list[dict[str, Any]]) -> None:
    """A file inside a folder that is also in the list would be deleted twice: refuse, and say why.
    Each item looks up its own parent folders in a set, so 20,000 items take moments (not every
    item against every other item, which grows with the square of the count)."""
    listed = {os.path.normcase(item["path"]): item["path"] for item in items}
    for item in items:
        for parent in Path(item["path"]).parents:
            outer = listed.get(os.path.normcase(str(parent)))
            if outer:
                raise ApprovalError(f"{item['path']} is inside {outer}, which is also in the list. "
                                    "Leave one of them out.")


def _refuse_more_than_the_bin_holds(items: list[dict[str, Any]]) -> None:
    """When the Recycle Bin goes over its limit, Windows silently erases its OLDEST items. So a group
    bigger than the bin would erase part of itself, for good: refuse it (D-28)."""
    totals: dict[str, int] = {}
    for item in items:
        if item["place"] == "recycle_bin":
            drive = Path(item["path"]).drive.upper()
            totals[drive] = totals.get(drive, 0) + item["size_bytes"]
    for drive, total in totals.items():
        settings = trash.bin_settings(drive + "\\")
        if settings is not None and total >= settings[0] * 1024 * 1024:
            raise ApprovalError(f"Together these items are {_bytes_text(total)}, more than the Recycle Bin on {drive} "
                                f"can hold ({settings[0]:,} MB). Windows would erase some of them for good. "
                                "Delete them in smaller groups.")


def _undo_numbers(numbers: list[int]) -> str:
    """'undo number 12', 'undo numbers 12, 13', or 'undo numbers 206 to 4095' for many."""
    if len(numbers) == 1:
        return f"undo number {numbers[0]}"
    if len(numbers) <= 5:
        return "undo numbers " + ", ".join(str(number) for number in numbers)
    return f"undo numbers {min(numbers)} to {max(numbers)}"


def _size_words(item: dict[str, Any]) -> str:
    """'5 bytes', or 'folder, 12 files, 3.4 MB'."""
    size = _bytes_text(item["size_bytes"])
    return f"folder, {_count(item['files'], 'file')}, {size}" if item["kind"] == "folder" else size


def _bytes_text(size: float) -> str:
    if size < 1024:
        return _count(int(size), "byte")
    for unit in ("KB", "MB", "GB"):
        size /= 1024
        if size < 1024 or unit == "GB":
            break
    return f"{size:,.1f} {unit}"


def _names(items: list[dict[str, Any]]) -> str:
    """'notes.txt', 'a.txt and b.txt', or '12 items'."""
    names = [Path(item["path"]).name for item in items]
    if len(names) == 1:
        return names[0]
    if len(names) <= 3:
        return ", ".join(names[:-1]) + " and " + names[-1]
    return f"{len(names):,} items"


def _count(number: int, word: str) -> str:
    return f"{number:,} {word}{'' if number == 1 else 's'}"


def _iso(when: datetime) -> str:
    return when.isoformat(timespec="seconds")


def _as_json(value: dict[str, Any]) -> dict[str, Any]:
    """The plan as it looks after being stored and read back, so the two can be compared."""
    return json.loads(json.dumps(value))
