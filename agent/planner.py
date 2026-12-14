"""Plan first, then act: before a task that changes more than one thing, I see a numbered plan and say ok
(Phase 2, step 7b, D-58).

Layer 3 (agent core). A plain module that agent/loop.py uses. It is NOT an MCP tool and no server knows it.
- PLAN_TOOL: a tool only the loop offers (`propose_plan`). When the model calls it, nothing runs on a server:
  the loop pauses and the terminal shows me the steps.
- PlanGate: Kairo's code, not the model, decides when a plan is needed. Every tool's own level (READ, WRITE or
  DANGEROUS, set by its server) says whether it changes something. Without my ok on a plan, a question may make
  ONE change; a second one is held, and the model is told to plan first. Looking around (READ) never needs a plan.
- read_answer: what my typed words mean: ok, no, or a change in my own words.
My ok only says "yes, this is what I meant". It never approves a DANGEROUS action (that keeps its own card, D-25),
and every tool still checks its own rules when it runs. So the plan is the AI's words, and that is fine here.
Tests: PL-01 to PL-16 in TEST_CASES.md.
"""

import re
from dataclasses import dataclass
from typing import Any, Literal

PLAN_TOOL_NAME = "propose_plan"
MAX_PLAN_STEPS = 15   # a longer plan is too long to read: the model is asked to group similar steps
MAX_STEP_CHARS = 200  # one step is one short sentence; a longer one is cut
OK_WORDS = {"ok", "okay", "yes", "y", "go", "go ahead", "do it", "sure"}
NO_WORDS = {"", "no", "n", "cancel", "don't", "dont"}
NUMBERING = re.compile(r"^\s*(?:\d+\s*[.):-]|[-*•])\s*")  # "1. ", "2) ", "- ": the terminal numbers the steps itself

PLAN_TOOL: dict[str, Any] = {"type": "function", "function": {
    "name": PLAN_TOOL_NAME,
    "description": ("Show the user a numbered plan and wait for their ok. Call it BEFORE a task that changes more "
                    "than one thing (make, move, rename, delete, open, type...). Look first with the read-only tools "
                    "if you need to. Each step is one short sentence with the real names and paths."),
    "parameters": {"type": "object", "required": ["steps"], "properties": {"steps": {
        "type": "array", "items": {"type": "string"},
        "description": "The steps in order, like 'Make the folder C:\\Users\\me\\Desktop\\PDFs'."}}}}}

PLAN_RULE = ("- If a task changes more than one thing, first look with the read-only tools if needed, then call "
             "propose_plan with short steps and wait. Act only after the user says ok. One small change (like "
             "opening one app) needs no plan.")

HOLD_FOR_PLAN = ("Not done: this task changes more than one thing, so plan first. Call propose_plan with every step "
                 "(also the ones already done) and wait for the user's ok.")
HOLD_WHILE_WAITING = "Not done: wait for the user's ok on your plan first."
SAID_OK = "The user said ok. Do the plan now, step by step, then say in short what you did."


class PlanError(ValueError):
    """The model's plan cannot be shown. Written for the model, so it can send a better one."""


@dataclass(frozen=True)
class PlanAnswer:
    """What I said about a plan: "ok" (go ahead), "no" (stop there), or "change" with my own words."""

    decision: Literal["ok", "no", "change"]
    words: str = ""


@dataclass
class PlanGate:
    """The changes of one question. Without my ok on a plan, only one change may run."""

    approved: bool = False  # I said ok to the latest plan
    waiting: bool = False   # a plan waits for my answer: nothing changes meanwhile
    changes: int = 0        # changes that really ran in this question

    def allows(self, level: str, changes_in_turn: int) -> bool:
        """May a tool of this level run now? `changes_in_turn`: how many changes the model asked for at once."""
        if not is_change(level):
            return True
        if self.waiting:
            return False
        return self.approved or (self.changes == 0 and changes_in_turn == 1)

    def hold_reason(self) -> str:
        """What the model is told about a change that was held."""
        return HOLD_WHILE_WAITING if self.waiting else HOLD_FOR_PLAN


def is_change(level: str) -> bool:
    """Everything but READ changes something. A tool without a level counts as a change (the safe guess)."""
    return level != "READ"


def read_steps(arguments: dict[str, Any]) -> list[str]:
    """The steps of a propose_plan call, cleaned for the terminal. Raises PlanError (words for the model)."""
    steps = arguments.get("steps")
    if isinstance(steps, str):  # small models sometimes send the whole plan as one text
        steps = steps.splitlines()
    if not isinstance(steps, list) or not all(isinstance(step, str) for step in steps):
        raise PlanError("Error: propose_plan needs steps: a list of short sentences.")
    cleaned = [step for step in (_clean(step) for step in steps) if step]
    if not cleaned:
        raise PlanError("Error: your plan has no steps. Send the steps as a list of short sentences.")
    if len(cleaned) > MAX_PLAN_STEPS:
        raise PlanError(f"Error: a plan has at most {MAX_PLAN_STEPS} steps. Group similar steps, like "
                        "'Move the 9 pictures into Pictures'.")
    return cleaned


def read_answer(text: str) -> PlanAnswer:
    """What my typed answer means. Anything that is not clearly ok or no is a change, in my own words."""
    words = text.strip()
    simple = words.lower().rstrip(".!")
    if simple in OK_WORDS:
        return PlanAnswer("ok")
    if simple in NO_WORDS:
        return PlanAnswer("no")
    return PlanAnswer("change", words)


def result_for(answer: PlanAnswer) -> str:
    """What the model reads as propose_plan's result, once I have answered ok or asked for a change."""
    if answer.decision == "ok":
        return SAID_OK
    return (f'The user wants a different plan. Their words: "{answer.words}". Make a new plan with propose_plan, '
            "or answer if they asked a question.")


def _clean(step: str) -> str:
    """One step: no numbering of its own, no extra spaces, at most MAX_STEP_CHARS."""
    text = " ".join(NUMBERING.sub("", step).split())
    return text if len(text) <= MAX_STEP_CHARS else text[:MAX_STEP_CHARS - 1].rstrip() + "…"
