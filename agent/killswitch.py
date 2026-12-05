"""Kairo's kill switch: one press stops everything, and it stays stopped until I press Resume (D-31).

Layer 3 (safety). Like the red emergency-stop button on a machine, it LATCHES. One rule, checked
by every part of Kairo: nothing new starts while Kairo is stopped, and nothing that began before
the latest stop may go on, even after Resume:
- the brain kills Claude Code and its MCP servers (agent/brain.py)
- every tool of every server refuses (servers/tool_runner.py)
- approval tickets made before the stop can never be approved (agent/approvals.py)
- a big approved job stops between groups (agent/trash.py, agent/moves.py)
The switch is one small file in Kairo's data folder (%LOCALAPPDATA%\\Kairo\\stop.json), so every
Kairo process sees it (the panel, the terminal, each MCP server) and it survives a restart. It
lives in AppData, which Kairo's tools can never open, and no MCP tool can stop or resume: only
Kairo's own windows can, after my key press, my click, or my voice saying "Kairo stop" (D-56).
A voice can only STOP: stopping is always safe, so any voice may do it. Resume needs my hand.
Tests: K-01 to K-24 in TEST_CASES.md.
"""

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from agent import journal
from agent.activity_log import log_event

# Who may press the switch. Later also "telegram" (/stop). Never the AI.
SWITCHES = ("hotkey", "panel", "terminal", "voice")
SWITCH_NAMES = {"hotkey": "the Ctrl+Alt+K key", "panel": "the Stop button", "terminal": "Ctrl+C in the terminal",
                "voice": 'saying "Kairo stop"'}
# Who may press Resume: a hand on the laptop. Never a voice (anyone in the room, or a video) and never the AI.
RESUMERS = ("hotkey", "panel", "terminal")
# On Windows, a file that another part of Kairo is reading cannot be replaced, and a file in the middle of
# being replaced cannot be opened: both say "Access is denied" for a few milliseconds. So try again (K-14).
RETRY_SECONDS = 1.0
RETRY_PAUSE_SECONDS = 0.01


class KillSwitchError(ValueError):
    """Pressed by something that is not one of Kairo's own windows."""


@dataclass(frozen=True)
class State:
    """Is Kairo stopped now, who stopped it and when, and when the latest stop was (even after Resume)."""

    stopped: bool
    by: str | None = None
    last_stop: datetime | None = None


def stop(by: str, now: datetime | None = None) -> State:
    """Stop everything. Pressing it again while stopped changes nothing (the first stop counts)."""
    _require_switch(by)
    current = state()
    if current.stopped:
        return current
    stopped = State(stopped=True, by=by, last_stop=now or datetime.now())
    _write(stopped)
    log_event("killswitch", action="stop", by=by)
    return stopped


def resume(by: str) -> State:
    """Start again. Work from before the stop stays stopped (see stopped_since). Harmless when running."""
    if by not in RESUMERS:
        raise KillSwitchError(f"Only a hand on the laptop can resume Kairo ({', '.join(RESUMERS)}), never a voice.")
    current = state()
    if not current.stopped:
        return current
    resumed = State(stopped=False, by=by, last_stop=current.last_stop)
    _write(resumed)
    log_event("killswitch", action="resume", by=by)
    return resumed


def state() -> State:
    """The switch as it is now. No file means Kairo was never stopped."""
    try:
        data = json.loads(_retry(lambda: stop_file().read_text(encoding="utf-8")))
    except FileNotFoundError:
        return State(stopped=False)
    last_stop = datetime.fromisoformat(data["last_stop"]) if data.get("last_stop") else None
    return State(stopped=bool(data.get("stopped")), by=data.get("by"), last_stop=last_stop)


def is_stopped() -> bool:
    return state().stopped


def stopped_since(started: datetime) -> bool:
    """True if work that began at `started` must not go on: Kairo is stopped now, or it was stopped
    after this work began (a stop, then a quick Resume, must still end the old work)."""
    current = state()
    return current.stopped or (current.last_stop is not None and current.last_stop >= started)


def message(current: State | None = None) -> str:
    """Why nothing runs, and how to go on. The same words for me, the AI and the log."""
    current = current or state()
    who = SWITCH_NAMES.get(current.by or "", "the kill switch")
    when = f" at {current.last_stop:%H:%M}" if current.last_stop else ""
    return (f"Kairo is stopped: the kill switch was pressed ({who}{when}). Nothing was done. "
            "Press Resume in Kairo's window, or type 'resume' in the terminal, to go on.")


def stop_file() -> Path:
    return journal.data_dir() / "stop.json"


def _require_switch(by: str) -> None:
    if by not in SWITCHES:
        raise KillSwitchError(f"Only Kairo's own windows can press the kill switch ({', '.join(SWITCHES)}).")


def _write(new_state: State) -> None:
    """Write the whole file at once (a new file, then a rename), so no process ever reads half of it."""
    path = stop_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"stopped": new_state.stopped, "by": new_state.by,
            "last_stop": new_state.last_stop.isoformat() if new_state.last_stop else None}
    temporary = path.with_name(f"stop.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    _retry(lambda: os.replace(temporary, path))


def _retry(action: Callable[[], Any]) -> Any:
    """Do the action; while Windows says "Access is denied", wait a moment and try again.
    After RETRY_SECONDS the error is raised, so a press of the switch is never silently lost (K-16)."""
    give_up_at = time.monotonic() + RETRY_SECONDS
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= give_up_at:
                raise
            time.sleep(RETRY_PAUSE_SECONDS)
