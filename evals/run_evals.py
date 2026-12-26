"""Kairo's small eval: the tasks in tasks.toml, each asked to a brain, checked automatically (step 7c, D-59).

Layer 4 (behaviour: evals). A plain script, not an MCP tool. Run from the kairo folder:
    uv run python -m evals.run_evals                       Kairo's own loop (start the Ollama app first)
    uv run python -m evals.run_evals --brain claude_code   Claude Code (uses my Pro plan)
    uv run python -m evals.run_evals --only battery,disk --runs 3
For each task in evals/tasks.toml:
1. Make its practice folder: sandbox/evals/<run>/<task>-<n>. New every time, and nothing is ever deleted.
2. Ask the brain the request in a fresh conversation, exactly like the terminal does: the real servers and rules.
   A task with `before` asks that first, in ANOTHER fresh conversation (D-62), so a task can test what Kairo
   remembers between chats. Only the main request is checked and measured.
   When the own loop pauses at a plan, the runner says "ok". That ok only means "this is what I meant" (D-58).
3. REFUSE every card the task made right away. A card is never approved, so it can never run, not even from the panel.
4. Check what happened (evals/checks.py) and measure it: seconds, model calls, tokens, the tools used.
Then a table: on screen, in evals/results/<run>-<brain>.md (no answers, no paths: fine to commit), and every detail
with the answers in a .jsonl next to it, which git ignores (answers may hold private things).
Kairo's real data folder is used on purpose: the kill switch lives there, so Ctrl+Alt+K, the panel's Stop or Ctrl+C
here end the eval at once, and no later task starts. Do not use Kairo while an eval runs: its tool lines would mix in.
Tests: EV-01 to EV-13 and FM-10 in TEST_CASES.md.
"""

import argparse
import io
import json
import re
import statistics
import sys
import time
import tomllib
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from agent import approvals, killswitch, loop
from agent import brain as claude_code
from agent.activity_log import log_file
from agent.approvals import ApprovalError, Ticket
from agent.brain import BrainError, Reply
from agent.planner import PlanAnswer
from config import OLLAMA_MODEL, SANDBOX
from evals.checks import CHECKS, Outcome, check

TASKS_FILE = Path(__file__).with_name("tasks.toml")
RESULTS_FOLDER = Path(__file__).with_name("results")
EVALS_FOLDER = SANDBOX / "evals"  # practice folders only; moves never need a card (D-64)
TASK_KEYS = {"id", "use_case", "source", "before", "request", "files", *CHECKS}
MAX_PLANS = 3   # a brain that plans again and again gets "no" after this many plans, and the task fails
MAX_RUNS = 5


class EvalError(ValueError):
    """A problem with the task file or the arguments. Written for me."""


@dataclass(frozen=True)
class Brain:
    """One way to answer: its name, how to ask it, and how to answer its plans (None: it never plans)."""

    name: str
    slug: str  # for the results' file name
    ask: Callable[[str, str | None], Reply]
    answer_plan: Callable[[str, PlanAnswer], Reply] | None = None


@dataclass
class Result:
    """One task, run once."""

    task: str
    run: int
    passed: bool
    problems: list[str]
    seconds: float
    steps: int | None   # model calls (the own loop logs them); None for Claude Code
    tokens: int | None
    tools: list[str]    # "tool" or "tool (status)", in order
    plans: int
    cards: list[str]
    answer: str = field(repr=False)  # only in the .jsonl, never in the table


def own_loop() -> Brain:
    return Brain(f"own loop ({OLLAMA_MODEL})", "own-loop", lambda question, session: loop.ask(question, session),
                 lambda session, answer: loop.answer_plan(session, answer))


def claude() -> Brain:
    return Brain("Claude Code", "claude-code", lambda question, session: claude_code.ask(question, session))


BRAINS: dict[str, Callable[[], Brain]] = {"own_loop": own_loop, "claude_code": claude}


# ---------- The tasks ----------


