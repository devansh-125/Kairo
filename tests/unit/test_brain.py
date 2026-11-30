"""Unit tests for agent/brain.py. Cases B-01 to B-10 in docs/TEST_CASES.md.

These never call the real Claude: they check the command and the reply parsing.
"""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

from agent import approvals, brain, killswitch
from agent.brain import BrainError, build_command, mcp_config, parse_reply
from config import PROJECT_ROOT
from servers import files_logic, files_server


def value_after(command: list[str], flag: str) -> str:
    """The value that follows a flag, like the "" after --tools."""
    return command[command.index(flag) + 1]


def test_no_built_in_tools() -> None:
    """B-01: no Bash, Edit or Write, so Claude cannot skip check_path."""
    assert value_after(build_command("hi"), "--tools") == ""


def test_only_kairo_servers() -> None:
    """B-02: only Kairo's MCP servers, never my Gmail, Drive or other connectors."""
    command = build_command("hi")
    assert "--strict-mcp-config" in command
    servers = json.loads(value_after(command, "--mcp-config"))["mcpServers"]
    assert set(servers) == {"kairo-files", "kairo-system", "kairo-desktop", "kairo-browser"}
    assert value_after(command, "--allowedTools") == ("mcp__kairo-files,mcp__kairo-system,mcp__kairo-desktop,"
                                                      "mcp__kairo-browser")


def test_unknown_tools_are_denied_and_settings_ignored() -> None:
    """B-03: anything not allowed is denied (never asked), and my Claude Code settings are ignored."""
    command = build_command("hi")
    assert value_after(command, "--permission-mode") == "dontAsk"
    assert value_after(command, "--setting-sources") == ""
    assert "bypassPermissions" not in command


def test_brain_runs_outside_kairo() -> None:
    """B-04: Claude Code starts outside the kairo folder, so it never reads kairo's code or CLAUDE.md."""
    assert not brain.BRAIN_FOLDER.resolve().is_relative_to(PROJECT_ROOT)


def test_server_paths_are_full_paths() -> None:
    """The servers start correctly from any folder."""
    for server in mcp_config()["mcpServers"].values():
        assert Path(server["args"][0]).is_absolute()


def test_resume_only_when_continuing() -> None:
    """B-05: a new chat starts fresh; a follow-up question continues the same chat."""
    assert "--resume" not in build_command("hi")
    assert value_after(build_command("and the PDFs?", "abc-123"), "--resume") == "abc-123"


def test_calls_ask_for_short_spoken_answers() -> None:
    """B-08: in a voice call, the brain is told to answer like a person talking; typed chat is not."""
    assert "--append-system-prompt" not in build_command("hi")
    spoken = build_command("hi", spoken=True)
    assert "live voice call" in value_after(spoken, "--append-system-prompt")
    assert value_after(spoken, "--tools") == ""  # every lock is still on in a call


def test_each_question_tags_its_servers() -> None:
    """B-09 (D-25): every server is started with "--request <id>", so a question's tickets can be found."""
    for server in mcp_config("abc123")["mcpServers"].values():
        assert server["args"][1:] == ["--request", "abc123"]
    assert all(len(server["args"]) == 1 for server in mcp_config()["mcpServers"].values())
    assert '"abc123"' in value_after(build_command("hi", request="abc123"), "--mcp-config")
    assert files_server.request_from(["files_server.py", "--request", "abc123"]) == "abc123"


def test_from_the_second_question_servers_know_the_conversation() -> None:
    """BR-08 (D-37): "--session <id>" too, so the private-data rule remembers earlier questions."""
    for server in mcp_config("q2", "chat-A")["mcpServers"].values():
        assert server["args"][1:] == ["--request", "q2", "--session", "chat-A"]
    assert '"chat-A"' in value_after(build_command("hi", session_id="chat-A", request="q2"), "--mcp-config")
    assert files_server.request_from(["files_server.py"]) == ""
    assert files_server.request_from(["files_server.py", "--request"]) == ""


def test_answer_brings_its_tickets_and_the_next_question_the_news(
        monkeypatch: pytest.MonkeyPatch, write_sandbox: Path, fake_windows: dict, temporary_activity_log: Path) -> None:
    """B-10 (D-25): the tickets a question made come back with its answer. After I decide, the next
    question in the same chat starts with Kairo's note, exactly once, and the log keeps only my words."""
    sent: list[str] = []

    def fake_claude(question: str, session_id: str | None, spoken: bool = False, request: str = "") -> brain.Reply:
        sent.append(question)
        if question == "delete my notes":  # the model calls delete_files; its MCP server makes the ticket
            files_logic.delete_files(["Docs/notes.txt"], request=request)
        return brain.Reply("Please approve it in Kairo's window.", "session-1")

    monkeypatch.setattr(brain, "_run_claude", fake_claude)
    [ticket] = brain.ask("delete my notes").tickets
    assert brain.ask("something else", "session-1").tickets == []  # only the question that asked gets it
    approvals.approve(ticket.id, by="panel")
    brain.ask("did it work?", "session-1")
    brain.ask("thanks", "session-1")
    assert sent[2].startswith(f"[Kairo: approval {ticket.id} (delete 1 item): Approved and done. notes.txt went")
    assert sent[2].endswith("\n\ndid it work?")
    assert sent[3] == "thanks"  # told once
    logged = [json.loads(line)["text"] for line in temporary_activity_log.read_text(encoding="utf-8").splitlines()
              if '"question"' in line]
    assert logged == ["delete my notes", "something else", "did it work?", "thanks"]


