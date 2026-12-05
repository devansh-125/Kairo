"""Uninstalling a program, only after my card, with Windows' own uninstaller (D-55).

Layer 3 (safety). Kairo uninstalls exactly the way Settings → Apps → Installed apps → Uninstall does: it starts
the command Windows keeps for that program (its UninstallString), never the "quiet" one, and never adds flags
of its own. The program's own window, or Windows' administrator prompt, may still ask me. Kairo deletes no file
itself, so an uninstall cannot be undone by Kairo: the card says so.
Never (refused before any card, with the reason):
- parts of Windows, drivers, and runtimes other programs need (PROTECTED), or what its maker marks NoRemove;
- what Kairo itself runs on: its folder, its Python, uv and Claude Code (an uninstall would break Kairo);
- an uninstaller that runs through a command window or another helper that can run anything (SCRIPT_HOSTS);
- a Microsoft Store app (not in the classic list yet): the user removes it in Settings.
An MSI program (msiexec) is uninstalled with "msiexec /x {its code}", as Windows does, and nothing else.
After my OK Kairo starts the uninstaller and watches Windows' list for up to WAIT_SECONDS: gone = uninstalled.
It never closes the uninstaller (the kill switch only stops the watching): I finish or cancel it in its window.
Tests: UN-04 to UN-16 in TEST_CASES.md.
"""

import os
import re
import shutil
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from agent import installed_apps, killswitch
from agent.installed_apps import Program
from config import PROJECT_ROOT

WAIT_SECONDS = 20    # how long Kairo watches for the program to leave Windows' list
CHECK_SECONDS = 1.0  # how often it looks
MAX_LISTED = 300
# Parts of Windows, drivers and runtimes that other programs need. Removing one can break Windows, the
# hardware (sound, graphics) or many programs at once, so Kairo never does it; I can, in Settings.
PROTECTED = re.compile(r"^(Microsoft )?Windows\b|\bMicrosoft Edge\b|\bWebView2\b|\bVisual C\+\+|\.NET\b|"
                       r"\bdrivers?\b|\bChipset\b|\bManagement Engine\b|\bUpdate Health Tools\b", re.IGNORECASE)
# Programs that run whatever command they are given. A real uninstaller is its own program, or msiexec.
SCRIPT_HOSTS = {"cmd.exe", "powershell.exe", "pwsh.exe", "wscript.exe", "cscript.exe", "mshta.exe", "rundll32.exe",
                "regsvr32.exe", "conhost.exe", "wsl.exe", "bash.exe"}
MSI_CODE = re.compile(r"\{[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\}", re.IGNORECASE)
IN_SETTINGS = "The user can uninstall it in Settings → Apps → Installed apps."
CANCELLED = 1223  # Windows' "The operation was canceled by the user": No in the administrator prompt


class UninstallError(ValueError):
    """Kairo will not uninstall this, or cannot: the message says why (written for the model and for me)."""


@dataclass(frozen=True)
class Command:
    """What Kairo starts: the uninstaller's full path, and its arguments exactly as Windows keeps them."""

    program: str
    arguments: str


# ---------- Finding the program ----------


def find(name: str) -> Program:
    """The one installed program the user means: its exact name, or the only one with all these words."""
    wanted = " ".join(str(name or "").split()).casefold()
    if not wanted:
        raise UninstallError("Give the name of the program to uninstall, like \"Grammarly for Windows\".")
    every = installed_apps.programs()
    found = ([program for program in every if program.name.casefold() == wanted]
             or [program for program in every if all(word in program.name.casefold() for word in wanted.split())])
    if not found:
        raise UninstallError(f"No installed program is called '{name}'. Call list_installed_apps to see the exact "
                             "names. Microsoft Store apps are not in that list: Kairo cannot uninstall them yet. "
                             + IN_SETTINGS)
    if len(found) > 1:
        names = "; ".join(_label(program) for program in found[:10])
        raise UninstallError(f"Several installed programs match '{name}': {names}. Ask the user which one, then "
                             "call uninstall_app again with its full name.")
    return found[0]


def by_key(key: str) -> Program | None:
    """The program at this place in Windows' list, or None once it is gone."""
    return next((program for program in installed_apps.programs() if program.key == key), None)