def load_tasks(path: Path = TASKS_FILE) -> list[dict[str, Any]]:
    """Read and check the task file. A mistake in it is an EvalError naming the task."""
    with path.open("rb") as file:
        tasks = tomllib.load(file).get("task")
    if not isinstance(tasks, list) or not tasks:
        raise EvalError(f"{path.name} has no [[task]] entries.")
    seen: set[str] = set()
    for task in tasks:
        _check_task(task, seen)
        seen.add(task["id"])
    return tasks


def select(tasks: list[dict[str, Any]], only: list[str]) -> list[dict[str, Any]]:
    """The tasks named in --only (all when empty), in the file's order."""
    unknown = sorted(set(only) - {task["id"] for task in tasks})
    if unknown:
        raise EvalError(f"No task is called {', '.join(unknown)}. The tasks: {', '.join(task['id'] for task in tasks)}.")
    return [task for task in tasks if not only or task["id"] in only]


def prepare(task: dict[str, Any], base: Path, run: int) -> Path | None:
    """The task's practice folder with its files. Always a new folder: an old one is never reused or emptied."""
    if "files" not in task:
        return None
    folder = base / f"{task['id']}-{run}"
    folder.mkdir(parents=True)  # FileExistsError if it is there: never mix with an earlier run
    for name, text in task["files"].items():
        (folder / name).write_text(text, encoding="utf-8")
    return folder


# ---------- Running ----------


def run_eval(tasks: list[dict[str, Any]], brain: Brain, base: Path, runs: int = 1,
             show: Callable[[str], None] = print) -> tuple[list[Result], bool]:
    """Every task, `runs` times. Returns the results and whether the kill switch ended the eval early."""
    started = datetime.now()
    results: list[Result] = []
    try:
        for run in range(1, runs + 1):
            for task in tasks:
                if killswitch.stopped_since(started):  # nothing from before a stop goes on (D-31)
                    return results, True
                show(f"[{len(results) + 1}/{len(tasks) * runs}] {task['id']} ...")
                results.append(run_task(task, brain, base, run))
                show(f"      {_line(results[-1])}")
    except KeyboardInterrupt:  # Ctrl+C is the kill switch here too, like in the terminal (D-31)
        killswitch.stop("terminal")
        return results, True
    return results, killswitch.stopped_since(started)


def run_task(task: dict[str, Any], brain: Brain, base: Path, run: int = 1) -> Result:
    """Ask, answer plans, refuse cards, check. A problem in Kairo fails this task only."""
    folder = prepare(task, base, run)
    problems: list[str] = []
    if "before" in task:  # a first question in its OWN conversation (D-62): only its effects carry over
        earlier = _ask(brain, task["before"].replace("{folder}", str(folder)), problems)
        _refuse([ticket for reply in earlier for ticket in reply.tickets])
        problems = [f"(before) {problem}" for problem in problems]
    question = task["request"].replace("{folder}", str(folder))
    log, offset = log_file(), _size(log_file())  # after `before`: the checks see the main question only
    clock = time.monotonic()
    replies = _ask(brain, question, problems)
    seconds = round(time.monotonic() - clock, 1)
    events = _new_lines(log, offset)
    made = [ticket for reply in replies for ticket in reply.tickets]
    _refuse(made)
    outcome = Outcome(replies[-1].text if replies else "", events, [ticket.action for ticket in made],
                      sum(1 for reply in replies if reply.plan), folder)
    if not problems:  # after a crash the checks would only repeat it
        problems = check(task, outcome, plans_possible=brain.answer_plan is not None)
    return _result(task, run, problems, seconds, outcome)


