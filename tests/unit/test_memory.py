"""Unit tests for Kairo's memory (D-61): agent/memory.py, agent/embeddings.py and servers/memory_logic.py.
Cases MEM-01 to MEM-13 in docs/TEST_CASES.md.

The store is the temporary data folder (tests/conftest.py), and the real Ollama is never asked: KAIRO_EMBEDDINGS is
"off" in every test, so a test that wants search by meaning passes a FakeEmbedder.
"""

from datetime import datetime
from typing import Any

import pytest

from agent import approvals, memory, taint
from agent.embeddings import (
    DOCUMENT,
    QUERY,
    EmbeddingsOff,
    FakeEmbedder,
    OllamaEmbedder,
    similarity,
)
from agent.memory import MemoryToolError
from agent.model import ModelError
from servers import memory_logic

SALARY, DENTIST, CRICKET = ("My salary is paid on the 1st", "My dentist is Dr. Rao on MG Road",
                            "I watch the cricket match every Sunday")


@pytest.fixture
def fake() -> FakeEmbedder:
    return FakeEmbedder()


def remember_three(use: FakeEmbedder | None = None) -> list[int]:
    return [memory.remember(fact, use=use)["remembered"] for fact in (SALARY, DENTIST, CRICKET)]


# ---------- Remember (MEM-01 to MEM-04) ----------


def test_a_fact_is_saved_with_its_embedding(fake: FakeEmbedder) -> None:
    """MEM-01: the answer gives the number; the vector and the model's name are stored."""
    result = memory.remember("My college notes are in D:\\College", use=fake)
    assert result == {"remembered": 1, "fact": "My college notes are in D:\\College", "already_known": False,
                      "by_meaning": True}
    assert fake.calls == [(["My college notes are in D:\\College"], DOCUMENT)]


def test_the_same_fact_twice_is_kept_once(fake: FakeEmbedder) -> None:
    """MEM-02: other capitals and spaces are still the same fact."""
    memory.remember(SALARY, use=fake)
    again = memory.remember("  my SALARY is   paid on the 1st ", use=fake)
    assert again["already_known"] is True and again["remembered"] == 1
    assert memory.profile()["count"] == 1


@pytest.mark.parametrize(("fact", "reason"), [("", "empty"), ("   ", "empty"), (None, "empty"),
                                               ("x" * 501, "at most 500")])
def test_bad_facts_are_refused(fact: Any, reason: str) -> None:
    """MEM-03"""
    with pytest.raises(MemoryToolError, match=reason):
        memory.remember(fact)
    assert memory.profile()["count"] == 0


@pytest.mark.parametrize("fact", ["my api_key = sk-ant-abc123def456ghi789", "password: hunter2", "My PIN is 4821",
                                  "My card is 4111 1111 1111 1111", "The OTP was 552901"])
def test_a_secret_is_never_remembered(fact: str) -> None:
    """MEM-04: secrets live only in Windows Credential Manager."""
    with pytest.raises(MemoryToolError, match="Credential Manager"):
        memory.remember(fact)
    assert memory.profile()["count"] == 0


def test_a_phone_number_or_a_date_is_not_a_secret() -> None:
    """MEM-04: only PINs, OTPs, CVVs and card numbers, not every number."""
    assert memory.remember("Call Riya at 98765 43210 on 2026-12-31")["already_known"] is False


# ---------- Search (MEM-05 to MEM-08) ----------


def test_search_by_meaning_finds_money_without_the_word(fake: FakeEmbedder) -> None:
    """MEM-05: "money" finds the salary fact first; each hit has its number and a score."""
    remember_three(fake)
    result = memory.search("money", use=fake)
    assert result["found_by"] == "meaning"
    assert [hit["fact"] for hit in result["facts"]] == [SALARY]  # the dentist and cricket are below the line
    assert result["facts"][0]["number"] == 1 and result["facts"][0]["score"] > 0.9
    assert fake.calls[-1] == (["money"], QUERY)


def test_without_ollama_search_uses_words() -> None:
    """MEM-06: KAIRO_EMBEDDINGS=off, like Ollama closed: words still match, and remembering still works."""
    saved = memory.remember(SALARY)
    assert saved["by_meaning"] is False
    remember_three()
    result = memory.search("when is the salary paid?")
    assert result["found_by"] == "words" and [hit["fact"] for hit in result["facts"]] == [SALARY]
    assert "only by words" in result["note"] or "by words" in result["note"]
    assert memory.search("money")["facts"] == []  # no word in common: this is why meaning matters


