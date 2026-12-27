"""Unit tests for agent/loop.py, Kairo's own agent loop (Phase 2, D-57 and D-58).
Cases LP-01 to LP-14, PL-01 to PL-13, RT-02 to RT-07 and NU-01 to NU-07 in docs/TEST_CASES.md.

The model is a FakeModel (a script of turns), and the tools are small MCP servers in this process, so every test
gives the same result and needs no Ollama. Two tests use the REAL system server: once in this process, once
started as its own program over stdio, exactly as `.\\kairo --own-loop` does.
"""

import json
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mcp.client.stdio import StdioServerParameters
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from agent import approvals, killswitch, loop, memory, planner, taint
from agent.brain import SERVERS, SPOKEN_STYLE, STOPPED_ANSWER, BrainError, Reply
from agent.model import FakeModel, ModelError, ToolCall, Turn
from agent.planner import PlanAnswer
from servers import system_server

BATTERY = ToolCall("battery", {})
PLAN = ToolCall("propose_plan", {"steps": ["Make folder A", "Make folder B"]})
READ, WRITE, DANGEROUS = ({"kairo_level": level} for level in ("READ", "WRITE", "DANGEROUS"))
FAKE_TOOLS = ["battery", "broken", "press_stop", "ask_me_in_chrome", "make_folder", "locked", "read_note", "mystery"]


@pytest.fixture(autouse=True)
def fresh_conversations() -> None:
    """Each test starts with no remembered conversations."""
    loop._conversations.clear()


@pytest.fixture
def ran() -> list[str]:
    """The fake tools that really ran, in order."""
    return []


@pytest.fixture
def tools(ran: list[str]) -> dict[str, Any]:
    """A small fake MCP server in this process. Each tool declares its level like Kairo's real servers do
    (servers/tool_runner.py), because the plan gate reads it (D-58)."""
    server = MCPServer(name="fake")

    @server.tool(meta=READ)
    def battery() -> dict[str, Any]:
        """The battery level."""
        ran.append("battery")
        return {"percent": 80, "plugged_in": False}

    @server.tool(meta=READ)
    def broken() -> dict[str, Any]:
        """Always fails, like a disk that is not ready."""
        ran.append("broken")
        raise ToolError("The disk is not ready.")

    @server.tool(meta=READ)
    def press_stop() -> dict[str, Any]:
        """Presses the kill switch, as I would from the panel while this tool runs."""
        ran.append("press_stop")
        killswitch.stop("panel")
        return {}

    @server.tool(meta=DANGEROUS)
    def ask_me_in_chrome() -> dict[str, Any]:
        """Makes a card, like a DANGEROUS tool: it never acts, it only asks (D-25)."""
        ran.append("ask_me_in_chrome")
        ticket = approvals.create("browser_handoff", {"task": "log in to LinkedIn", "tab": 1}, request="req-1")
        return {"needs_approval": True, "ticket": ticket.id}

    @server.tool(meta=WRITE)
    def make_folder(name: str) -> dict[str, Any]:
        """Makes a folder, like create_folder: a change, made without asking."""
        ran.append(f"make_folder {name}")
        return {"made": name}

    @server.tool(meta=WRITE)
    def locked(name: str) -> dict[str, Any]:
        """A change that fails, so nothing changed."""
        ran.append(f"locked {name}")
        raise ToolError("The folder is locked.")

    @server.tool(meta=READ)
    def read_note(name: str) -> dict[str, Any]:
        """Reading a note that is never there."""
        ran.append(f"read_note {name}")
        raise ToolError(f"{name} was not found.")

    @server.tool()
    def mystery() -> dict[str, Any]:
        """A tool whose server declares no level: it counts as a change."""
        ran.append("mystery")
        return {}

    return {"fake": server}


