"""A pretend Claude Code for the warm-brain tests (WB-01 to WB-09): no AI, no network.

It speaks the same JSON lines as `claude -p --input-format stream-json --output-format stream-json`
and keeps conversations like the real one: resuming one it never saved fails with "No conversation
found", and starting one it already has fails with "already in use" (both seen on 2026-11-30).
Started as: python fake_claude_code.py <session> <resume: True/False> <call>
What it does depends on the question:
  "who"     answers "pid <its process id> question <the id on the call's board>"
  "echo"    answers with the whole message it got (to see Kairo's approval notes)
  "battery" writes "Let me check your battery.", uses a tool (0.5 s), then answers "It is full."
  "stream"  like the real one with --include-partial-messages (D-69): "On it." in pieces, a tool, then a
            three-sentence answer in pieces, waiting 0.6 s before the last sentence (and one sub-agent event)
  "hand"    makes a "your turn in Chrome" ticket for the board's question, like browser_hand_over
  "hang"    starts a child process (like an MCP server) and never answers
  "slow"    answers "done" after 1.5 s
  "crash"   prints "boom" on stderr and ends
  "limit"   answers with an error result, "usage limit reached"
Its folder (KAIRO_DATA_DIR, from the test) gets launches.txt, saved.txt and children.txt.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import approvals, current_question

FOLDER = Path(os.environ["KAIRO_DATA_DIR"])


def say(event: dict) -> None:
    print(json.dumps(event), flush=True)


def result(session: str, text: str, error: bool = False, errors: list[str] | None = None) -> None:
    say({"type": "result", "subtype": "error_during_execution" if error else "success", "is_error": error,
         "result": text, "errors": errors or [], "session_id": session})


def piece(event: dict, parent: str | None = None) -> None:
    """One partial-message event, as Claude Code wraps it."""
    say({"type": "stream_event", "event": event, "parent_tool_use_id": parent})


def streamed_text(index: int, pieces: list[str], pause_before_last: float = 0.0) -> None:
    """A text block written in pieces, then the whole block as an "assistant" event (as seen on 2026-12-27)."""
    piece({"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}})
    for number, words in enumerate(pieces):
        if number == len(pieces) - 1:
            time.sleep(pause_before_last)
        piece({"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": words}})
    say({"type": "assistant", "message": {"content": [{"type": "text", "text": "".join(pieces)}]}})
    piece({"type": "content_block_stop", "index": index})


def stream_answer(session: str) -> None:
    piece({"type": "message_start", "message": {}})
    streamed_text(0, ["On ", "it."])
    piece({"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "name": "battery"}})
    say({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__kairo-system__battery"}]}})
    piece({"type": "content_block_stop", "index": 1})
    piece({"type": "message_delta", "delta": {"stop_reason": "tool_use"}})
    piece({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "A sub-agent. "}},
          parent="toolu_1")
    time.sleep(0.2)
    piece({"type": "message_start", "message": {}})
    streamed_text(0, ["Your battery ", "is full. It is ", "charging. ", "Unplug it soon."], pause_before_last=0.6)
    piece({"type": "message_delta", "delta": {"stop_reason": "end_turn"}})
    result(session, "Your battery is full. It is charging. Unplug it soon.")


def saved() -> set[str]:
    file = FOLDER / "saved.txt"
    return set(file.read_text().split()) if file.exists() else set()


def answer(question: str, session: str, call: str) -> None:
    say({"type": "system", "subtype": "init", "session_id": session})
    if "echo" in question:
        result(session, question)
    elif "who" in question:
        result(session, f"pid {os.getpid()} question {current_question.current(call)}")
    elif "stream" in question:
        stream_answer(session)
    elif "battery" in question:
        say({"type": "assistant", "message": {"content": [{"type": "text", "text": "Let me check your battery."}]}})
        say({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__kairo-system__battery"}]}})
        time.sleep(0.5)
        say({"type": "assistant", "message": {"content": [{"type": "text", "text": "It is full."}]}})
        result(session, "It is full.")
    elif "hand" in question:
        approvals.create("browser_handoff", {"task": "log in", "tab": 1}, request=current_question.current(call))
        result(session, "Your turn in Chrome.")
    elif "hang" in question:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        with open(FOLDER / "children.txt", "a") as file:
            file.write(f"{child.pid}\n")
        time.sleep(60)
    elif "slow" in question:
        time.sleep(1.5)
        result(session, "done")
    elif "crash" in question:
        print("boom", file=sys.stderr, flush=True)
        sys.exit(3)
    elif "limit" in question:
        result(session, "usage limit reached", error=True)
    else:
        result(session, "ok")


def main() -> None:
    session, resume, call = sys.argv[1], sys.argv[2] == "True", sys.argv[3]
    with open(FOLDER / "launches.txt", "a") as file:
        file.write(f"{os.getpid()} {'resume' if resume else 'new'}\n")
    if resume and session not in saved():
        result(session, "", error=True, errors=[f"No conversation found with session ID: {session}"])
        return
    if not resume and session in saved():
        print(f"Error: Session ID {session} is already in use.", file=sys.stderr, flush=True)
        sys.exit(1)
    for line in sys.stdin:
        question = json.loads(line)["message"]["content"]
        if session not in saved():
            with open(FOLDER / "saved.txt", "a") as file:
                file.write(f"{session}\n")
        answer(question, session, call)


if __name__ == "__main__":
    main()
