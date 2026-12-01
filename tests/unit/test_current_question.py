"""Unit tests for agent/current_question.py and the servers' question reader (D-43, stage 3).

Cases WB-03 and WB-04 in docs/TEST_CASES.md. In a call, one set of tool servers answers every
question, so they read each question's id from the call's board instead of their command line.
"""

import json
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from agent import current_question
from agent.current_question import NoQuestion
from servers.tool_runner import question_reader

CALL = "0123456789abcdef"


def test_the_board_holds_the_question_being_answered() -> None:
    """WB-03: brain.py posts each question's id; the newest one is the current one."""
    current_question.post(CALL, "question-1")
    assert current_question.current(CALL) == "question-1"
    current_question.post(CALL, "question-2")
    assert current_question.current(CALL) == "question-2"
    current_question.clear(CALL)
    with pytest.raises(NoQuestion, match="did nothing"):
        current_question.current(CALL)
    current_question.clear(CALL)  # clearing twice is fine (the call already ended)


def test_an_empty_board_is_no_question() -> None:
    """WB-04: never an empty id: a ticket with it would belong to no question."""
    board = current_question.board_file(CALL)
    board.parent.mkdir(parents=True, exist_ok=True)
    board.write_text("  \n", encoding="utf-8")
    with pytest.raises(NoQuestion):
        current_question.current(CALL)


@pytest.mark.parametrize("call", ["..\\..\\x", "../x", "0123456789ABCDEF", "0123456789abcde", "",
                                  "0123456789abcdef0", "0123456789abcdeg", "0123456789abcde\n"])
def test_only_call_ids_kairo_makes_are_used(call: str, temporary_data_dir: Path) -> None:
    """WB-04: a call id is 16 small hex characters, so it can never point at another file."""
    for use in (lambda: current_question.post(call, "q1"), lambda: current_question.current(call),
                lambda: current_question.clear(call)):
        with pytest.raises(NoQuestion, match="not a call id"):
            use()
    assert not (temporary_data_dir / "calls").exists()


def test_servers_read_their_question_from_the_command_line_or_the_board() -> None:
    """WB-03: one question per server ("--request"), or every question of a call ("--call")."""
    assert question_reader("kairo-files", ["files_server.py"])() == ""  # started by hand
    assert question_reader("kairo-files", ["files_server.py", "--request", "q7"])() == "q7"
    read = question_reader("kairo-files", ["files_server.py", "--call", CALL, "--session", "chat-A"])
    current_question.post(CALL, "question-1")
    assert read() == "question-1"
    current_question.post(CALL, "question-2")
    assert read() == "question-2"  # the same server, the next question


def test_a_missing_board_refuses_and_is_logged(temporary_activity_log: Path) -> None:
    """WB-04: fail closed, with a clear reason, and still one line in the activity log."""
    read = question_reader("kairo-files", ["files_server.py", "--call", CALL])
    with pytest.raises(ToolError, match="did nothing"):
        read()
    line = json.loads(temporary_activity_log.read_text(encoding="utf-8").splitlines()[-1])
    assert (line["event"], line["server"], line["status"]) == ("tool", "kairo-files", "error")
