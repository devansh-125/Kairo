"""Unit tests for agent/brain.py. Cases B-01 to B-10 and WB-01 to WB-10 in docs/TEST_CASES.md.

These never call the real Claude: they check the command and the reply parsing, and the warm
brain of a call runs a pretend Claude Code (tests/fake_claude_code.py).
"""

import json
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, ClassVar

import psutil
import pytest

from agent import approvals, brain, current_question, killswitch, memory, taint
from agent.brain import BrainError, LiveBrain, build_command, mcp_config, parse_reply
from config import PROJECT_ROOT
from servers import files_logic, files_server

CALL = "0123456789abcdef"


@pytest.fixture(autouse=True)
def claude_code_is_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests only build Claude Code's command, never run it, so they must not need it installed.
    GitHub's computer does not have it (D-49). test_claude_missing_gives_clear_error turns this off."""
    real_which = shutil.which

    def which(name: str, *args: Any, **kwargs: Any) -> str | None:
        return r"C:\fake\claude.exe" if name == "claude" else real_which(name, *args, **kwargs)

    monkeypatch.setattr(brain.shutil, "which", which)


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
    assert set(servers) == {"kairo-files", "kairo-system", "kairo-desktop", "kairo-browser", "kairo-memory"}
    assert value_after(command, "--allowedTools") == ("mcp__kairo-files,mcp__kairo-system,mcp__kairo-desktop,"
                                                      "mcp__kairo-browser,mcp__kairo-memory")  # memory: D-61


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


# ---------- A call's warm brain (D-43, stage 3): WB-01 to WB-10 ----------
# These start tests/fake_claude_code.py, a pretend Claude Code that speaks the same JSON lines.

FAKE_CLAUDE_CODE = Path(__file__).resolve().parent.parent / "fake_claude_code.py"


def fake_claude_code(session: str, resume: bool, call: str) -> list[str]:
    return [sys.executable, str(FAKE_CLAUDE_CODE), session, str(resume), call]


@pytest.fixture
def live() -> Iterator[Callable[..., LiveBrain]]:
    """Makes warm brains that run the fake Claude Code, and ends them all after the test."""
    made: list[LiveBrain] = []

    def make(session_id: str | None = None) -> LiveBrain:
        made.append(LiveBrain(session_id, command=fake_claude_code))
        return made[-1]

    yield make
    for each in made:
        each._end_when_free()


def launches(folder: Path) -> list[str]:
    """Each start of the fake Claude Code: "<process id> new" or "<process id> resume"."""
    file = folder / "launches.txt"
    return file.read_text().split("\n")[:-1] if file.exists() else []