def listing(name_contains: str = "") -> dict[str, Any]:
    """Installed programs (Settings → Apps), each with whether Kairo may uninstall it and, if not, why."""
    words = str(name_contains or "").casefold().split()
    shown = [program for program in installed_apps.programs()
             if all(word in program.name.casefold() for word in words)]
    entries = []
    for program in shown[:MAX_LISTED]:
        reason = refusal(program)
        entry: dict[str, Any] = {"name": program.name, "publisher": program.publisher, "version": program.version,
                                 "can_uninstall": reason is None}
        if program.size_kb:
            entry["size"] = _size_text(program.size_kb)
        if reason:
            entry["why_not"] = reason
        entries.append(entry)
    result: dict[str, Any] = {"count": len(shown), "programs": entries,
                              "note": "Microsoft Store apps are not listed; Kairo cannot uninstall them yet."}
    if len(shown) > MAX_LISTED:
        result["truncated"] = f"Only the first {MAX_LISTED} are listed. Give name_contains to find one."
    return result


# ---------- The checks ----------


def refusal(program: Program) -> str | None:
    """Why Kairo will not uninstall this program, or None when it may (after my card)."""
    try:
        check(program)
    except UninstallError as reason:
        return str(reason)
    return None


def check(program: Program) -> Command:
    """Every rule, in order. Returns the command Kairo would start; raises with the reason otherwise."""
    if program.no_remove:
        raise UninstallError(f"Refused: its maker marks {program.name} as a program that cannot be removed.")
    if PROTECTED.search(program.name):
        raise UninstallError(f"Refused: {program.name} is part of Windows, a driver, or a runtime other programs "
                             f"need. Kairo never uninstalls those. {IN_SETTINGS}")
    command = command_of(program)
    need = _kairo_need(program, command)
    if need:
        raise UninstallError(f"Refused: Kairo itself needs {program.name} ({need}). Kairo never uninstalls what it "
                             "runs on.")
    return command


def command_of(program: Program) -> Command:
    """Read the UninstallString the way Windows does: a quoted path, or a path up to ".exe", then arguments."""
    text = os.path.expandvars(program.uninstall.strip())
    match = (re.match(r'"([^"]+)"\s*(.*)$', text, re.DOTALL) if text.startswith('"')
             else re.match(r"(.+?\.exe)(?=\s|$)\s*(.*)$", text, re.IGNORECASE | re.DOTALL))
    if not match:
        raise UninstallError(f"Kairo cannot read the command Windows keeps for uninstalling {program.name}. "
                             + IN_SETTINGS)
    path, arguments = match.group(1).strip(), match.group(2).strip()
    starter = Path(path).name.casefold()
    if starter in ("msiexec", "msiexec.exe"):
        return _msi_command(program, arguments)
    if starter in SCRIPT_HOSTS:
        raise UninstallError(f"Refused: {program.name}'s uninstaller runs through {Path(path).name}, which can run "
                             f"any command. Kairo never starts that. {IN_SETTINGS}")
    if not starter.endswith(".exe") or not Path(path).is_absolute():
        raise UninstallError(f"Kairo cannot read the command Windows keeps for uninstalling {program.name}. "
                             + IN_SETTINGS)
    if not Path(path).is_file():
        raise UninstallError(f"{program.name}'s uninstaller is missing ({path}), so it cannot be uninstalled this "
                             "way. Settings → Apps → Installed apps may offer to remove it from the list.")
    return Command(str(Path(path)), arguments)


def kairo_needs() -> list[tuple[str, Path]]:
    """What Kairo runs on: uninstalling a program that holds one of these would break Kairo."""
    needs = [("Kairo's own folder", PROJECT_ROOT), ("the Python Kairo runs on", Path(sys.base_prefix))]
    for tool, words in (("uv", "uv, which starts Kairo"), ("claude", "Claude Code, Kairo's brain")):
        found = shutil.which(tool)
        if found:
            needs.append((words, Path(found).parent))
    return needs


# ---------- "uninstall": the card (approvals.py) ----------


