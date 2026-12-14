"""Unit tests for agent/planner.py: plan first, then act (Phase 2, step 7b, D-58).
Cases PL-09 and PL-14 in docs/TEST_CASES.md, and the gate's rule (PL-02 to PL-04, PL-10) without the loop.
Plain functions: no model, no MCP.
"""

import pytest

from agent import planner
from agent.planner import (
    MAX_PLAN_STEPS,
    MAX_STEP_CHARS,
    PlanAnswer,
    PlanError,
    PlanGate,
)

# ---------- Reading the model's plan (PL-09) ----------


def test_steps_are_cleaned_for_the_terminal() -> None:
    """PL-09: the terminal numbers the steps itself, so the model's own numbers and bullets go; empty lines go."""
    steps = planner.read_steps({"steps": ["1. Make folder A", "2)  Make   folder B", "- Tell the user", "  "]})
    assert steps == ["Make folder A", "Make folder B", "Tell the user"]


def test_a_plan_sent_as_one_text_is_split_into_lines() -> None:
    """PL-09: small models sometimes send the whole plan as one string."""
    assert planner.read_steps({"steps": "1. Make folder A\n2. Make folder B"}) == ["Make folder A", "Make folder B"]


def test_a_long_step_is_cut() -> None:
    """PL-09"""
    (step,) = planner.read_steps({"steps": ["x" * 500]})
    assert len(step) == MAX_STEP_CHARS and step.endswith("…")


@pytest.mark.parametrize(("arguments", "words"), [
    ({}, "needs steps: a list"),
    ({"steps": [1, 2]}, "needs steps: a list"),
    ({"steps": {"a": "b"}}, "needs steps: a list"),
    ({"_unreadable": "{oops"}, "needs steps: a list"),
    ({"steps": ["", "  "]}, "has no steps"),
    ({"steps": [f"step {number}" for number in range(MAX_PLAN_STEPS + 1)]}, f"at most {MAX_PLAN_STEPS} steps"),
])
def test_a_plan_the_terminal_cannot_show_is_a_clear_error_for_the_model(arguments: dict, words: str) -> None:
    """PL-09: the words start with "Error:", so the model knows to send a better plan."""
    with pytest.raises(PlanError, match=words) as caught:
        planner.read_steps(arguments)
    assert str(caught.value).startswith("Error: ")


# ---------- My answer (PL-14) ----------


@pytest.mark.parametrize("typed", ["ok", "OK.", "okay", "yes", "y", "Go ahead!", " sure "])
def test_ok_words(typed: str) -> None:
    assert planner.read_answer(typed) == PlanAnswer("ok")


@pytest.mark.parametrize("typed", ["no", "", "   ", "Cancel", "N", "don't"])
def test_no_words(typed: str) -> None:
    assert planner.read_answer(typed) == PlanAnswer("no")


def test_anything_else_is_a_change_in_my_own_words() -> None:
    """PL-14: "ok but skip B" is not an ok: the model must hear the "but"."""
    assert planner.read_answer("  skip the pictures ") == PlanAnswer("change", "skip the pictures")
    assert planner.read_answer("ok but skip B") == PlanAnswer("change", "ok but skip B")


def test_what_the_model_hears_after_my_answer() -> None:
    assert planner.result_for(PlanAnswer("ok")) == planner.SAID_OK
    assert '"skip B"' in planner.result_for(PlanAnswer("change", "skip B"))


# ---------- The gate (PL-02 to PL-04, PL-10) ----------


def test_read_always_runs() -> None:
    gate = PlanGate(waiting=True, changes=5)
    assert gate.allows("READ", changes_in_turn=3)


def test_one_change_runs_without_a_plan_and_a_second_does_not() -> None:
    gate = PlanGate()
    assert gate.allows("WRITE", changes_in_turn=1) and not gate.allows("WRITE", changes_in_turn=2)
    gate.changes = 1
    assert not gate.allows("DANGEROUS", changes_in_turn=1)
    assert gate.hold_reason() == planner.HOLD_FOR_PLAN


def test_a_tool_without_a_level_counts_as_a_change() -> None:
    assert planner.is_change("UNKNOWN") and planner.is_change("") and not planner.is_change("READ")


def test_after_my_ok_every_change_runs_and_while_a_plan_waits_none_does() -> None:
    assert PlanGate(approved=True, changes=7).allows("WRITE", changes_in_turn=4)
    waiting = PlanGate(approved=True, waiting=True)
    assert not waiting.allows("WRITE", changes_in_turn=1) and waiting.hold_reason() == planner.HOLD_WHILE_WAITING
