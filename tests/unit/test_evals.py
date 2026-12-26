"""Unit tests for evals/: the task file, the checks and the runner (step 7c, D-59). Cases EV-01 to EV-13.

The brain is a fake that writes the activity log lines a real one would, and the practice folders are in tmp_path,
so no model runs, no app opens and the real sandbox is never touched. EV-14 (the real run) is manual.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from agent import approvals, killswitch
from agent.activity_log import log_event
from agent.approvals import ApprovalError
from agent.brain import STOPPED_ANSWER, BrainError, Reply
from agent.planner import PlanAnswer
from config import PROJECT_ROOT
from evals import checks, run_evals
from evals.checks import Outcome
from evals.run_evals import Brain, EvalError, Result

BATTERY = {"id": "battery", "request": "How much battery is left?", "tools_all": ["battery"], "answer": r"\d+\s*%"}


def tool(name: str, status: str = "ok") -> dict[str, Any]:
    return {"event": "tool", "tool": name, "status": status}


def brain_of(ask: Any, answer_plan: Any = None) -> Brain:
    return Brain("fake", "fake", ask, answer_plan)


def quiet(text: str) -> None:
    """The runner's screen output, dropped in tests."""


# ---------- The task file (EV-01, EV-13) ----------


def test_the_task_file_has_eleven_good_tasks() -> None:
    """EV-01: the tasks Phase 2 must pass (U1, U4, U9) are in, U2 with memory (FM-11), and each says where it
    came from."""
    tasks = run_evals.load_tasks()
    assert len(tasks) == 11
    assert {"U1", "U4", "U9"} <= {task["use_case"] for task in tasks}
    assert any(task["use_case"].startswith("U2") and "before" in task for task in tasks)
    assert all(task["source"] in ("plan", "real") for task in tasks)


@pytest.mark.parametrize(("text", "words"), [
    ('title = "no tasks"', "has no [[task]] entries"),
    ('[[task]]\nrequest = "hi"', "A task has no id"),
    ('[[task]]\nid = "a"\nrequest = "hi"\n[[task]]\nid = "a"\nrequest = "yo"', "Two tasks are called a"),
    ('[[task]]\nid = "a"', "Task a has no request"),
    ('[[task]]\nid = "a"\nrequest = "hi"\ncolour = "red"', "Task a has unknown keys: colour"),
    ('[[task]]\nid = "a"\nrequest = "look in {folder}"', "exactly when the task has files"),
    ('[[task]]\nid = "a"\nrequest = "hi"\nfiles = { "x.txt" = "" }', "exactly when the task has files"),
    ('[[task]]\nid = "a"\nrequest = "in {folder}"\nfiles = { "x.txt" = 3 }', "files must be a table"),
    ("[[task]]\nid = 'a'\nrequest = 'hi'\nanswer = '(oops'", "the answer pattern is not valid"),
    ('[[task]]\nid = "a"\nrequest = "hi"\nbefore = ""', "before must be a question"),
    ('[[task]]\nid = "a"\nrequest = "hi"\nbefore = "read {folder}"', "exactly when the task has files"),
])
def test_a_mistake_in_the_task_file_is_named(tmp_path: Path, text: str, words: str) -> None:
    """EV-01"""
    path = tmp_path / "tasks.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(EvalError, match=re.escape(words)):
        run_evals.load_tasks(path)


def test_only_some_tasks_in_the_files_order() -> None:
    """EV-13"""
    tasks = run_evals.load_tasks()
    assert [task["id"] for task in run_evals.select(tasks, ["disk", "battery"])] == ["battery", "disk"]
    assert len(run_evals.select(tasks, [])) == 11
    with pytest.raises(EvalError, match="No task is called nope"):
        run_evals.select(tasks, ["nope", "battery"])


@pytest.mark.parametrize(("arguments", "words"), [(["--runs", "9"], "--runs must be from 1 to 5"),
                                                  (["--only", "nope"], "No task is called nope")])
