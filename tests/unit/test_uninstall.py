"""Unit tests for agent/uninstall_actions.py and uninstall_app / list_installed_apps (D-55).
Cases UN-04 to UN-15 in docs/TEST_CASES.md.

Every program here is made up: Windows' real list is never read (tests/conftest.py), and no real uninstaller
ever starts (conftest refuses launch(); a test that approves gives its own fake that only records the command).
Each made-up uninstaller is an empty file in tmp_path, because Kairo checks that the uninstaller exists.
"""

import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from agent import approvals, installed_apps, killswitch, uninstall_actions
from agent.approvals import ApprovalError
from agent.installed_apps import Program
from agent.uninstall_actions import Command, UninstallError
from config import PROJECT_ROOT
from servers import desktop_logic

GUID = "{22165EE8-F79D-4400-A6FB-8E35391B8BEF}"
KAIROS_PYTHON = f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro} (64-bit)"


def make(tmp_path: Path, name: str, uninstall: str | None = None, **details: Any) -> Program:
    """A made-up program whose uninstaller really exists (an empty file), quoted like most real ones."""
    if uninstall is None:
        exe = tmp_path / name / "Uninstall.exe"
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"")
        uninstall = f'"{exe}"'
    return Program(name=name, publisher=details.pop("publisher", "Maker"), version=details.pop("version", "1.0"),
                   key=details.pop("key", rf"HKCU\Uninstall\{name}"), uninstall=uninstall,
                   folder=details.pop("folder", None), **details)


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch) -> list[Program]:
    """Windows' list of programs, made up by each test. Kairo reads it fresh every time, like the real one."""
    programs: list[Program] = []
    monkeypatch.setattr(installed_apps, "programs", lambda: list(programs))
    return programs


@pytest.fixture
def uninstaller(monkeypatch: pytest.MonkeyPatch, installed: list[Program]) -> dict[str, Any]:
    """A fake launch(): records the command, and (by default) the program leaves Windows' list, as after a real
    uninstall. Set "removes" to False for an uninstaller that waits for the user."""
    state: dict[str, Any] = {"started": [], "removes": True}

    def launch(command: Command) -> None:
        state["started"].append(command)
        if state["removes"]:
            installed[:] = [program for program in installed if program.key != state["key"]]

    monkeypatch.setattr(uninstall_actions, "launch", launch)
    monkeypatch.setattr(uninstall_actions, "WAIT_SECONDS", 0)
    monkeypatch.setattr(uninstall_actions, "CHECK_SECONDS", 0)
    return state


@pytest.fixture
def grammarly(tmp_path: Path, installed: list[Program]) -> Program:
    program = make(tmp_path, "Grammarly for Windows", publisher="Grammarly", version="1.2.3", size_kb=358_400)
    installed.append(program)
    return program


# ---------- Asking: a card, and nothing starts ----------


def test_uninstall_app_makes_one_card_and_starts_nothing(grammarly: Program) -> None:
    """UN-04: the happy case. A card waits; conftest's launch() would fail the test if anything started."""
    answer = desktop_logic.uninstall_app("grammarly", request="q1")
    assert answer["needs_approval"] is True and answer["waiting_for"] == "Uninstall Grammarly for Windows"
    assert answer["program"] == {"name": "Grammarly for Windows", "publisher": "Grammarly", "version": "1.2.3"}
    ticket = approvals.get(answer["ticket"])
    assert ticket is not None and ticket.status == "waiting" and ticket.action == "uninstall"
    assert ticket.arguments == {"name": "Grammarly for Windows", "key": grammarly.key}  # found again by key