def prepare(arguments: dict[str, Any], _roots: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Find the program, check every rule, and make the plan I am shown. Starts nothing.
    After my OK the same program is found again by its place in Windows' list (key), never by name."""
    key = arguments.get("key")
    if isinstance(key, str) and key:
        program = by_key(key)
        if program is None:
            raise UninstallError(f"{arguments.get('name') or 'That program'} is not installed any more.")
    else:
        program = find(str(arguments.get("name") or ""))
    command = check(program)
    exact = {"name": program.name, "key": program.key}
    plan = {"name": program.name, "publisher": program.publisher, "version": program.version,
            "size_kb": program.size_kb, "key": program.key, "program": command.program,
            "arguments": command.arguments}
    return exact, plan


def run(exact: dict[str, Any], _roots: Any, _ticket_id: int) -> dict[str, Any]:
    """Start the approved program's uninstaller (all checks again first), then watch for it to be gone."""
    started = datetime.now()
    _exact, plan = prepare(exact, None)
    try:
        launch(Command(plan["program"], plan["arguments"]))
    except OSError as error:
        if getattr(error, "winerror", None) == CANCELLED:
            raise UninstallError("Windows' administrator prompt was answered No, so nothing was uninstalled") from error
        raise UninstallError(f"Windows could not start the uninstaller ({error})") from error
    removed, watching = wait_until_gone(plan["key"], keep_going=lambda: not killswitch.stopped_since(started))
    result: dict[str, Any] = {"program": plan["name"], "started": True, "removed": removed}
    if not removed and not watching:
        result["stopped"] = True
    return result


def describe(plan: dict[str, Any]) -> tuple[str, list[str], str]:
    lines = [f"Program:    {plan['name']}"]
    if plan.get("publisher"):
        lines.append(f"Publisher:  {plan['publisher']}")
    if plan.get("version"):
        lines.append(f"Version:    {plan['version']}")
    if plan.get("size_kb"):
        lines.append(f"Size:       {_size_text(plan['size_kb'])}")
    lines += ["", "Kairo starts the program's own uninstaller, as Settings → Apps → Uninstall does:",
              f"      \"{plan['program']}\" {plan['arguments']}".rstrip()]
    footer = ("Its own window or Windows' administrator prompt may ask you too. Kairo cannot undo an uninstall: "
              "to get it back, install it again.")
    return f"Uninstall {plan['name']}", lines, footer


def outcome(result: dict[str, Any]) -> str:
    name = result.get("program", "the program")
    if result.get("removed"):
        return f"{name} is uninstalled: it is gone from Windows' list of programs."
    if result.get("stopped"):
        return (f"The uninstaller for {name} started; Kairo stopped watching it (kill switch). Finish or cancel it "
                "in its window.")
    return (f"The uninstaller for {name} started. Finish it in its window. If {name} is still listed afterwards, "
            "it was cancelled or needs a restart.")


# ---------- Touching Windows (tests replace these) ----------


def launch(command: Command) -> None:
    """Start the uninstaller as its own program, with its own window. Windows' "open" (ShellExecute), not a
    plain start, so an uninstaller that needs administrator rights gets Windows' prompt instead of an error."""
    os.startfile(command.program, "open", command.arguments)


def wait_until_gone(key: str, keep_going: Callable[[], bool]) -> tuple[bool, bool]:
    """Watch Windows' list for up to WAIT_SECONDS. (removed, still watching): (False, False) = I pressed Stop."""
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        if by_key(key) is None:
            return True, True
        if not keep_going():
            return False, False
        if time.monotonic() >= deadline:
            return False, True
        time.sleep(CHECK_SECONDS)


# ---------- Helpers ----------


def _msi_command(program: Program, arguments: str) -> Command:
    """An MSI program: "msiexec /x {its code}", the uninstall Windows itself does. Nothing else is passed on."""
    code = MSI_CODE.search(arguments)
    if not code:
        raise UninstallError(f"Kairo cannot read the command Windows keeps for uninstalling {program.name}. "
                             + IN_SETTINGS)
    msiexec = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "msiexec.exe"
    return Command(str(msiexec), f"/x {code.group(0).upper()}")


def _kairo_need(program: Program, command: Command) -> str:
    """What of Kairo's this program holds (or sits inside), or "". Its name says so for Python's own installer,
    which keeps no folder: "Python 3.12.6 (64-bit)" is the Python Kairo runs on."""
    version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if re.match(rf"Python {re.escape(version)}\b", program.name, re.IGNORECASE):
        return "the Python Kairo runs on"
    folders = [program.folder] if program.folder else []
    if not command.program.casefold().endswith("\\system32\\msiexec.exe"):
        folders.append(Path(command.program).parent)  # the uninstaller usually sits in the program's folder
    for words, need in kairo_needs():
        here = os.path.normcase(str(need)).rstrip("\\") + "\\"
        for folder in folders:
            there = os.path.normcase(str(folder)).rstrip("\\") + "\\"
            if here.startswith(there) or there.startswith(here):
                return words
    return ""


def _label(program: Program) -> str:
    """'Grammarly for Windows (1.2.3, Grammarly)'."""
    details = ", ".join(part for part in (program.version, program.publisher) if part)
    return f"{program.name} ({details})" if details else program.name


def _size_text(size_kb: int) -> str:
    if size_kb < 1024:
        return f"{size_kb:,} KB"
    if size_kb < 1024 * 1024:
        return f"{size_kb / 1024:,.1f} MB"
    return f"{size_kb / 1024 / 1024:,.1f} GB"