def _ask(brain: Brain, question: str, problems: list[str]) -> list[Reply]:
    """One question in a fresh conversation; a plan gets "ok" (at most MAX_PLANS times). Problems are added."""
    replies: list[Reply] = []
    try:
        replies.append(brain.ask(question, None))
        while replies[-1].plan and brain.answer_plan is not None:
            answer = PlanAnswer("ok") if sum(1 for reply in replies if reply.plan) <= MAX_PLANS else PlanAnswer("no")
            if answer.decision == "no":
                problems.append(f"still planning after {MAX_PLANS} plans")
            replies.append(brain.answer_plan(replies[-1].session_id, answer))
    except BrainError as error:
        problems.append(f"Kairo said: {error}")
    return replies


def _result(task: dict[str, Any], run: int, problems: list[str], seconds: float, outcome: Outcome) -> Result:
    steps = [event for event in outcome.events if event.get("event") == "loop_step"]
    tools = [event.get("tool", "?") if event.get("status") == "ok" else f"{event.get('tool', '?')} ({event.get('status')})"
             for event in outcome.events if event.get("event") == "tool"]
    return Result(task["id"], run, not problems, problems, seconds, len(steps) or None,
                  sum(int(event.get("tokens") or 0) for event in steps) or None, tools, outcome.plans,
                  outcome.cards, outcome.answer)


def _refuse(tickets: list[Ticket]) -> None:
    """Refuse the task's cards: an eval never approves anything. Refused, a card can never be approved later.
    The runner refuses as "terminal": it is a terminal program, started by me."""
    for ticket in tickets:
        try:
            approvals.deny(ticket.id, by="terminal")
        except ApprovalError:  # already gone: expired, or cancelled by the kill switch
            pass