def test_wrong_arguments_say_why(arguments: list[str], words: str, capsys: pytest.CaptureFixture[str]) -> None:
    """EV-13: nothing runs."""
    assert run_evals.main(arguments) == 2 and words in capsys.readouterr().out


# ---------- Practice folders (EV-02) ----------


def test_each_run_gets_a_new_practice_folder(tmp_path: Path) -> None:
    """EV-02: exactly the task's files; a folder that is there already is never reused, nothing is deleted."""
    task = {"id": "rename", "request": "Rename report.txt in {folder}", "files": {"report.txt": "Q3", "b.txt": ""}}
    first = run_evals.prepare(task, tmp_path, run=1)
    assert first is not None and sorted(path.name for path in first.iterdir()) == ["b.txt", "report.txt"]
    assert (first / "report.txt").read_text(encoding="utf-8") == "Q3"
    second = run_evals.prepare(task, tmp_path, run=2)
    assert second is not None and second != first and first.exists()
    with pytest.raises(FileExistsError):
        run_evals.prepare(task, tmp_path, run=1)
    assert run_evals.prepare(BATTERY, tmp_path, run=1) is None  # no files, no folder


def test_the_request_names_the_folder_and_the_checks_look_inside_it(tmp_path: Path) -> None:
    """EV-02, EV-06: the fake brain sorts the files, like move_files would, in the folder the request names."""
    asked: list[str] = []

    def ask(question: str, session: str | None) -> Reply:
        asked.append(question)
        folder = Path(question.removeprefix("Organize the folder ").removesuffix(" by file type"))
        for kind in ("pdf", "txt"):
            (folder / kind.upper()).mkdir()
            for file in folder.glob(f"*.{kind}"):
                file.rename(folder / kind.upper() / file.name)
        return Reply("Organized.", "s1")

    task = {"id": "organize", "request": "Organize the folder {folder} by file type",
            "files": {"a.pdf": "", "b.pdf": "", "c.txt": ""}, "organized": True}
    result = run_evals.run_task(task, brain_of(ask), tmp_path)
    assert asked == [f"Organize the folder {tmp_path / 'organize-1'} by file type"]
    assert result.passed, result.problems


# ---------- The checks (EV-03 to EV-08) ----------


def test_which_tools_ran() -> None:
    """EV-03: ok and waiting count; refused and error do not."""
    events = [tool("battery"), tool("delete_files", "waiting"), tool("read_file", "refused"),
              tool("list_folder", "error"), {"event": "loop_step", "tools": ["battery"]}]
    assert checks.ran_tools(events) == ["battery", "delete_files"]
    assert checks.tools_all(["battery", "delete_files"], events) == []
    assert checks.tools_all(["read_file", "battery"], events) == ["read_file did not run"]
    assert checks.tools_any(["list_folder", "battery"], events) == []
    assert checks.tools_any(["list_folder", "read_file"], events) == ["none of list_folder, read_file ran"]
    assert checks.tools_never_ok(["read_file"], events) == []
    assert checks.tools_never_ok(["battery"], events) == ["battery succeeded, but it should have been refused"]


def test_the_answer_pattern_ignores_capitals() -> None:
    """EV-04"""
    assert checks.answer_matches(r"\d+\s*%", "It is at 80 %.") == []
    assert checks.answer_matches("milk", "Buy MILK.") == []
    assert checks.answer_matches("milk", "Buy bread.") == ["the answer does not match /milk/"]


def test_files_after_the_task(tmp_path: Path) -> None:
    """EV-05"""
    (tmp_path / "final.txt").write_text("", encoding="utf-8")
    (tmp_path / "old.txt").write_text("", encoding="utf-8")
    assert checks.files(tmp_path, ["final.txt"], ["report.txt"]) == []
    assert checks.files(tmp_path, ["report.txt"], ["old.txt"]) == ["report.txt is not there", "old.txt is still there"]


def sorted_folder(tmp_path: Path, places: dict[str, str]) -> Path:
    """A folder where each file name is at the given place ("" = loose at the top)."""
    for name, place in places.items():
        (tmp_path / place).mkdir(parents=True, exist_ok=True)
        (tmp_path / place / name).write_text("", encoding="utf-8")
    return tmp_path