def log_lines(log: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


# ---------- Think, act, repeat ----------


def test_a_tool_answer_goes_back_to_the_model_and_its_words_are_the_answer(
        tools: dict[str, Any], ran: list[str], temporary_activity_log: Path) -> None:
    """LP-01: the model asks for battery, the loop calls it through MCP, the model reads the result and answers."""
    model = FakeModel(Turn("", [BATTERY], tokens=4900), Turn("Your battery is at 80%.", tokens=4950))
    reply = loop.ask("What's my battery level?", model=model, servers=tools)
    assert reply.text == "Your battery is at 80%." and reply.tickets == [] and ran == ["battery"]
    assert model.tools == [*FAKE_TOOLS, "propose_plan"]  # the servers' tools, then the loop's own plan tool
    first, second = model.seen
    assert first[0]["role"] == "system" and first[1:] == [{"role": "user", "content": "What's my battery level?"}]
    assert second[-2:] == [
        {"role": "assistant", "content": "", "tool_calls": [{"type": "function", "function": {"name": "battery",
                                                                                              "arguments": {}}}]},
        {"role": "tool", "tool_name": "battery", "content": '{"percent": 80, "plugged_in": false}'}]
    lines = log_lines(temporary_activity_log)
    assert [line["event"] for line in lines] == ["question", "loop_step", "loop_step", "answer"]
    assert lines[0]["brain"] == "own loop (fake)"
    assert [(line["step"], line["tools"], line["tokens"]) for line in lines[1:3]] == [(1, ["battery"], 4900),
                                                                                      (2, [], 4950)]
    assert (lines[3]["status"], lines[3]["steps"], lines[3]["tokens"]) == ("ok", 2, 9850)
    assert "80%" not in temporary_activity_log.read_text(encoding="utf-8")  # the answer's words are never logged


def test_words_alone_are_the_answer_and_no_tool_runs(tools: dict[str, Any], ran: list[str]) -> None:
    """LP-02: "hello" needs no tool: one model call, nothing runs."""
    model = FakeModel(Turn("Hello! How can I help?"))
    assert loop.ask("hello", model=model, servers=tools).text == "Hello! How can I help?"
    assert len(model.seen) == 1 and ran == []


@pytest.mark.parametrize(("call", "words"), [
    (ToolCall("format_disk", {}), "Error: there is no tool called 'format_disk'. Use only the tools you were given."),
    (ToolCall("battery", {"_unreadable": "{oops"}), "Error: your arguments were not valid JSON."),
    (ToolCall("broken", {}), "Error executing tool broken: The disk is not ready."),
])
def test_a_problem_with_a_tool_is_told_to_the_model_not_the_end(
        tools: dict[str, Any], ran: list[str], call: ToolCall, words: str) -> None:
    """LP-03: a tool that does not exist, arguments that are not JSON, a tool that fails: the model reads the
    reason and may try another way. The loop goes on."""
    model = FakeModel(Turn("", [call]), Turn("Sorry, I could not do that."))
    assert loop.ask("do it", model=model, servers=tools).text == "Sorry, I could not do that."
    told = model.seen[1][-1]
    assert told["role"] == "tool" and told["content"].startswith(words)
    assert "battery" not in ran  # unreadable arguments: the tool is not called at all


def test_it_stops_after_max_steps(tools: dict[str, Any], ran: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """LP-04: a model that asks for tools forever is stopped after MAX_STEPS model calls."""
    monkeypatch.setattr(loop, "MAX_STEPS", 3)
    model = FakeModel(*[Turn("", [BATTERY]) for _ in range(5)])
    assert loop.ask("battery?", model=model, servers=tools).text.startswith("I stopped after 3 steps")
    assert len(model.seen) == 3 and ran == ["battery"] * 3


def test_it_stops_when_the_token_budget_is_used(tools: dict[str, Any], ran: list[str],
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """LP-05: over TOKEN_BUDGET, the tools it asked for do not run."""
    monkeypatch.setattr(loop, "TOKEN_BUDGET", 1000)
    reply = loop.ask("battery?", model=FakeModel(Turn("", [BATTERY], tokens=1500)), servers=tools)
    assert reply.text.startswith("I stopped: this question used more than 1,000 tokens") and ran == []


def test_an_empty_answer_says_to_ask_again(tools: dict[str, Any]) -> None:
    """LP-02: no words and no tools: never an empty reply."""
    assert loop.ask("hm", model=FakeModel(Turn("")), servers=tools).text.startswith("Kairo's model gave no answer")


# ---------- The kill switch (D-31) ----------


def test_nothing_starts_while_kairo_is_stopped(tools: dict[str, Any]) -> None:
    """LP-06: stopped before the question: the model is never asked."""
    killswitch.stop("panel")
    model = FakeModel(Turn("hi"))
    with pytest.raises(BrainError, match="Kairo is stopped"):
        loop.ask("hello", model=model, servers=tools)
    assert model.seen == []


def test_a_stop_during_a_tool_ends_the_question_before_the_next_tool(
        tools: dict[str, Any], ran: list[str], temporary_activity_log: Path) -> None:
    """LP-06: the switch is pressed while a tool runs: the next tool and the next model call never happen."""
    model = FakeModel(Turn("", [ToolCall("press_stop", {}), BATTERY]), Turn("done"))
    with pytest.raises(BrainError, match=STOPPED_ANSWER):
        loop.ask("go", model=model, servers=tools)
    assert ran == ["press_stop"] and len(model.seen) == 1
    last = log_lines(temporary_activity_log)[-1]
    assert (last["event"], last["status"], last["reason"]) == ("answer", "error", STOPPED_ANSWER)


def test_a_problem_inside_a_connection_still_reaches_the_terminal_as_a_brain_error() -> None:
    """LP-06: the MCP library wraps it in an exception group; Kairo unwraps it (DEVLOG 2026-12-05)."""
    async def stopped() -> tuple[str, int, int]:
        raise ExceptionGroup("unhandled errors in a TaskGroup", [BrainError(STOPPED_ANSWER)])

    async def broken() -> tuple[str, int, int]:
        raise ExceptionGroup("unhandled errors in a TaskGroup", [OSError("pipe closed")])

    with pytest.raises(BrainError, match=STOPPED_ANSWER):
        loop._run(stopped())
    with pytest.raises(BrainError, match=r"unexpected problem \(OSError: pipe closed\)"):
        loop._run(broken())


class SlowModel:
    """A model that thinks until it is released (or 10 s), like qwen3 on a busy GPU."""

    name = "slow"

    def __init__(self) -> None:
        self.release = threading.Event()

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        self.release.wait(10)
        return Turn("too late")


def test_a_stop_while_the_model_thinks_ends_the_question_at_once(tools: dict[str, Any]) -> None:
    """LP-07: the answer in progress is dropped within about CHECK_SECONDS, not after the model finishes."""
    model = SlowModel()
    threading.Timer(0.3, killswitch.stop, ["panel"]).start()
    started = time.monotonic()
    try:
        with pytest.raises(BrainError, match=STOPPED_ANSWER):
            loop.ask("think hard", model=model, servers=tools)
    finally:
        model.release.set()
    assert time.monotonic() - started < 3


# ---------- Errors from the model or a server ----------


class BrokenModel:
    name = "broken"

    def __init__(self, error: Exception) -> None:
        self.error = error

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        raise self.error


def test_a_model_problem_becomes_a_clear_brain_error(tools: dict[str, Any], temporary_activity_log: Path) -> None:
    """LP-08: Ollama closed: the same sentence reaches me (the terminal prints BrainError), and the log says so."""
    with pytest.raises(BrainError, match="Ollama is not running"):
        loop.ask("hi", model=BrokenModel(ModelError("Ollama is not running, start it.")), servers=tools)
    with pytest.raises(BrainError, match=r"unexpected problem \(KeyError"):
        loop.ask("hi", model=BrokenModel(KeyError("message")), servers=tools)
    assert [line["status"] for line in log_lines(temporary_activity_log) if line["event"] == "answer"] == ["error"] * 2


def test_a_server_that_does_not_start_is_named() -> None:
    """LP-08: a server program that dies at once: which server, and why, never a raw traceback."""
    dead = StdioServerParameters(command=sys.executable, args=["-c", "import sys; sys.exit(1)"])
    with pytest.raises(BrainError, match="Kairo's kairo-files server did not start"):
        loop.ask("hi", model=FakeModel(Turn("hi")), servers={"kairo-files": dead})


# ---------- The conversation, cards and settings ----------


def test_a_conversation_remembers_questions_and_answers_but_not_tool_steps(tools: dict[str, Any]) -> None:
    """LP-09: the second question sees the first question and answer; another conversation sees nothing."""
    loop.ask("battery?", session_id="s1", model=FakeModel(Turn("", [BATTERY]), Turn("80%.")), servers=tools)
    second = FakeModel(Turn("Yes, it is fine."))
    loop.ask("is that ok?", session_id="s1", model=second, servers=tools)
    assert second.seen[0][1:] == [{"role": "user", "content": "battery?"}, {"role": "assistant", "content": "80%."},
                                  {"role": "user", "content": "is that ok?"}]
    other = FakeModel(Turn("Hi."))
    loop.ask("hello", session_id="s2", model=other, servers=tools)
    assert other.seen[0][1:] == [{"role": "user", "content": "hello"}]
    loop.forget("s1")
    assert "s1" not in loop._conversations


def test_only_the_latest_questions_are_remembered(tools: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """LP-09: HISTORY_MESSAGES keeps a small model's memory from filling up."""
    monkeypatch.setattr(loop, "HISTORY_MESSAGES", 4)
    for number in range(3):
        loop.ask(f"q{number}", session_id="s1", model=FakeModel(Turn(f"a{number}")), servers=tools)
    assert [message["content"] for message in loop._conversations["s1"]] == ["q1", "a1", "q2", "a2"]


def test_a_card_comes_back_with_the_reply_and_its_result_is_told_next_time(
        tools: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """LP-10: a tool that makes a card: the reply carries the ticket (the terminal and the panel show it).
    After I approve, the next question starts with Kairo's note, like with Claude Code (D-25)."""
    monkeypatch.setattr(loop, "new_request_id", lambda: "req-1")
    model = FakeModel(Turn("", [ToolCall("ask_me_in_chrome", {})]), Turn("Please log in; approve the card."))
    reply = loop.ask("log me in to LinkedIn", session_id="s1", model=model, servers=tools)
    assert [ticket.action for ticket in reply.tickets] == ["browser_handoff"]
    approvals.approve(reply.tickets[0].id, by="panel")
    later = FakeModel(Turn("Thanks."))
    loop.ask("done?", session_id="s1", model=later, servers=tools)
    told = later.seen[0][-1]["content"]
    assert told.startswith(f"[Kairo: approval {reply.tickets[0].id}") and told.endswith("\n\ndone?")
    assert loop._conversations["s1"][-2] == {"role": "user", "content": "done?"}  # my words, not the note


def test_each_server_is_told_the_question_and_the_conversation() -> None:
    """LP-11: files, system, desktop and memory (no browser: D-57; memory: D-61), started like brain.py starts them,
    with my settings."""
    specs = loop.server_specs("req-1", "sess-1")
    assert tuple(specs) == loop.LOOP_SERVERS == ("kairo-files", "kairo-system", "kairo-desktop", "kairo-memory")
    for name, spec in specs.items():
        assert spec.command == sys.executable
        assert spec.args == [str(SERVERS[name]), "--request", "req-1", "--session", "sess-1"]
        assert spec.env is not None and spec.env["KAIRO_DATA_DIR"]  # the tests' data folder reaches the server


def test_the_rules_have_today_my_home_folder_and_the_spoken_style() -> None:
    """LP-11: the model knows the date and where my folders are; in a call it answers for the ear."""
    prompt = loop.system_prompt(now=datetime(2026, 12, 5))
    assert "Today is Saturday 05 December 2026." in prompt and str(Path.home() / "Downloads") in prompt
    assert SPOKEN_STYLE not in prompt and loop.system_prompt(spoken=True).endswith(SPOKEN_STYLE)


def test_the_own_loop_gets_my_profile_fresh_each_question(tools: dict[str, Any]) -> None:
    """PF-08, PF-09 (D-71): the facts I asked Kairo to remember sit in the system message, after the rules; a fact
    saved since shows in the next question; the question is marked private (D-37)."""
    memory.remember("The user's college notes are in D:\\College")
    first = FakeModel(Turn("Opened."))
    loop.ask("open my college notes", session_id="s1", model=first, servers=tools)
    rules = first.seen[0][0]["content"]
    assert rules.startswith(loop.system_prompt().split("\n")[0]) and "D:\\College" in rules
    assert "D:\\College" not in first.seen[0][-1]["content"]  # never in my question
    assert taint.is_private("another question", "s1")
    memory.remember("The user's favourite editor is VS Code")
    second = FakeModel(Turn("Sure."))
    loop.ask("and my editor?", session_id="s1", model=second, servers=tools)
    assert "VS Code" in second.seen[0][0]["content"]


def test_without_memories_the_rules_are_unchanged(tools: dict[str, Any]) -> None:
    """PF-02 in the loop: nothing remembered, nothing added, no private mark."""
    model = FakeModel(Turn("Hi."))
    loop.ask("hello", session_id="s2", model=model, servers=tools)
    assert model.seen[0][0]["content"] == loop.system_prompt()
    assert not taint.is_private("another question", "s2")


def test_long_results_are_cut_and_pictures_are_named() -> None:
    """LP-12: a huge tool result never fills the model's memory; a picture becomes a short note."""
    huge = SimpleNamespace(structured_content={"text": "x" * 20_000}, is_error=False, content=[])
    text = loop._result_text(huge)
    assert len(text) < loop.MAX_RESULT_CHARS + 100 and text.endswith("ask for less)")
    picture = SimpleNamespace(structured_content=None, is_error=False, content=[SimpleNamespace(type="image")])
    assert loop._result_text(picture) == "[a picture: this model cannot see pictures]"


# ---------- Plan first, then act (D-58) ----------


def make(name: str) -> ToolCall:
    return ToolCall("make_folder", {"name": name})


def tool_answers(messages: list[dict[str, Any]], name: str) -> list[str]:
    """What the model was told about each call of this tool."""
    return [message["content"] for message in messages if message["role"] == "tool" and message["tool_name"] == name]


def paused(tools: dict[str, Any], *turns: Turn, session: str = "s1") -> Reply:
    """Ask a question whose model ends with a plan (PLAN unless the turns say otherwise)."""
    reply = loop.ask("make A and B", session_id=session, model=FakeModel(*(turns or (Turn("", [PLAN]),))),
                     servers=tools)
    assert reply.plan, "the question should have paused at a plan"
    return reply


def test_the_plan_tool_is_offered_and_the_rules_ask_for_a_plan(tools: dict[str, Any]) -> None:
    """PL-01"""
    model = FakeModel(Turn("Hi."))
    loop.ask("hi", model=model, servers=tools)
    assert model.tools[-1] == "propose_plan" and planner.PLAN_RULE in model.seen[0][0]["content"]


def test_looking_around_and_one_change_need_no_plan(tools: dict[str, Any], ran: list[str]) -> None:
    """PL-02: READ tools never need a plan; one change runs at once."""
    model = FakeModel(Turn("", [BATTERY] * 3), Turn("", [BATTERY] * 2), Turn("", [make("A")]), Turn("Done."))
    reply = loop.ask("look around, then make A", model=model, servers=tools)
    assert (reply.text, reply.plan) == ("Done.", []) and ran == ["battery"] * 5 + ["make_folder A"]


def test_two_changes_at_once_are_held(tools: dict[str, Any], ran: list[str]) -> None:
    """PL-03: neither runs, and the model hears why; a tool without a level counts as a change."""
    model = FakeModel(Turn("", [make("A"), make("B")]), Turn("", [ToolCall("mystery", {}), make("C")]), Turn("Hm."))
    loop.ask("make A and B", model=model, servers=tools)
    assert ran == []
    assert tool_answers(model.seen[1], "make_folder") == [planner.HOLD_FOR_PLAN] * 2
    assert tool_answers(model.seen[2], "mystery") == [planner.HOLD_FOR_PLAN]


def test_a_second_change_later_is_held(tools: dict[str, Any], ran: list[str]) -> None:
    """PL-04: a failed change changed nothing, so it does not use up the one free change."""
    model = FakeModel(Turn("", [ToolCall("locked", {"name": "X"})]), Turn("", [make("A")]), Turn("", [make("B")]),
                      Turn("I need a plan."))
    loop.ask("make X, A and B", model=model, servers=tools)
    assert ran == ["locked X", "make_folder A"]
    assert tool_answers(model.seen[3], "make_folder") == ['{"made": "A"}', planner.HOLD_FOR_PLAN]


def test_a_plan_pauses_the_question(tools: dict[str, Any], ran: list[str], temporary_activity_log: Path) -> None:
    """PL-05: the reply carries the steps and the model's words; nothing more runs, nothing is remembered yet,
    and the log has the number of steps, never their words."""
    steps = ["Make the folder Alpha", "Make the folder Beta", "Tell the user"]
    model = FakeModel(Turn("", [BATTERY]), Turn("This is what I will do.", [ToolCall("propose_plan", {"steps": steps})]))
    reply = loop.ask("make two folders", session_id="s1", model=model, servers=tools)
    assert (reply.plan, reply.text) == (steps, "This is what I will do.") and ran == ["battery"]
    assert len(model.seen) == 2 and "s1" not in loop._conversations
    lines = log_lines(temporary_activity_log)
    assert [line["event"] for line in lines] == ["question", "loop_step", "loop_step", "loop_plan"]
    assert (lines[-1]["status"], lines[-1]["steps"]) == ("waiting", 3)
    assert "Alpha" not in temporary_activity_log.read_text(encoding="utf-8")


def test_without_words_the_plan_gets_a_short_introduction(tools: dict[str, Any]) -> None:
    """PL-05: the model sent only the plan."""
    assert paused(tools).text == loop.PLAN_INTRO


def test_ok_goes_on_in_the_same_conversation(tools: dict[str, Any], ran: list[str],
                                             temporary_activity_log: Path) -> None:
    """PL-06: the model still sees what it looked at, hears "ok", and both changes run."""
    paused(tools, Turn("", [BATTERY]), Turn("", [PLAN]))
    after = FakeModel(Turn("", [make("A"), make("B")]), Turn("Made A and B."))
    reply = loop.answer_plan("s1", PlanAnswer("ok"), model=after, servers=tools)
    assert (reply.text, reply.plan) == ("Made A and B.", []) and ran == ["battery", "make_folder A", "make_folder B"]
    assert tool_answers(after.seen[0], "battery") == ['{"percent": 80, "plugged_in": false}']
    assert tool_answers(after.seen[0], "propose_plan") == [planner.SAID_OK]
    assert loop._conversations["s1"] == [{"role": "user", "content": "make A and B"},
                                         {"role": "assistant", "content": "Made A and B."}]
    last = log_lines(temporary_activity_log)[-1]
    assert (last["event"], last["status"], last["steps"]) == ("answer", "ok", 4)  # 2 model calls before, 2 after


def test_no_ends_it_and_nothing_more_runs(tools: dict[str, Any], ran: list[str]) -> None:
    """PL-07"""
    paused(tools)
    after = FakeModel(Turn("", [make("A")]))
    reply = loop.answer_plan("s1", PlanAnswer("no"), model=after, servers=tools)
    assert reply.text == loop.NO_PLAN_ANSWER and after.seen == [] and ran == []


def test_a_change_makes_a_new_plan(tools: dict[str, Any], ran: list[str]) -> None:
    """PL-08: the model reads my words and plans again; still nothing changed."""
    paused(tools)
    after = FakeModel(Turn("", [ToolCall("propose_plan", {"steps": ["Make folder A"]})]))
    reply = loop.answer_plan("s1", PlanAnswer("change", "skip B"), model=after, servers=tools)
    assert reply.plan == ["Make folder A"] and ran == []
    assert '"skip B"' in tool_answers(after.seen[0], "propose_plan")[0]


def test_a_plan_the_terminal_cannot_show_is_sent_back(tools: dict[str, Any]) -> None:
    """PL-09: a bad plan is an "Error:" for the model, never a pause."""
    model = FakeModel(Turn("", [ToolCall("propose_plan", {"steps": []})]), Turn("Sorry."))
    assert loop.ask("tidy", model=model, servers=tools).plan == []
    assert tool_answers(model.seen[1], "propose_plan")[0].startswith("Error: your plan has no steps")


@pytest.mark.parametrize("calls", [[make("A"), PLAN], [PLAN, make("A")]], ids=["change first", "plan first"])
def test_nothing_changes_while_a_plan_waits(tools: dict[str, Any], ran: list[str], calls: list[ToolCall]) -> None:
    """PL-10: a change in the same turn as the plan waits for my answer, wherever it is in the turn."""
    paused(tools, Turn("", calls))
    after = FakeModel(Turn("OK."))
    loop.answer_plan("s1", PlanAnswer("ok"), model=after, servers=tools)
    assert ran == [] and tool_answers(after.seen[0], "make_folder") == [planner.HOLD_WHILE_WAITING]


def test_the_kill_switch_beats_a_waiting_plan(tools: dict[str, Any], ran: list[str]) -> None:
    """PL-11: a stop while the plan waits (even with a quick Resume) ends it for good."""
    paused(tools)
    killswitch.stop("panel")
    killswitch.resume("panel")
    after = FakeModel(Turn("", [make("A")]))
    with pytest.raises(BrainError, match=STOPPED_ANSWER):
        loop.answer_plan("s1", PlanAnswer("ok"), model=after, servers=tools)
    with pytest.raises(BrainError, match="No plan is waiting"):
        loop.answer_plan("s1", PlanAnswer("ok"), model=after, servers=tools)
    assert after.seen == [] and ran == []


def test_old_missing_and_replaced_plans(tools: dict[str, Any], ran: list[str]) -> None:
    """PL-12"""
    paused(tools)
    with pytest.raises(BrainError, match="waited more than 10 minutes"):
        loop.answer_plan("s1", PlanAnswer("ok"), model=FakeModel(), servers=tools,
                         now=datetime.now() + timedelta(minutes=11))
    with pytest.raises(BrainError, match="No plan is waiting"):
        loop.answer_plan("s1", PlanAnswer("ok"), model=FakeModel(), servers=tools)
    paused(tools)
    loop.ask("never mind: battery?", session_id="s1", model=FakeModel(Turn("80%.")), servers=tools)
    with pytest.raises(BrainError, match="No plan is waiting"):
        loop.answer_plan("s1", PlanAnswer("ok"), model=FakeModel(), servers=tools)
    assert ran == []


def test_the_limits_cover_the_whole_task(tools: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """PL-13: the plan's model call counts, so after ok only 2 of the 3 steps are left."""
    monkeypatch.setattr(loop, "MAX_STEPS", 3)
    paused(tools)
    after = FakeModel(*[Turn("", [BATTERY]) for _ in range(5)])
    reply = loop.answer_plan("s1", PlanAnswer("ok"), model=after, servers=tools)
    assert reply.text.startswith("I stopped after 3 steps") and len(after.seen) == 2


# ---------- Retry once, then report clearly (D-58) ----------


class FlakyModel:
    """Raises its errors first, one per call, then answers."""

    name = "flaky"

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.calls = 0

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return Turn("It is at 80%.")


def ollama_500(words: str = "llama runner process has terminated") -> ModelError:
    return ModelError(f"Ollama answered with an error (500): {words}", passing=True)


@pytest.fixture
def quick_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loop, "RETRY_SECONDS", 0.01)


@pytest.mark.usefixtures("quick_retry")
def test_a_passing_problem_is_asked_once_more(tools: dict[str, Any], temporary_activity_log: Path) -> None:
    """RT-02"""
    model = FlakyModel(ollama_500())
    assert loop.ask("battery?", model=model, servers=tools).text == "It is at 80%." and model.calls == 2
    assert [line["event"] for line in log_lines(temporary_activity_log)].count("loop_retry") == 1


@pytest.mark.usefixtures("quick_retry")
def test_twice_is_enough(tools: dict[str, Any]) -> None:
    """RT-03"""
    model = FlakyModel(ollama_500(), ollama_500("again"), ollama_500("a third time"))
    with pytest.raises(BrainError, match=r"\(500\): again Kairo tried twice\."):
        loop.ask("battery?", model=model, servers=tools)
    assert model.calls == 2


def test_a_lasting_problem_is_told_at_once(tools: dict[str, Any]) -> None:
    """RT-04"""
    model = FlakyModel(ModelError("Ollama is not running, start it."))
    with pytest.raises(BrainError, match="Ollama is not running") as caught:
        loop.ask("battery?", model=model, servers=tools)
    assert model.calls == 1 and "tried twice" not in str(caught.value)


def test_the_kill_switch_works_during_the_retry_wait(tools: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """RT-05: a 5-second wait is cut short by a stop after 0.3 s."""
    monkeypatch.setattr(loop, "RETRY_SECONDS", 5)
    model = FlakyModel(ollama_500())
    threading.Timer(0.3, killswitch.stop, ["panel"]).start()
    started = time.monotonic()
    with pytest.raises(BrainError, match=STOPPED_ANSWER):
        loop.ask("battery?", model=model, servers=tools)
    assert model.calls == 1 and time.monotonic() - started < 3


def test_the_same_tool_call_failing_twice_ends_the_question(tools: dict[str, Any], ran: list[str]) -> None:
    """RT-06: the model tried once more, the same way; it is not asked a third time."""
    model = FakeModel(Turn("", [ToolCall("broken", {})]), Turn("", [ToolCall("broken", {})]), Turn("third try"))
    reply = loop.ask("check the disk", model=model, servers=tools)
    assert reply.text == "I stopped: broken failed twice. The disk is not ready."
    assert ran == ["broken", "broken"] and len(model.seen) == 2


def test_another_try_is_not_a_retry(tools: dict[str, Any], ran: list[str]) -> None:
    """RT-07: other arguments are a new try, not the same call again."""
    model = FakeModel(Turn("", [ToolCall("read_note", {"name": "a.txt"})]),
                      Turn("", [ToolCall("read_note", {"name": "b.txt"})]), Turn("Neither note exists."))
    assert loop.ask("read my note", model=model, servers=tools).text == "Neither note exists."
    assert ran == ["read_note a.txt", "read_note b.txt"]


# ---------- The nudge (D-60) ----------


def test_a_promise_is_nudged_once_and_the_task_goes_on(
        tools: dict[str, Any], ran: list[str], temporary_activity_log: Path) -> None:
    """NU-01: "Let me check..." with no tool does not end the question: Kairo's note goes back, the tool runs."""
    model = FakeModel(Turn("The folder is there. Let me check the battery."), Turn("", [BATTERY]),
                      Turn("Your battery is at 80%."))
    reply = loop.ask("battery?", model=model, servers=tools)
    assert reply.text == "Your battery is at 80%." and ran == ["battery"] and len(model.seen) == 3
    assert model.seen[1][-1] == {"role": "user", "content": loop.NUDGE}
    lines = log_lines(temporary_activity_log)
    assert [line["event"] for line in lines].count("loop_nudge") == 1
    assert "Let me check" not in temporary_activity_log.read_text(encoding="utf-8")  # never the words


def test_a_question_in_words_is_nudged_to_a_plan(tools: dict[str, Any], ran: list[str]) -> None:
    """NU-02: asking in words is turned into propose_plan, which pauses the question as usual."""
    model = FakeModel(Turn("I found 6 files. Would you like me to move them?"), Turn("", [PLAN]))
    reply = loop.ask("organize my folder", session_id="s1", model=model, servers=tools)
    assert reply.plan == ["Make folder A", "Make folder B"] and ran == []
    assert model.seen[1][-1]["content"] == loop.NUDGE


def test_only_one_nudge_per_question(tools: dict[str, Any]) -> None:
    """NU-03: a second unfinished turn ends the question; the model is never asked a third time."""
    model = FakeModel(Turn("Let me look."), Turn("Shall I look again?"), Turn("never asked"))
    assert loop.ask("look", model=model, servers=tools).text == "Let me look.\n\nShall I look again?"
    assert len(model.seen) == 2


def test_an_answer_to_the_nudge_keeps_what_was_said_before(tools: dict[str, Any]) -> None:
    """NU-07 (EV, 2026-12-26): the first text named the files; the reply to the nudge must not replace it."""
    model = FakeModel(Turn("Your DBMS notes are unit3.txt. I'll open it with open_file."),
                      Turn("Let me know which file you'd like to open."))
    assert loop.ask("where are my DBMS notes?", model=model, servers=tools).text == (
        "Your DBMS notes are unit3.txt. I'll open it with open_file.\n\nLet me know which file you'd like to open.")


@pytest.mark.parametrize(("before", "after", "answer"), [
    ("Found unit3.txt. Shall I open it?", "Found unit3.txt. Shall I open it?", "Found unit3.txt. Shall I open it?"),
    ("Shall I open it?", "Found unit3.txt.  Shall I open it?", "Found unit3.txt.  Shall I open it?"),
    ("Found unit3.txt. Let me open it.", "", "Found unit3.txt. Let me open it."),
    ("", "", "Kairo's model gave no answer. Please ask again."),
])
def test_joined_never_repeats_an_answer(before: str, after: str, answer: str) -> None:
    """NU-07: if one text already holds the other, only the longer one (spaces do not count)."""
    assert loop.joined(before, after) == answer


@pytest.mark.parametrize("words", [
    "Your battery is at 80%.",
    "Which folder do you mean?",
    "I moved them. I will not touch the others.",
    "Done. Let me know if you need anything else.",
    "Let me check: done. Your note says buy milk.",  # NU-05: only the last sentence counts
])
def test_a_real_answer_is_not_nudged(tools: dict[str, Any], words: str) -> None:
    """NU-04 and NU-05: one model call, and the words are the answer."""
    model = FakeModel(Turn(words))
    assert loop.ask("hi", model=model, servers=tools).text == words and len(model.seen) == 1


@pytest.mark.parametrize(("words", "nudged"), [
    ("Let me check if there is a file named todo.txt inside it.", True),
    ("I'll move them now.", True),
    ("Let me know if you'd like to explore its contents or need further assistance.", True),
    ("Would you like me to show you its contents?", True),
    ("I'm going to read it", True),
    ("", False),
    ("It says: buy milk.", False),
])
def test_unfinished_reads_the_last_sentence(words: str, nudged: bool) -> None:
    """NU-01 to NU-05: the words from EV-14 that ended tasks too early are caught; real answers are not."""
    assert loop.unfinished(words) is nudged


# ---------- The real system server ----------


def test_the_real_system_server_in_this_process() -> None:
    """LP-13: Kairo's real disk_space tool, through MCP, inside the loop."""
    model = FakeModel(Turn("", [ToolCall("disk_space", {})]), Turn("You have space."))
    loop.ask("free space?", model=model, servers={"kairo-system": system_server.mcp})
    assert "battery" in model.tools and "drives" in json.loads(model.seen[1][-1]["content"])


def test_the_real_system_server_as_its_own_program() -> None:
    """LP-14: the server started over stdio, exactly as `.\\kairo --own-loop` starts it."""
    model = FakeModel(Turn("", [ToolCall("cpu_memory_usage", {})]), Turn("It is fine."))
    spec = loop.server_specs("req-1", "sess-1")["kairo-system"]
    assert loop.ask("busy?", model=model, servers={"kairo-system": spec}).text == "It is fine."
    assert "cpu_percent" in json.loads(model.seen[1][-1]["content"])