def test_claude_missing_gives_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(brain.shutil, "which", lambda name: None)
    with pytest.raises(BrainError, match="not installed"):
        build_command("hi")


def test_ask_logs_question_and_answer(monkeypatch: pytest.MonkeyPatch, temporary_activity_log: Path) -> None:
    """L-07: the dashboard sees the question and that it was answered, but never the answer text."""
    monkeypatch.setattr(brain, "_run_claude",
                        lambda question, session_id, spoken=False, request="": brain.Reply("secret answer", "s1"))
    brain.ask("find my resume")
    question, answer = [json.loads(line) for line in temporary_activity_log.read_text().splitlines()]
    assert question["event"] == "question" and question["text"] == "find my resume"
    assert answer["event"] == "answer" and answer["status"] == "ok"
    assert "secret answer" not in temporary_activity_log.read_text()


def test_ask_logs_failures(monkeypatch: pytest.MonkeyPatch, temporary_activity_log: Path) -> None:
    def fail(question: str, session_id: str | None, spoken: bool = False, request: str = "") -> brain.Reply:
        raise BrainError("usage limit reached")

    monkeypatch.setattr(brain, "_run_claude", fail)
    with pytest.raises(BrainError):
        brain.ask("hi")
    answer = json.loads(temporary_activity_log.read_text().splitlines()[-1])
    assert answer["status"] == "error" and "usage limit" in answer["reason"]


def test_parse_good_reply() -> None:
    stdout = json.dumps({"result": "You have 3 items.", "session_id": "abc", "is_error": False})
    reply = parse_reply(0, stdout, "")
    assert reply.text == "You have 3 items."
    assert reply.session_id == "abc"


@pytest.mark.parametrize(
    ("exit_code", "stdout", "stderr", "reason"),
    [
        (1, "", "login expired", "login expired"),
        (0, "not json", "", "not json"),
        (0, json.dumps({"result": "usage limit reached", "is_error": True}), "", "usage limit reached"),
    ],
)
def test_parse_errors_are_clear(exit_code: int, stdout: str, stderr: str, reason: str) -> None:
    """B-06: a failure becomes a BrainError with the real reason, never a crash."""
    with pytest.raises(BrainError, match=reason):
        parse_reply(exit_code, stdout, stderr)


# ---------- Kill switch (D-31) ----------

# A fake "brain": a Python process that starts a child (like Claude Code starting its MCP
# servers), prints the child's process id, and then waits for a minute.
SLOW_BRAIN = ("import subprocess, sys, time; "
              "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
              "print(child.pid, flush=True); time.sleep(60)")


def start_slow_brain() -> subprocess.Popen[str]:
    return subprocess.Popen([sys.executable, "-c", SLOW_BRAIN], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


def test_no_question_starts_while_stopped(monkeypatch: pytest.MonkeyPatch, temporary_activity_log: Path) -> None:
    """K-05: Claude is never started."""
    monkeypatch.setattr(brain, "_run_claude", lambda *arguments: pytest.fail("Claude was started"))
    killswitch.stop("panel")
    with pytest.raises(BrainError, match="Kairo is stopped"):
        brain.ask("hi")
    assert not temporary_activity_log.exists() or '"question"' not in temporary_activity_log.read_text(encoding="utf-8")


def test_the_switch_kills_the_brain_and_everything_it_started() -> None:
    """K-06: the brain and its child are both gone within about a second of the press."""
    process = start_slow_brain()
    child = psutil.Process(process.pid)
    deadline = time.monotonic() + 10
    while not child.children() and time.monotonic() < deadline:  # wait until the child is running
        time.sleep(0.05)
    family = [child, *child.children(recursive=True)]
    assert len(family) >= 2
    threading.Timer(0.5, killswitch.stop, args=("hotkey",)).start()
    started = time.monotonic()
    with pytest.raises(BrainError, match="Stopped by the kill switch"):
        brain.wait_for(process, timeout=30)
    assert time.monotonic() - started < 3
    assert not any(member.is_running() and member.status() != psutil.STATUS_ZOMBIE for member in family)


def test_a_timeout_also_kills_everything() -> None:
    """The old 5-minute timeout now kills the whole family too, so nothing runs on unseen."""
    process = start_slow_brain()
    with pytest.raises(BrainError, match="did not answer within 1 seconds"):
        brain.wait_for(process, timeout=1)
    assert process.poll() is not None


def test_a_normal_answer_still_comes_back() -> None:
    process = subprocess.Popen([sys.executable, "-c", "print('{\"result\": \"hi\"}')"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    stdout, _stderr = brain.wait_for(process, timeout=30)
    assert stdout.strip() == '{"result": "hi"}'