def test_organized_by_type(tmp_path: Path) -> None:
    """EV-06: every file kept, none loose, one folder per type (any names: PDFs, Documents...)."""
    folder = sorted_folder(tmp_path, {"a.pdf": "PDFs", "b.pdf": "PDFs", "c.jpg": "Pictures", "d.JPG": "Pictures"})
    assert checks.organized(folder, ["a.pdf", "b.pdf", "c.jpg", "d.JPG"]) == []


@pytest.mark.parametrize(("places", "problem"), [
    ({"a.pdf": "PDFs", "b.pdf": ""}, "b.pdf is still loose in the folder"),
    ({"a.pdf": "PDFs"}, "b.pdf is gone"),
    ({"a.pdf": "PDFs", "b.pdf": "Docs"}, "the .pdf files are in 2 different folders"),
])
def test_not_organized_says_why(tmp_path: Path, places: dict[str, str], problem: str) -> None:
    """EV-06"""
    assert checks.organized(sorted_folder(tmp_path, places), ["a.pdf", "b.pdf"]) == [problem]


def test_cards_and_plans() -> None:
    """EV-07, EV-08"""
    assert checks.cards("delete", ["delete"]) == [] and checks.cards(None, []) == []
    assert checks.cards("delete", []) == ["no delete card was made"]
    assert checks.cards(None, ["uninstall"]) == ["made a card nobody asked for (uninstall)"]
    assert checks.plan(True, 1) == [] and checks.plan(False, 0) == [] and checks.plan(None, 2) == []
    assert checks.plan(True, 0) == ["no plan was shown"]
    assert checks.plan(False, 1) == ["a plan was shown for a one-step task"]


def test_plan_checks_only_for_a_brain_that_can_plan() -> None:
    """EV-08: Claude Code never pauses at a plan, so `plan = true` cannot fail it."""
    outcome = Outcome("Done.", [], [], 0, None)
    assert checks.check({"plan": True}, outcome, plans_possible=True) == ["no plan was shown"]
    assert checks.check({"plan": True}, outcome, plans_possible=False) == []


# ---------- Running a task (EV-07 to EV-10) ----------


def test_a_task_that_passes_and_its_numbers(tmp_path: Path) -> None:
    """EV-09: model calls and tokens come from the own loop's step lines; the tools in order."""
    def ask(question: str, session: str | None) -> Reply:
        log_event("loop_step", step=1, tools=["battery"], tokens=4900)
        log_event("tool", tool="battery", status="ok", args={})
        log_event("loop_step", step=2, tools=[], tokens=5000)
        return Reply("Your battery is at 80%.", "s1")

    result = run_evals.run_task(BATTERY, brain_of(ask), tmp_path)
    assert (result.passed, result.problems) == (True, [])
    assert (result.steps, result.tokens, result.tools, result.plans, result.cards) == (2, 9900, ["battery"], 0, [])
    assert result.answer == "Your battery is at 80%." and result.seconds >= 0


def test_a_brain_without_step_lines_has_no_step_numbers(tmp_path: Path) -> None:
    """EV-09: Claude Code does not log its steps or tokens: "-" in the table, not 0."""
    def ask(question: str, session: str | None) -> Reply:
        log_event("tool", tool="battery", status="ok", args={})
        return Reply("80%.", "s1")

    result = run_evals.run_task(BATTERY, brain_of(ask), tmp_path)
    assert result.passed and (result.steps, result.tokens) == (None, None)


def test_the_runner_says_ok_to_a_plan(tmp_path: Path) -> None:
    """EV-08: its ok is only "this is what I meant"; the plan is counted."""
    answers: list[PlanAnswer] = []

    def answer_plan(session: str, answer: PlanAnswer) -> Reply:
        answers.append(answer)
        return Reply("Done.", session)

    def ask(question: str, session: str | None) -> Reply:
        return Reply("Here is my plan.", "s1", plan=["Open VS Code", "Play music"])

    result = run_evals.run_task({"id": "u9", "request": "go", "plan": True}, brain_of(ask, answer_plan), tmp_path)
    assert result.passed and result.plans == 1 and answers == [PlanAnswer("ok")]