def test_the_card_shows_the_program_and_the_exact_command(grammarly: Program) -> None:
    """UN-05: what I approve: name, maker, version, size, the uninstaller that will start, and "no undo"."""
    ticket = approvals.create("uninstall", {"name": "Grammarly for Windows"})
    card = approvals.describe(ticket)
    command = grammarly.uninstall.strip('"')
    assert card.title == "Uninstall Grammarly for Windows"
    assert card.lines == ["Program:    Grammarly for Windows", "Publisher:  Grammarly", "Version:    1.2.3",
                          "Size:       350.0 MB", "",
                          "Kairo starts the program's own uninstaller, as Settings → Apps → Uninstall does:",
                          f'      "{command}"']
    assert "Kairo cannot undo an uninstall" in card.footer


# ---------- Approving ----------


def test_approved_it_starts_exactly_that_uninstaller_and_sees_it_gone(grammarly: Program,
                                                                       uninstaller: dict[str, Any]) -> None:
    """UN-06: after my OK, the planned command starts once, and Kairo sees the program leave Windows' list."""
    uninstaller["key"] = grammarly.key
    ticket = approvals.create("uninstall", {"name": "Grammarly for Windows"})
    result = approvals.approve(ticket.id, by="terminal")
    assert uninstaller["started"] == [Command(grammarly.uninstall.strip('"'), "")]
    assert result == {"program": "Grammarly for Windows", "started": True, "removed": True}
    done = approvals.get(ticket.id)
    assert done is not None and done.status == "done"
    assert approvals.status_text(done) == ("Approved and done. Grammarly for Windows is uninstalled: it is gone "
                                           "from Windows' list of programs.")


def test_an_uninstaller_that_waits_for_me_is_left_to_me(grammarly: Program, uninstaller: dict[str, Any]) -> None:
    """UN-07: still listed when Kairo stops watching: "finish it in its window", never "uninstalled"."""
    uninstaller.update(key=grammarly.key, removes=False)
    ticket = approvals.create("uninstall", {"name": "Grammarly for Windows"})
    result = approvals.approve(ticket.id, by="panel")
    assert result["removed"] is False and "stopped" not in result
    assert "started. Finish it in its window" in uninstall_actions.outcome(result)


