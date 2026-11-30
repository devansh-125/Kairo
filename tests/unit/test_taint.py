"""Unit tests for agent/taint.py, the private-data memory of a conversation (D-37). Case BR-08."""

from agent import taint


def test_a_fresh_conversation_is_clean() -> None:
    assert taint.is_private("q1", None) is False
    assert taint.sites("q1", None) == set()


def test_private_data_counts_for_the_rest_of_the_conversation() -> None:
    """BR-08: question 1 reads a file; question 2 of the SAME chat still knows, a new chat does not."""
    taint.mark_private("q1", "read a file")
    assert taint.is_private("q1", None)
    assert not taint.is_private("q2", "chat-A")  # not linked yet: brain.py links after the answer
    taint.link_to_conversation("q1", "chat-A")
    assert taint.is_private("q2", "chat-A")
    assert not taint.is_private("q3", "chat-B")


def test_sites_used_are_remembered_per_conversation() -> None:
    taint.remember_site("q1", "youtube.com")
    taint.link_to_conversation("q1", "chat-A")
    taint.remember_site("q2", "google.com")
    assert taint.sites("q2", "chat-A") == {"youtube.com", "google.com"}
    assert taint.sites("q9", "chat-B") == set()
