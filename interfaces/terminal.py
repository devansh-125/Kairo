"""Kairo in the terminal: you type, Kairo answers.

Layer 5 (interface). It only talks to you; the thinking happens in agent/brain.py (Claude Code), or in Kairo's
own loop (agent/loop.py, D-57) when BRAIN in config.py says "own_loop" or Kairo starts with: kairo --own-loop
When an answer asks for a DANGEROUS action, the terminal shows the plan from the
ticket and asks me. Only my typed "yes" approves (D-25).
The kill switch (D-31): Ctrl+C while Kairo works, or typing "stop", stops everything (also what
the panel is doing); typing "resume" goes on.
Run from the kairo folder:   uv run python -m interfaces.terminal   (or just: kairo)
"""

import sys
from collections.abc import Callable
from dataclasses import replace

from agent import approvals, killswitch, loop
from agent.approvals import ApprovalError, Ticket
from agent.brain import BrainError, Reply, ask
from config import (
    ALLOWED_ROOTS,
    APPROVAL_ROOTS,
    BRAIN,
    BULK_LIMIT,
    OLLAMA_MODEL,
    SANDBOX,
    WRITE_ROOTS,
)

EXIT_WORDS = {"exit", "quit", "bye"}
STOP_WORDS = {"stop"}
RESUME_WORDS = {"resume"}
STOPPED_NOTE = ("Stopped. Everything Kairo was doing has ended, and waiting approvals were cancelled. "
                "Type resume to go on.")
YES_WORDS = {"yes", "y"}
TERMINAL_LINES = 40  # a long plan shows this many lines first
OWN_LOOP_FLAG = "--own-loop"


def uses_own_loop(arguments: list[str], setting: str = BRAIN) -> bool:
    """Kairo's own loop (D-57) when started with --own-loop, or when config.py's BRAIN says so."""
    return OWN_LOOP_FLAG in arguments or setting == "own_loop"


def main(arguments: list[str] | None = None) -> None:
    """Read a question, ask the brain, print the answer. Repeat until you type exit."""
    # When the output is not a real console (a pipe, a file, some terminals), Windows uses an old
    # text encoding that has no "→" or emoji, and printing them would crash. Show "?" instead.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    own_loop = uses_own_loop(sys.argv[1:] if arguments is None else arguments)
    print_welcome(own_loop)
    session_id: str | None = None
    while True:
        question = read_question()
        if question is None:
            break
        if not question:
            continue
        if question.lower() in STOP_WORDS | RESUME_WORDS:
            print(f"Kairo: {press_switch(question.lower())}\n")
            continue
        print("Kairo is thinking... (Ctrl+C stops everything)")
        try:
            reply: Reply = loop.ask(question, session_id) if own_loop else ask(question, session_id)
        except KeyboardInterrupt:  # Ctrl+C while Kairo works = the kill switch (D-31)
            killswitch.stop("terminal")
            print(f"\nKairo: {STOPPED_NOTE}\n")
            continue
        except BrainError as error:
            print(f"Kairo: {error}\n" if "kill switch" in str(error) else f"Kairo: Sorry, something went wrong. {error}\n")
            continue
        session_id = reply.session_id  # remember the conversation for the next question
        print(f"Kairo: {reply.text}\n")
        for ticket in reply.tickets:  # DANGEROUS actions waiting for my OK (D-25)
            decide(ticket)
    print("Kairo: Bye!")


def press_switch(word: str) -> str:
    """Typed "stop" or "resume": press the kill switch, or go on (D-31)."""
    if word in STOP_WORDS:
        killswitch.stop("terminal")
        return STOPPED_NOTE
    if not killswitch.is_stopped():
        return "Kairo is not stopped."
    killswitch.resume("terminal")
    return "Running again. Ask me anything."


def decide(ticket: Ticket, read: Callable[[str], str] | None = None) -> None:
    """Show the plan from the ticket and ask me. Only "yes" approves; "list" shows every line of
    a long plan first; anything else refuses."""
    print(approval_box(ticket))
    answer = "list"
    while answer == "list":
        try:
            answer = (read or input)("  Approve? Type yes or no (or list): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer == "list":
            print(approval_box(ticket, every_line=True))
    try:
        if answer in YES_WORDS:
            result = approvals.approve(ticket.id, by="terminal")
            print(f"  {approvals.status_text(replace(ticket, status='done', result=result))}\n")
        else:
            approvals.deny(ticket.id, by="terminal")
            print("  OK, I won't. Nothing was changed.\n")
    except ApprovalError as error:  # expired, already used, or things changed
        print(f"  Not done: {error}\n")


def approval_box(ticket: Ticket, every_line: bool = False) -> str:
    """The plan exactly as stored in the ticket, never the AI's words. A long plan (thousands of
    files, D-28) shows its first lines; "list" shows all of them."""
    description = approvals.describe(ticket)
    shown = description.lines if every_line else description.lines[:TERMINAL_LINES]
    lines = [f"  +-- Kairo needs your OK (approval {ticket.id}, until {ticket.expires:%H:%M}) ---",
             f"  | {description.title}"]
    lines += [f"  |   {line}" for line in shown]
    if len(description.lines) > len(shown):
        lines.append(f"  |   ... and {len(description.lines) - len(shown):,} more lines. Type list to see them all.")
    lines += [f"  | {description.footer}", "  +" + "-" * 60]
    return "\n".join(lines)


def print_welcome(own_loop: bool = False) -> None:
    """Show who Kairo is, which brain thinks, where it may look, where it may change things, and what is blocked."""
    print("Kairo is ready. Type your question, or 'exit' to stop.")
    if own_loop:
        print(f"  Brain:          Kairo's own loop with {OLLAMA_MODEL} on this laptop (nothing leaves the laptop)")
    else:
        print("  Brain:          Claude Code (your Pro plan)")
    print(f"  Can look in:    {', '.join(str(root) for root in ALLOWED_ROOTS[1:])}")
    print(f"  Can delete:     {', '.join(str(root) for root in APPROVAL_ROOTS if root != SANDBOX)}"
          " (only after you type yes)")
    print(f"  Can change:     {', '.join(str(root) for root in WRITE_ROOTS)} (without asking, up to "
          f"{BULK_LIMIT} changes per question; more, or anywhere else, only after you type yes)")
    print("  Kill switch:    Ctrl+C while Kairo works, or type stop. Type resume to go on.")
    print("  Always blocked: secrets, Windows system folders, other users, Kairo itself")
    print()


def read_question() -> str | None:
    """Read one line from you. None means stop (exit word, Ctrl+C or Ctrl+Z)."""
    try:
        text = input("You: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    return None if text.lower() in EXIT_WORDS else text


if __name__ == "__main__":
    main()