def test_the_kill_switch_stops_the_watching_not_the_uninstaller(grammarly: Program, uninstaller: dict[str, Any],
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """UN-14: Stop while it runs: Kairo stops watching, and never closes the uninstaller (I finish or cancel it)."""
    uninstaller.update(key=grammarly.key, removes=False)
    monkeypatch.setattr(uninstall_actions, "WAIT_SECONDS", 60)  # would wait a minute without the Stop
    ticket = approvals.create("uninstall", {"name": "Grammarly for Windows"})
    monkeypatch.setattr(killswitch, "stopped_since", lambda since: True)
    result = approvals.approve(ticket.id, by="terminal")
    assert result == {"program": "Grammarly for Windows", "started": True, "removed": False, "stopped": True}
    assert "Kairo stopped watching it" in uninstall_actions.outcome(result)


def test_no_in_the_administrator_prompt_is_said_plainly(grammarly: Program, monkeypatch: pytest.MonkeyPatch) -> None:
    """UN-14: I answer No in Windows' administrator prompt: a clear reason, and the ticket is closed."""
    def cancelled(command: Command) -> None:
        raise OSError(None, "The operation was canceled by the user.", None, uninstall_actions.CANCELLED)

    monkeypatch.setattr(uninstall_actions, "launch", cancelled)
    ticket = approvals.create("uninstall", {"name": "Grammarly for Windows"})
    with pytest.raises(ApprovalError, match="administrator prompt was answered No, so nothing was uninstalled"):
        approvals.approve(ticket.id, by="terminal")
    closed = approvals.get(ticket.id)
    assert closed is not None and closed.status == "failed"


@pytest.mark.parametrize("change", ["uninstalled", "updated"])
def test_a_program_that_changed_since_the_card_is_not_touched(change: str, grammarly: Program,
                                                              installed: list[Program]) -> None:
    """UN-13: gone or updated between the card and my OK: nothing starts, and Kairo must ask again."""
    ticket = approvals.create("uninstall", {"name": "Grammarly for Windows"})
    installed[:] = [] if change == "uninstalled" else [replace(grammarly, version="2.0")]
    with pytest.raises(ApprovalError, match="Ask Kairo again"):
        approvals.approve(ticket.id, by="terminal")  # conftest's launch() would fail the test if it started
    closed = approvals.get(ticket.id)
    assert closed is not None and closed.status == "changed"


# ---------- Never: refused before any card ----------


@pytest.mark.parametrize("name", ["Microsoft Edge WebView2 Runtime", "Microsoft Visual C++ 2015-2022 Redistributable",
                                  "NVIDIA Graphics Driver 610.62", "Realtek Audio Driver", "Windows SDK",
                                  "Microsoft .NET Desktop Runtime - 8.0.11", "Intel(R) Chipset Device Software"])
def test_windows_parts_drivers_and_runtimes_are_refused(name: str, tmp_path: Path, installed: list[Program]) -> None:
    """UN-08: removing one can break Windows, the hardware or many programs at once."""
    installed.append(make(tmp_path, name))
    with pytest.raises(UninstallError, match="part of Windows, a driver, or a runtime"):
        desktop_logic.uninstall_app(name)
    assert approvals.waiting() == []  # no card was made


def test_what_its_maker_marks_not_removable_is_refused(tmp_path: Path, installed: list[Program]) -> None:
    """UN-08: NoRemove = 1 (Microsoft Edge has it)."""
    installed.append(make(tmp_path, "Sticky App", no_remove=True))
    with pytest.raises(UninstallError, match="cannot be removed"):
        desktop_logic.uninstall_app("Sticky App")


def test_the_python_kairo_runs_on_is_refused_by_name(tmp_path: Path, installed: list[Program]) -> None:
    """UN-09: Python's own installer keeps no folder, so its name says it ("Python 3.12.6 (64-bit)").
    Another Python is a normal program."""
    installed += [make(tmp_path, KAIROS_PYTHON), make(tmp_path, "Python 2.7.18")]
    with pytest.raises(UninstallError, match=r"Kairo itself needs .* \(the Python Kairo runs on\)"):
        uninstall_actions.check(installed[0])
    uninstall_actions.check(installed[1])  # no error


@pytest.mark.parametrize(("folder", "need"), [(PROJECT_ROOT.parent, "Kairo's own folder"),
                                              (Path(sys.base_prefix) / "Lib", "the Python Kairo runs on")])
def test_a_program_holding_or_inside_what_kairo_runs_on_is_refused(folder: Path, need: str, tmp_path: Path) -> None:
    """UN-09: a folder that holds Kairo, or one inside Kairo's Python: uninstalling it would break Kairo."""
    program = make(tmp_path, "Some Tool", folder=folder)
    with pytest.raises(UninstallError, match=f"Kairo itself needs Some Tool \\({need}\\)"):
        uninstall_actions.check(program)


@pytest.mark.parametrize("starter", [r"C:\Windows\System32\cmd.exe", r"C:\Windows\SysWOW64\RunDll32.EXE",
                                     r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"])
def test_an_uninstaller_that_runs_through_a_command_helper_is_refused(starter: str, tmp_path: Path) -> None:
    """UN-10: cmd, PowerShell, RunDll32 and the like can run anything: Kairo never starts them."""
    program = make(tmp_path, "Odd App", uninstall=f'"{starter}" /c del stuff')
    with pytest.raises(UninstallError, match="which can run any command"):
        uninstall_actions.check(program)


@pytest.mark.parametrize(("uninstall", "reason"), [
    (r'"C:\Gone\Uninstall.exe"', "uninstaller is missing"),
    (r"uninstall.exe /S", "cannot read the command"),       # not a full path
    (r'"C:\App\uninstall.bat"', "cannot read the command"),  # not a program
    ('"C:\\App\\un install.exe', "cannot read the command"),  # a quote that never closes
    (r"MsiExec.exe /I", "cannot read the command"),          # MSI without its code
])
def test_a_missing_or_unreadable_uninstaller_is_refused(uninstall: str, reason: str) -> None:
    """UN-10: Kairo starts only a real .exe at a full path, or msiexec with a product code."""
    with pytest.raises(UninstallError, match=reason):
        uninstall_actions.check(Program("Odd App", "", "", r"HKCU\x", uninstall, None))


@pytest.mark.parametrize("uninstall", [f"MsiExec.exe /I{GUID}", f"MsiExec.exe /X{GUID.lower()}",
                                       f'Msiexec.exe /i {GUID} ACER=1 PRODUCTNAME="Acer Care Center" REMOVEUSEC=1'])
def test_an_msi_program_is_uninstalled_with_msiexec_x_and_its_code_only(uninstall: str) -> None:
    """UN-11: /I (repair or change) becomes /x (remove), as Windows does; nothing else is passed on."""
    command = uninstall_actions.check(Program("Acer Thing", "", "", r"HKLM\x", uninstall, None))
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    assert command == Command(str(system32 / "msiexec.exe"), f"/x {GUID}")


def test_an_unquoted_path_with_spaces_is_read_like_windows_does(tmp_path: Path) -> None:
    """UN-11: real entries look like C:\\Program Files\\Android\\Android Studio\\uninstall.exe, no quotes."""
    exe = tmp_path / "Android Studio" / "uninstall.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    command = uninstall_actions.check(Program("Android Studio", "", "", r"HKLM\x", f"{exe} -preuninstall", None))
    assert command == Command(str(exe), "-preuninstall")


# ---------- Finding the program by name ----------


def test_an_exact_name_wins_and_a_unique_part_is_enough(tmp_path: Path, installed: list[Program]) -> None:
    """UN-12: "kiro" is exactly one program even though "Kiro CLI" also has the word; "cli" is only one."""
    installed += [make(tmp_path, "Kiro"), make(tmp_path, "Kiro CLI")]
    assert uninstall_actions.find("KIRO").name == "Kiro"
    assert uninstall_actions.find("cli").name == "Kiro CLI"


def test_several_matches_ask_which_one(tmp_path: Path, installed: list[Program]) -> None:
    """UN-12: never a guess: the answer lists them and says to ask the user."""
    installed += [make(tmp_path, "Python 2.7.18", version="2.7.18"), make(tmp_path, "Python Launcher")]
    with pytest.raises(UninstallError, match=r"Several .* 'python': Python 2\.7\.18 \(2\.7\.18, Maker\); "
                                             r"Python Launcher .* Ask the user which one"):
        desktop_logic.uninstall_app("python")


@pytest.mark.parametrize("name", ["Spotify", "", "   "])
def test_an_unknown_name_says_where_to_look(name: str, installed: list[Program]) -> None:
    """UN-12: not installed (or a Microsoft Store app, which is not in the classic list), or no name at all."""
    with pytest.raises(UninstallError, match="list_installed_apps|Give the name"):
        desktop_logic.uninstall_app(name)


# ---------- list_installed_apps (READ) ----------


def test_the_list_says_which_programs_kairo_may_uninstall_and_why_not(tmp_path: Path, grammarly: Program,
                                                                      installed: list[Program]) -> None:
    """UN-15: every program with can_uninstall, and a reason when not; name_contains filters."""
    installed.append(make(tmp_path, "Realtek Audio Driver"))
    everything = desktop_logic.list_installed_apps()
    assert everything["count"] == 2 and "Microsoft Store apps are not listed" in everything["note"]
    entries = {entry["name"]: entry for entry in everything["programs"]}
    assert entries["Grammarly for Windows"] == {"name": "Grammarly for Windows", "publisher": "Grammarly",
                                                "version": "1.2.3", "can_uninstall": True, "size": "350.0 MB"}
    assert entries["Realtek Audio Driver"]["can_uninstall"] is False
    assert "driver" in entries["Realtek Audio Driver"]["why_not"]
    only = desktop_logic.list_installed_apps("GRAMMARLY")
    assert [entry["name"] for entry in only["programs"]] == ["Grammarly for Windows"]