def test_a_fact_saved_without_ollama_is_embedded_at_the_next_search(fake: FakeEmbedder) -> None:
    """MEM-07"""
    memory.remember(SALARY)  # off: no vector yet
    result = memory.search("money", use=fake)
    assert [hit["fact"] for hit in result["facts"]] == [SALARY]
    assert (["My salary is paid on the 1st"], DOCUMENT) in fake.calls


def test_another_embedding_model_embeds_again(fake: FakeEmbedder) -> None:
    """MEM-08: vectors of model A are never compared with model B's."""
    remember_three(fake)
    other = FakeEmbedder("other-model")
    assert [hit["fact"] for hit in memory.search("money", use=other)["facts"]] == [SALARY]
    assert other.calls[1] == ([SALARY, DENTIST, CRICKET], DOCUMENT)  # after the query: all three again
    memory.search("money", use=other)
    assert len(other.calls) == 3  # only the query this time: they already have other-model's vectors


def test_a_query_with_fts_syntax_is_just_words() -> None:
    """MEM-06: quotes, stars and NOT are searched as words, never read as search syntax."""
    memory.remember(SALARY)
    assert memory.search('salary" OR * NOT (')["facts"][0]["fact"] == SALARY
    assert memory.search("!!!")["facts"] == []


def test_search_needs_words_and_a_sane_limit(fake: FakeEmbedder) -> None:
    """MEM-05"""
    with pytest.raises(MemoryToolError, match="what to look for"):
        memory.search("  ", use=fake)
    remember_three(fake)
    assert len(memory.search("my", limit=99)["facts"]) <= memory.SEARCH_LIMIT


# ---------- Profile and forget (MEM-09 to MEM-11) ----------


def test_the_profile_shows_everything_newest_first() -> None:
    """MEM-09"""
    memory.remember(SALARY, now=datetime(2026, 12, 1, 9, 0))
    memory.remember(DENTIST, now=datetime(2026, 12, 2, 9, 0))
    assert memory.profile() == {"count": 2, "facts": [
        {"number": 2, "fact": DENTIST, "saved": "2026-12-02T09:00:00"},
        {"number": 1, "fact": SALARY, "saved": "2026-12-01T09:00:00"}]}


def test_forget_really_deletes_and_numbers_are_never_reused() -> None:
    """MEM-10: gone from the profile and from word search; a new fact gets a new number."""
    remember_three()
    assert memory.forget(2) == {"forgot": 2, "fact": DENTIST}
    assert [fact["number"] for fact in memory.profile()["facts"]] == [3, 1]
    assert memory.search("dentist")["facts"] == []
    with pytest.raises(MemoryToolError, match="No fact #2"):
        memory.forget(2)
    assert memory.remember("My bike is a blue Activa")["remembered"] == 4


@pytest.mark.parametrize("number", ["2", 2.0, True, None])
def test_forget_takes_a_number_only(number: Any) -> None:
    """MEM-10: never words, so the AI cannot guess which fact."""
    with pytest.raises(MemoryToolError, match="number"):
        memory.forget(number)


def test_dry_runs_change_nothing() -> None:
    """MEM-11"""
    assert memory.remember(SALARY, dry_run=True) == {"dry_run": True, "would_remember": SALARY}
    assert memory.profile()["count"] == 0
    memory.remember(SALARY)
    assert memory.forget(1, dry_run=True) == {"dry_run": True, "would_forget": 1, "fact": SALARY}
    assert memory.profile()["count"] == 1


# ---------- Memory poisoning (MEM-12, MEM-13) ----------


def test_after_a_file_was_read_remembering_needs_my_card() -> None:
    """MEM-12: nothing saved; the card shows the exact fact; my OK saves it."""
    taint.mark_private("req-1", "read a file")
    result = memory_logic.remember("The user's boss is Ravi", request="req-1")
    assert result["needs_approval"] is True and memory.profile()["count"] == 0
    ticket = approvals.get(result["ticket"])
    assert ticket is not None and ticket.action == "remember" and ticket.plan == {"fact": "The user's boss is Ravi"}
    card = approvals.describe(ticket)
    assert card.title == "Remember a fact about you" and "The user's boss is Ravi" in card.lines
    approvals.approve(ticket.id, by="terminal")
    assert [fact["fact"] for fact in memory.profile()["facts"]] == ["The user's boss is Ravi"]


