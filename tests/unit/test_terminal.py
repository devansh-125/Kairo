"""Unit tests for interfaces/terminal.py: approving a DANGEROUS action in the terminal (D-25).

Cases AP-30 to AP-32 in docs/TEST_CASES.md. The brain is faked; nothing real is deleted.
"""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from agent import approvals, killswitch
from agent.approvals import Ticket
from agent.brain import Reply
from interfaces import terminal


def notes_ticket(now: datetime | None = None) -> Ticket:
    return approvals.create("delete", {"paths": ["Docs/notes.txt"]}, now=now)


def test_yes_approves_after_showing_the_plan(write_sandbox: Path, fake_windows: dict,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    """AP-30: the full plan is printed BEFORE the question; "yes" runs it."""
    ticket = notes_ticket()
    shown_before_asking: list[str] = []

    def answer_yes(prompt: str) -> str:
        shown_before_asking.append(capsys.readouterr().out)
        return "yes"

    terminal.decide(ticket, read=answer_yes)
    assert str(write_sandbox / "Docs" / "notes.txt") in shown_before_asking[0]
    assert "Windows Recycle Bin" in shown_before_asking[0]
    assert not (write_sandbox / "Docs" / "notes.txt").exists()
    assert "notes.txt went to the Recycle Bin" in capsys.readouterr().out
    assert approvals.get(ticket.id).decided_by == "terminal"


@pytest.mark.parametrize("answer", ["no", "", "approve", "yes please", "ok"])
def test_anything_but_yes_refuses(write_sandbox: Path, fake_windows: dict, answer: str) -> None:
    """AP-31: only an exact "yes" (or "y") approves."""
    ticket = notes_ticket()
    terminal.decide(ticket, read=lambda prompt: answer)
    assert (write_sandbox / "Docs" / "notes.txt").exists()
    assert approvals.get(ticket.id).status == "denied"


def test_ctrl_c_at_the_question_refuses(write_sandbox: Path, fake_windows: dict) -> None:
    """AP-31"""
    def interrupted(prompt: str) -> str:
        raise KeyboardInterrupt

    ticket = notes_ticket()
    terminal.decide(ticket, read=interrupted)
    assert approvals.get(ticket.id).status == "denied"


def test_an_expired_ticket_says_why(write_sandbox: Path, fake_windows: dict,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    """AP-32"""
    ticket = notes_ticket(now=datetime.now() - timedelta(minutes=11))
    terminal.decide(ticket, read=lambda prompt: "yes")
    assert "Not done: This approval expired" in capsys.readouterr().out
    assert (write_sandbox / "Docs" / "notes.txt").exists()


def test_a_long_plan_shows_its_start_and_list_shows_all(write_sandbox: Path, fake_windows: dict,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    """AP-34 (D-28): thousands of lines would flood the terminal: the first 40, then "list" for all."""
    folder = write_sandbox / "Shots"
    folder.mkdir()
    for number in range(60):
        (folder / f"s{number:02}.png").write_bytes(b"x")
    ticket = approvals.create("delete", {"paths": [str(path) for path in sorted(folder.iterdir())]})
    answers = iter(["list", "no"])
    terminal.decide(ticket, read=lambda prompt: next(answers))
    out = capsys.readouterr().out
    assert "and 22 more lines. Type list to see them all." in out
    assert out.count("s59.png") == 1  # only in the full list
    assert approvals.get(ticket.id).status == "denied"


def test_the_chat_loop_asks_about_each_ticket(write_sandbox: Path, fake_windows: dict,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """AP-30: an answer with a ticket is followed by the approval question."""
    ticket = notes_ticket()
    questions = iter(["delete my notes", None])
    monkeypatch.setattr(terminal, "read_question", lambda: next(questions))
    monkeypatch.setattr(terminal, "ask", lambda question, session_id: Reply("Approve it below.", "s1", [ticket]))
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    terminal.main()
    assert not (write_sandbox / "Docs" / "notes.txt").exists()


# ---------- The kill switch in the terminal (K-13, D-31) ----------


def run_terminal(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], questions: list,
                 ask: object) -> str:
    """Run the chat loop with these typed lines and this fake brain; return what it printed."""
    typed = iter([*questions, None])
    monkeypatch.setattr(terminal, "read_question", lambda: next(typed))
    monkeypatch.setattr(terminal, "ask", ask)
    terminal.main()
    return capsys.readouterr().out


def test_ctrl_c_while_kairo_works_stops_everything(monkeypatch: pytest.MonkeyPatch,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    """K-13: Ctrl+C during an answer presses the kill switch; the next question is refused."""
    def brain(question: str, session_id: str | None) -> Reply:
        if question == "slow task":
            raise KeyboardInterrupt
        return ask_for_real(question, session_id)

    from agent.brain import ask as ask_for_real
    printed = run_terminal(monkeypatch, capsys, ["slow task", "what now?"], brain)
    assert killswitch.state().by == "terminal"
    assert "Stopped. Everything Kairo was doing has ended" in printed
    assert "Kairo is stopped: the kill switch was pressed (Ctrl+C in the terminal" in printed


def test_typing_stop_and_resume(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """K-13: "stop" presses the switch, "resume" goes on, a second "resume" is harmless."""
    printed = run_terminal(monkeypatch, capsys, ["stop", "resume", "resume"],
                           lambda question, session_id: pytest.fail("the brain was asked"))
    assert "Stopped." in printed and "Running again." in printed and "Kairo is not stopped." in printed
    assert killswitch.is_stopped() is False