def gone(pid: int) -> bool:
    """Has the process ended? Asks Windows only once: asking twice ("does it exist?", then "what is its
    status?") failed on GitHub when the process ended between the two questions (a race)."""
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def eventually(check: Callable[[], bool], seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while not check() and time.monotonic() < deadline:
        time.sleep(0.05)
    return check()


def test_one_warm_brain_answers_the_whole_call(live: Callable[..., LiveBrain], temporary_data_dir: Path,
                                               temporary_activity_log: Path) -> None:
    """WB-01: started when the call starts; ONE process answers every question."""
    call = live()
    call.start()
    pids = {call.ask("who are you?").text.split()[1] for _ in range(3)}
    assert len(pids) == 1
    assert launches(temporary_data_dir) == [f"{pids.pop()} new"]
    asked = [json.loads(line) for line in temporary_activity_log.read_text(encoding="utf-8").splitlines()
             if '"question"' in line]
    assert [line["warm"] for line in asked] == [True, True, True]  # even the first: it started with the call


def test_the_warm_command_has_every_lock() -> None:
    """WB-02: the same locks as every other question, plus JSON lines in and out."""
    command = brain.build_live_command("chat-A", False, CALL)
    assert value_after(command, "--tools") == ""
    assert "--strict-mcp-config" in command
    assert value_after(command, "--allowedTools") == value_after(build_command("hi"), "--allowedTools")
    assert value_after(command, "--permission-mode") == "dontAsk"
    assert value_after(command, "--setting-sources") == ""
    assert value_after(command, "--system-prompt") == brain.SYSTEM_PROMPT
    assert "live voice call" in value_after(command, "--append-system-prompt")
    assert value_after(command, "--input-format") == value_after(command, "--output-format") == "stream-json"
    assert "--include-partial-messages" in command  # the answer in pieces while Claude writes it (D-69)
    assert value_after(command, "--session-id") == "chat-A" and "--resume" not in command
    for server in json.loads(value_after(command, "--mcp-config"))["mcpServers"].values():
        assert server["args"][1:] == ["--call", CALL, "--session", "chat-A"]  # no fixed "--request"
    resumed = brain.build_live_command("chat-A", True, CALL)
    assert value_after(resumed, "--resume") == "chat-A" and "--session-id" not in resumed


def test_the_brain_knows_its_hands_work_in_every_app() -> None:
    """HA-12 (D-70): every app, the never list, and running code stays the user's; the old browsers-only rule
    is gone."""
    prompt = " ".join(brain.SYSTEM_PROMPT.split())  # one line: the prompt is wrapped for reading
    assert "hands in every app and every browser window" in prompt
    assert "Never File Explorer, the desktop, the taskbar, the Start menu or Settings" in prompt
    assert "in a terminal never Enter or paste" in prompt and "never Run, Debug or F5" in prompt
    assert "other than browsers" not in prompt


# ---------- My profile in every answer (D-71): PF-05 to PF-07, PF-09 ----------

NOTES_FACT = "The user's college notes are in D:\\College"


class FakeProcess:
    """Stands in for Claude Code's process: keeps the command, never starts anything."""

    commands: ClassVar[list[list[str]]] = []
    returncode, pid = 0, 0

    def __init__(self, command: list[str], **_options: Any) -> None:
        FakeProcess.commands.append(command)


@pytest.fixture
def fake_claude_process(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    FakeProcess.commands = []
    monkeypatch.setattr(brain.subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(brain, "wait_for", lambda process: (json.dumps({"result": "Opened it.", "session_id": "s1"}), ""))
    return FakeProcess.commands


def test_claude_code_gets_my_profile_in_its_system_prompt(fake_claude_process: list[list[str]],
                                                          temporary_activity_log: Path) -> None:
    """PF-06, PF-07: in the added system prompt, never in the question, never in the log; a call gets it next to
    the spoken style."""
    memory.remember(NOTES_FACT)
    assert brain.ask("open my college notes").text == "Opened it."
    [command] = fake_claude_process
    assert NOTES_FACT in value_after(command, "--append-system-prompt")
    assert value_after(command, "-p") == "open my college notes"
    assert value_after(command, "--system-prompt") == brain.SYSTEM_PROMPT  # the rules themselves never change
    assert "College" not in temporary_activity_log.read_text(encoding="utf-8")
    added = value_after(brain.build_live_command("chat-A", False, CALL), "--append-system-prompt")
    assert NOTES_FACT in added and "live voice call" in added


def test_a_question_that_got_my_profile_is_marked_private(fake_claude_process: list[list[str]]) -> None:
    """PF-09 (D-37): the profile is my private data, like search_memory; nothing remembered, no mark."""
    brain.ask("hi")
    assert not taint.is_private("another question", "s1")
    assert "--append-system-prompt" not in fake_claude_process[0]  # nothing remembered: nothing added
    memory.remember(NOTES_FACT)
    brain.ask("open my college notes")
    assert taint.is_private("another question", "s1")


def test_memory_never_stops_a_question(monkeypatch: pytest.MonkeyPatch,
                                       fake_claude_process: list[list[str]]) -> None:
    """PF-05: memory.db cannot be read: no profile, and the question still gets its answer."""
    def broken(*_arguments: Any) -> str:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(memory, "profile_note", broken)
    assert brain.profile_for("q1") == ""
    assert brain.ask("hi").text == "Opened it."
    assert "--append-system-prompt" not in fake_claude_process[0]


def test_the_calls_style_is_never_a_frozen_chat_prompt() -> None:
    """WB-10: Claude Code freezes a conversation's first system prompt; a call after typed chat must
    still get the spoken style, so the call turns that off."""
    assert value_after(brain.build_live_command("chat-A", True, CALL), "--system-prompt-snapshot") == "off"


def test_each_question_of_a_call_has_its_own_id(live: Callable[..., LiveBrain]) -> None:
    """WB-03: a new id on the board for each question; a card comes back with its own answer only,
    and after I decide, the next question starts with Kairo's note."""
    call = live()
    first, second = (call.ask("who are you?").text.split()[-1] for _ in range(2))
    assert first != second
    [ticket] = call.ask("hand it over").tickets
    assert call.ask("who are you?").tickets == []
    approvals.approve(ticket.id, by="panel")
    assert call.ask("echo").text.startswith(f"[Kairo: approval {ticket.id}")


def test_words_before_a_tool_are_given_at_once(live: Callable[..., LiveBrain]) -> None:
    """WB-05: "Let me check your battery." arrives while the tool runs; the reply is only the answer."""
    heard: list[tuple[str, float]] = []
    reply = live().ask("what's my battery?", on_progress=lambda words: heard.append((words, time.monotonic())))
    answered = time.monotonic()
    assert [words for words, _ in heard] == ["Let me check your battery."]
    assert answered - heard[0][1] >= 0.4  # said during the 0.5 s tool, not together with the answer
    assert reply.text == "It is full."


def test_sentences_come_while_claude_still_writes(live: Callable[..., LiveBrain]) -> None:
    """SV-08 (D-69): "On it." before the tool; the answer's first sentences 0.6 s before the answer is done;
    never a sub-agent's words; the reply's text is unchanged and marked as already said."""
    heard: list[tuple[str | None, float]] = []
    reply = live().ask("stream it", on_speech=lambda words: heard.append((words, time.monotonic())))
    answered = time.monotonic()
    assert [words for words, _ in heard] == ["On it.", None, "Your battery is full.", "It is charging.",
                                             "Unplug it soon.", None]
    assert answered - heard[2][1] >= 0.5  # said while Claude still wrote the last sentence
    assert reply.text == "Your battery is full. It is charging. Unplug it soon." and reply.spoken


def test_without_a_listener_nothing_is_marked_said(live: Callable[..., LiveBrain]) -> None:
    """SV-07: no on_speech (typed chat's way) = the reply is not marked as said."""
    assert live().ask("stream it").spoken is False


def test_the_switch_ends_a_warm_brain_mid_answer(live: Callable[..., LiveBrain], temporary_data_dir: Path) -> None:
    """WB-06 (D-31): the brain and what it started (its servers) are gone within about a second."""
    call = live()
    children = temporary_data_dir / "children.txt"

    def stop_once_its_child_runs() -> None:
        eventually(children.exists)
        killswitch.stop("hotkey")

    threading.Thread(target=stop_once_its_child_runs, daemon=True).start()
    with pytest.raises(BrainError, match="Stopped by the kill switch"):
        call.ask("hang on")
    family = [int(launches(temporary_data_dir)[0].split()[0]), int(children.read_text().split()[0])]
    assert eventually(lambda: all(gone(pid) for pid in family), seconds=3)
    assert not current_question.board_file(call.call).exists()


def test_a_brain_from_before_a_stop_is_never_reused(live: Callable[..., LiveBrain], temporary_data_dir: Path) -> None:
    """WB-07 (D-31): stop while idle, Resume: a NEW Claude Code answers, in the same conversation."""
    call = live()
    first = call.ask("who are you?").text.split()[1]
    killswitch.stop("panel")
    with pytest.raises(BrainError, match="Kairo is stopped"):
        call.ask("who are you?")
    killswitch.resume("panel")
    second = call.ask("who are you?").text.split()[1]
    assert second != first
    assert launches(temporary_data_dir) == [f"{first} new", f"{second} resume"]


def test_a_brain_that_dies_is_replaced_and_resumes(live: Callable[..., LiveBrain], temporary_data_dir: Path) -> None:
    """WB-08: the reason is shown, and the next question resumes the conversation in a new one."""
    call = live()
    with pytest.raises(BrainError, match="stopped in the middle of the answer: boom"):
        call.ask("crash please")
    assert call.ask("who are you?").text.startswith("pid")
    assert [line.split()[1] for line in launches(temporary_data_dir)] == ["new", "resume"]


def test_a_brain_that_never_answers_is_ended(live: Callable[..., LiveBrain], temporary_data_dir: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """WB-08: the timeout ends it and everything it started."""
    monkeypatch.setattr(brain, "TIMEOUT_SECONDS", 1)
    call = live()
    with pytest.raises(BrainError, match="did not answer within 1 seconds"):
        call.ask("hang on")
    assert eventually(lambda: gone(int(launches(temporary_data_dir)[0].split()[0])), seconds=3)


def test_an_error_answer_is_clear(live: Callable[..., LiveBrain]) -> None:
    """B-06 in a call: Claude's own reason, never a crash."""
    with pytest.raises(BrainError, match="usage limit reached"):
        live().ask("limit")


def test_a_conversation_claude_never_saved_starts_again(live: Callable[..., LiveBrain],
                                                         temporary_data_dir: Path) -> None:
    """WB-08: told to resume a conversation it never saved ("No conversation found", seen 2026-11-30):
    once, Kairo starts it anew with the same id, and the question is answered."""
    call = live("never-saved-conversation")
    assert call.ask("who are you?").text.startswith("pid")
    assert [line.split()[1] for line in launches(temporary_data_dir)] == ["resume", "new"]


def test_hanging_up_ends_an_idle_brain(live: Callable[..., LiveBrain]) -> None:
    """WB-09: it ends at once, the board goes away, and the call takes no more questions."""
    call = live()
    pid = int(call.ask("who are you?").text.split()[1])
    assert current_question.board_file(call.call).exists()
    call.close()
    assert eventually(lambda: gone(pid))
    assert eventually(lambda: not current_question.board_file(call.call).exists())
    with pytest.raises(BrainError, match="The call has ended"):
        call.ask("who are you?")


def test_hanging_up_mid_answer_lets_the_answer_finish(live: Callable[..., LiveBrain]) -> None:
    """WB-09: never half a task: the answer comes, then the brain ends."""
    call = live()
    call.start()
    pid = call._running.process.pid if call._running else 0
    answers: list[str] = []
    asking = threading.Thread(target=lambda: answers.append(call.ask("slow one").text))
    asking.start()
    # Hang up only once the question is really being answered. A fixed 0.5 s wait failed on a busy laptop
    # (2026-12-02): the hang-up came first, and an ended call rightly refuses a new question.
    assert eventually(lambda: call._turn.locked())
    time.sleep(0.2)
    call.close()
    asking.join(timeout=10)
    assert answers == ["done"]
    assert eventually(lambda: gone(pid))