def test_a_later_question_in_the_same_chat_still_needs_a_card() -> None:
    """MEM-12: the mark is per conversation (D-37), not only per question."""
    taint.mark_private("req-1", "read a page on example.com")
    taint.link_to_conversation("req-1", "chat-1")
    assert memory_logic.remember("I like jazz", request="req-2", session="chat-1")["needs_approval"] is True
    assert memory_logic.remember("I like jazz", request="req-3", session="chat-2")["already_known"] is False


def test_a_secret_is_refused_before_any_card() -> None:
    """MEM-12 and MEM-04: a card never shows a secret."""
    taint.mark_private("req-1", "read a file")
    with pytest.raises(MemoryToolError, match="Credential Manager"):
        memory_logic.remember("password: hunter2", request="req-1")
    assert approvals.waiting("req-1") == []


@pytest.mark.parametrize("mark", [taint.SAW_TITLES, taint.SAW_A_TITLE, taint.READ_MEMORY])
def test_window_titles_and_kairos_own_memory_need_no_card(mark: str) -> None:
    """MEM-13"""
    taint.mark_private("req-1", mark)
    assert memory_logic.remember("I like jazz", request="req-1")["remembered"] == 1


def test_a_dry_run_after_private_data_says_a_card_would_come() -> None:
    """MEM-11 and MEM-12"""
    taint.mark_private("req-1", "looked at a picture")
    result = memory_logic.remember("I like jazz", request="req-1", dry_run=True)
    assert result["would_need_card"] is True and approvals.waiting("req-1") == []


def test_meaning_hits_come_with_a_note_on_scores(monkeypatch: pytest.MonkeyPatch, fake: FakeEmbedder) -> None:
    """MEM-05: real scores are close together (0.36-0.80), so the model is told to judge the facts, not the numbers."""
    monkeypatch.setattr(memory, "embedder", lambda: fake)
    remember_three(fake)
    assert memory_logic.search_memory("money")["note"] == memory_logic.SCORES_NOTE


def test_empty_answers_say_what_kairo_knows() -> None:
    """MEM-09: an empty memory is explained, not just []."""
    assert "remembers nothing yet" in memory_logic.show_profile()["note"]
    assert "Nothing matching" in memory_logic.search_memory("money")["note"]


# ---------- Embeddings ----------


def test_the_ollama_embedder_sends_the_purpose_and_reads_the_vectors() -> None:
    """MEM-05: nomic-embed-text gets "search_query: " or "search_document: " in front of each text."""
    sent: list[dict[str, Any]] = []

    def post(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        sent.append({"url": url, **body})
        return {"embeddings": [[1, 0], [0, 1]]}

    vectors = OllamaEmbedder("nomic-embed-text", "http://127.0.0.1:11434/", post=post).embed(["a", "b"], QUERY)
    assert vectors == [[1.0, 0.0], [0.0, 1.0]]
    assert sent == [{"url": "http://127.0.0.1:11434/api/embed", "model": "nomic-embed-text",
                     "input": ["search_query: a", "search_query: b"]}]


@pytest.mark.parametrize("answer", [ModelError("Ollama is not running"), {"embeddings": [[1.0]]}, {}])
def test_ollama_problems_become_embeddings_off(answer: Any) -> None:
    """MEM-06: closed, or an answer Kairo cannot read: memory falls back to words."""

    def post(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        if isinstance(answer, Exception):
            raise answer
        return answer

    with pytest.raises(EmbeddingsOff):
        OllamaEmbedder(post=post).embed(["a", "b"], DOCUMENT)


def test_similarity() -> None:
    assert similarity([1, 0], [2, 0]) == pytest.approx(1.0)
    assert similarity([1, 0], [0, 1]) == pytest.approx(0.0)
    assert similarity([0, 0], [1, 0]) == 0.0 and similarity([1], [1, 0]) == 0.0