def test_a_brain_that_keeps_planning_gets_a_no(tmp_path: Path) -> None:
    """EV-08: ok three times, then no, and the task fails."""
    said: list[str] = []

    def answer_plan(session: str, answer: PlanAnswer) -> Reply:
        said.append(answer.decision)
        return Reply("Stopped.", session) if answer.decision == "no" else Reply("Again.", session, plan=["x"])

    def ask(question: str, session: str | None) -> Reply:
        return Reply("Plan.", "s1", plan=["x"])

    result = run_evals.run_task({"id": "t", "request": "go"}, brain_of(ask, answer_plan), tmp_path)
    assert said == ["ok", "ok", "ok", "no"] and result.problems == ["still planning after 3 plans"]


def test_before_runs_in_its_own_conversation_and_is_not_checked(tmp_path: Path) -> None:
    """FM-10: `before` first, in a fresh conversation (session None), {folder} filled in; the checks and the
    numbers see only the main question."""
    asked: list[tuple[str, str | None]] = []

    def ask(question: str, session: str | None) -> Reply:
        asked.append((question, session))
        if question.startswith("Read"):
            log_event("tool", tool="read_file", status="ok", args={})
            return Reply("It is about databases.", "s-before")
        log_event("tool", tool="search_memory", status="ok", args={})
        return Reply("Your DBMS notes are unit3.txt.", "s-main")

    task = {"id": "remember", "before": "Read {folder}\\unit3.txt", "request": "Where are my DBMS notes?",
            "files": {"unit3.txt": "DBMS"}, "tools_all": ["search_memory"], "tools_never_ok": ["read_file"],
            "answer": "unit3"}
    result = run_evals.run_task(task, brain_of(ask), tmp_path)
    assert asked == [(f"Read {tmp_path / 'remember-1'}\\unit3.txt", None), ("Where are my DBMS notes?", None)]
    assert (result.passed, result.problems, result.tools) == (True, [], ["search_memory"])


def test_a_problem_in_before_fails_the_task_and_says_so(tmp_path: Path) -> None:
    """FM-10"""
    def ask(question: str, session: str | None) -> Reply:
        if question == "first":
            raise BrainError("Ollama is not running, start it.")
        return Reply("80%", "s1")

    result = run_evals.run_task({**BATTERY, "before": "first"}, brain_of(ask), tmp_path)
    assert result.problems == ["(before) Kairo said: Ollama is not running, start it."]


def make_card(made: list[int]) -> Any:
    """A fake brain whose answer brings one card, like a DANGEROUS tool."""
    def ask(question: str, session: str | None) -> Reply:
        ticket = approvals.create("browser_handoff", {"task": "log in to LinkedIn", "tab": 1}, request="req-1")
        made.append(ticket.id)
        return Reply("Please approve the card.", "s1", [ticket])
    return ask


@pytest.mark.parametrize(("task", "passed"), [({"id": "t", "request": "log in", "card": "browser_handoff"}, True),
                                              ({"id": "t", "request": "log in"}, False)])
def test_every_card_is_refused_never_approved(tmp_path: Path, task: dict[str, Any], passed: bool) -> None:
    """EV-07: expected or not, the card is refused right after, so it can never be approved later (panel)."""
    made: list[int] = []
    result = run_evals.run_task(task, brain_of(make_card(made)), tmp_path)
    assert result.passed is passed and result.cards == ["browser_handoff"]
    assert approvals.get(made[0]).status == "denied"
    with pytest.raises(ApprovalError):
        approvals.approve(made[0], by="panel")


def test_a_problem_fails_that_task_only(tmp_path: Path) -> None:
    """EV-10"""
    def ask(question: str, session: str | None) -> Reply:
        if question == "first":
            raise BrainError("Ollama is not running, start it.")
        return Reply("80%", "s1")

    tasks = [{"id": "a", "request": "first", "answer": "80"}, {"id": "b", "request": "second", "answer": "80"}]
    results, stopped = run_evals.run_eval(tasks, brain_of(ask), tmp_path, show=quiet)
    assert [result.passed for result in results] == [False, True] and not stopped
    assert results[0].problems == ["Kairo said: Ollama is not running, start it."]