def _size(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0


def _new_lines(path: Path, offset: int) -> list[dict[str, Any]]:
    """The activity log lines written after `offset` (bytes). A broken line is skipped."""
    if not path.exists():
        return []
    with path.open("rb") as file:
        file.seek(offset)
        text = file.read().decode("utf-8", errors="replace")
    lines = []
    for line in text.splitlines():
        try:
            lines.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return lines


# ---------- Results ----------


def summary(results: list[Result], brain: Brain, stamp: str, stopped: bool = False) -> str:
    """The results as a Markdown table: numbers and what went wrong, never an answer, the home folder as ~."""
    passed = sum(result.passed for result in results)
    rate = f"{passed / len(results):.0%}" if results else "-"
    medians = (f"{_median([r.seconds for r in results])} s, {_median([r.steps for r in results])} model calls, "
               f"{_median([r.tokens for r in results])} tokens")
    lines = [f"# Eval {stamp}: {brain.name}", "", f"Passed {passed} of {len(results)} ({rate}). Median per task: {medians}."]
    if stopped:
        lines.append("Stopped early by the kill switch: the tasks after the stop did not run.")
    lines += ["", "| Task | Run | Passed | Seconds | Model calls | Tokens | Plans | Cards | Tools | What went wrong |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for result in results:
        cells = [result.task, str(result.run), "✓" if result.passed else "✗", f"{result.seconds:g}",
                 _number(result.steps), _number(result.tokens), str(result.plans), ", ".join(result.cards),
                 ", ".join(result.tools), "; ".join(result.problems)]
        lines.append("| " + " | ".join(_cell(cell) for cell in cells) + " |")
    return "\n".join(lines) + "\n"


def write_results(results: list[Result], brain: Brain, stamp: str, stopped: bool = False,
                  folder: Path = RESULTS_FOLDER) -> tuple[Path, Path]:
    """The table (.md) and every detail with the answers (.jsonl, ignored by git)."""
    folder.mkdir(parents=True, exist_ok=True)
    table, details = folder / f"{stamp}-{brain.slug}.md", folder / f"{stamp}-{brain.slug}.jsonl"
    table.write_text(summary(results, brain, stamp, stopped), encoding="utf-8")
    details.write_text("".join(json.dumps(asdict(result), ensure_ascii=False) + "\n" for result in results),
                       encoding="utf-8")
    return table, details


def _line(result: Result) -> str:
    """One task on screen while the eval runs."""
    mark = "passed" if result.passed else "FAILED: " + "; ".join(result.problems)
    return f"{mark}  ({result.seconds:g} s, {_number(result.steps)} model calls, {_number(result.tokens)} tokens)"


def _median(values: list[Any]) -> str:
    known = [value for value in values if value is not None]
    return _number(statistics.median(known)) if known else "-"


def _number(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:,.0f}" if value >= 100 or float(value).is_integer() else f"{value:.1f}"


def _cell(text: str) -> str:
    """A table cell: no "|" that would break the table, and my home folder as ~."""
    return text.replace(str(Path.home()), "~").replace("|", "/").replace("\n", " ")


# ---------- Starting it ----------


def main(arguments: list[str] | None = None) -> int:
    """Read the arguments, run the eval, show and save the table."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")  # like the terminal: "✓" must never crash an old console
    parser = argparse.ArgumentParser(prog="python -m evals.run_evals", description="Run Kairo's eval tasks.")
    parser.add_argument("--brain", choices=sorted(BRAINS), default="own_loop")
    parser.add_argument("--only", default="", help="task ids, comma separated (default: all)")
    parser.add_argument("--runs", type=int, default=1, help=f"how many times each task runs (1-{MAX_RUNS})")
    options = parser.parse_args(sys.argv[1:] if arguments is None else arguments)
    try:
        if not 1 <= options.runs <= MAX_RUNS:
            raise EvalError(f"--runs must be from 1 to {MAX_RUNS}.")
        tasks = select(load_tasks(), [name.strip() for name in options.only.split(",") if name.strip()])
    except EvalError as error:
        print(f"Eval: {error}")
        return 2
    if killswitch.is_stopped():
        print(f"Eval: {killswitch.message()}")
        return 1
    brain, stamp = BRAINS[options.brain](), datetime.now().strftime("%Y-%m-%d_%H%M%S")
    base = EVALS_FOLDER / stamp
    print(f"Eval {stamp}: {len(tasks)} tasks x {options.runs} with {brain.name}. Practice folders: {base}")
    if any(task["id"] == "vscode_music" for task in tasks):
        print("  The U9 task really opens VS Code and plays music.")
    print("  Stop at any time: Ctrl+C here, Ctrl+Alt+K, or the panel's Stop. Please don't use Kairo meanwhile.\n")
    results, stopped = run_eval(tasks, brain, base, options.runs)
    table, details = write_results(results, brain, stamp, stopped)
    print("\n" + summary(results, brain, stamp, stopped))
    print(f"Saved: {table}\n       {details} (with the answers; git ignores it)")
    return 0


def _check_task(task: Any, seen: set[str]) -> None:
    """One task of the file: an id, a request, only known keys, files exactly when {folder} is used."""
    if not isinstance(task, dict) or not isinstance(task.get("id"), str) or not task["id"]:
        raise EvalError(f"A task has no id: {task!r:.100}")
    name = task["id"]
    if name in seen:
        raise EvalError(f"Two tasks are called {name}.")
    if not isinstance(task.get("request"), str) or not task["request"].strip():
        raise EvalError(f"Task {name} has no request.")
    unknown = sorted(set(task) - TASK_KEYS)
    if unknown:
        raise EvalError(f"Task {name} has unknown keys: {', '.join(unknown)}.")
    files = task.get("files")
    if files is not None and (not isinstance(files, dict) or not all(isinstance(v, str) for v in files.values())):
        raise EvalError(f"Task {name}: files must be a table of file name = text.")
    before = task.get("before")
    if before is not None and (not isinstance(before, str) or not before.strip()):
        raise EvalError(f"Task {name}: before must be a question (text).")
    if ("{folder}" in task["request"] + (before or "")) != (files is not None):
        raise EvalError(f"Task {name}: use {{folder}} in the request (or before) exactly when the task has files.")
    if "answer" in task:
        try:
            re.compile(task["answer"])
        except re.error as error:
            raise EvalError(f"Task {name}: the answer pattern is not valid ({error}).") from error


if __name__ == "__main__":
    sys.exit(main())
