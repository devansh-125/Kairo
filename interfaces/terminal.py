"""Kairo in the terminal: you type, Kairo answers.

Layer 5 (interface). It only talks to you; the thinking happens in agent/brain.py.
Run from the kairo folder:   uv run python -m interfaces.terminal   (or just: kairo)
"""

from agent.brain import BrainError, Reply, ask
from config import ALLOWED_ROOTS, WRITE_ROOTS

EXIT_WORDS = {"exit", "quit", "bye"}


def main() -> None:
    """Read a question, ask the brain, print the answer. Repeat until you type exit."""
    print_welcome()
    session_id: str | None = None
    while True:
        question = read_question()
        if question is None:
            break
        if not question:
            continue
        print("Kairo is thinking...")
        try:
            reply: Reply = ask(question, session_id)
        except BrainError as error:
            print(f"Kairo: Sorry, something went wrong. {error}\n")
            continue
        session_id = reply.session_id  # remember the conversation for the next question
        print(f"Kairo: {reply.text}\n")
    print("Kairo: Bye!")


def print_welcome() -> None:
    """Show who Kairo is, where it may look, where it may change things, and what is blocked."""
    print("Kairo is ready. Type your question, or 'exit' to stop.")
    print(f"  Can look in:    {', '.join(str(root) for root in ALLOWED_ROOTS[1:])}")
    print(f"  Can change:     {', '.join(str(root) for root in WRITE_ROOTS)}")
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