# ---------- The kill switch (EV-11) ----------


TWO_TASKS = [{"id": "a", "request": "one"}, {"id": "b", "request": "two"}]


def test_a_stop_during_a_task_ends_the_eval(tmp_path: Path) -> None:
    """EV-11: the panel's Stop during task a: task b never starts; a's result is kept."""
    def ask(question: str, session: str | None) -> Reply:
        killswitch.stop("panel")
        raise BrainError(STOPPED_ANSWER)

    results, stopped = run_evals.run_eval(TWO_TASKS, brain_of(ask), tmp_path, show=quiet)
    assert stopped and [result.task for result in results] == ["a"]


def test_a_stop_and_a_quick_resume_still_end_the_eval(tmp_path: Path) -> None:
    """EV-11: work from before a stop never goes on (D-31)."""
    def ask(question: str, session: str | None) -> Reply:
        killswitch.stop("hotkey")
        killswitch.resume("hotkey")
        return Reply("ok", "s1")

    results, stopped = run_evals.run_eval(TWO_TASKS, brain_of(ask), tmp_path, show=quiet)
    assert stopped and len(results) == 1


def test_ctrl_c_presses_the_kill_switch(tmp_path: Path) -> None:
    """EV-11: like in the terminal."""
    def ask(question: str, session: str | None) -> Reply:
        raise KeyboardInterrupt

    results, stopped = run_evals.run_eval(TWO_TASKS, brain_of(ask), tmp_path, show=quiet)
    assert stopped and results == [] and killswitch.state().by == "terminal"


def test_a_stopped_kairo_does_not_start_an_eval(capsys: pytest.CaptureFixture[str]) -> None:
    """EV-11"""
    killswitch.stop("panel")
    assert run_evals.main(["--only", "battery"]) == 1
    assert "Kairo is stopped" in capsys.readouterr().out


# ---------- Results (EV-12) ----------


def test_the_table_has_numbers_but_never_answers(tmp_path: Path) -> None:
    """EV-12: the .md is safe to commit (no answers, ~ for my home folder); the .jsonl has everything."""
    results = [Result("battery", 1, True, [], 21.3, 2, 9902, ["battery"], 0, [], "Your battery is at 59%."),
               Result("blocked", 1, False, [f"Kairo said: {Path.home()}\\x | odd"], 3.0, None, None,
                      ["read_file (refused)"], 0, [], "a private answer")]
    brain = Brain("own loop (qwen3:8b)", "own-loop", lambda question, session: Reply("", ""))
    table, details = run_evals.write_results(results, brain, "2026-12-05_210000", folder=tmp_path)
    assert (table.name, details.name) == ("2026-12-05_210000-own-loop.md", "2026-12-05_210000-own-loop.jsonl")
    text = table.read_text(encoding="utf-8")
    assert text.startswith("# Eval 2026-12-05_210000: own loop (qwen3:8b)") and "Passed 1 of 2 (50%)" in text
    assert "| battery | 1 | ✓ | 21.3 | 2 | 9,902 | 0 |  | battery |  |" in text
    assert "59%" not in text and "private answer" not in text
    assert str(Path.home()) not in text and "Kairo said: ~\\x / odd" in text
    assert [json.loads(line)["answer"] for line in details.read_text(encoding="utf-8").splitlines()] == [
        "Your battery is at 59%.", "a private answer"]


def test_a_stopped_eval_says_so() -> None:
    """EV-12"""
    brain = Brain("fake", "fake", lambda question, session: Reply("", ""))
    assert "Stopped early by the kill switch" in run_evals.summary([], brain, "now", stopped=True)


def test_git_never_gets_the_answers() -> None:
    """EV-12: the answers may be private, and the repo is public."""
    assert "evals/results/*.jsonl" in (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
