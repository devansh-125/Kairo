"""Unit tests for agent/answer_stream.py: which sentences Kairo may say while Claude is still writing (D-69).

The events are made by hand in the shape Claude Code sends with --include-partial-messages (seen on 2026-12-27).
Tests: SV-01 to SV-07 in TEST_CASES.md.
"""

from typing import Any

from agent.answer_stream import AnswerStream


class Said:
    """Records what the stream hands to the voice: sentences, and "|" for "this block is done"."""

    def __init__(self) -> None:
        self.items: list[str] = []
        self.stream = AnswerStream(lambda words: self.items.append("|" if words is None else words))

    def feed(self, *events: dict[str, Any]) -> list[str]:
        for event in events:
            self.stream.feed(event)
        return self.items


def start() -> dict[str, Any]:
    return {"type": "message_start", "message": {}}


def text(index: int) -> dict[str, Any]:
    return {"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}}


def words(index: int, written: str) -> dict[str, Any]:
    return {"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": written}}


def stop(index: int) -> dict[str, Any]:
    return {"type": "content_block_stop", "index": index}


def tool(index: int) -> dict[str, Any]:
    return {"type": "content_block_start", "index": index, "content_block": {"type": "tool_use", "name": "battery"}}


def end(reason: str) -> dict[str, Any]:
    return {"type": "message_delta", "delta": {"stop_reason": reason}}


def test_sentences_come_out_as_they_are_written() -> None:
    """SV-01: "Sure." as soon as the next word starts; the last sentence when the block ends."""
    said = Said()
    assert said.feed(start(), text(0), words(0, "Su"), words(0, "re.")) == []
    assert said.feed(words(0, " Your battery is at 80")) == ["Sure."]
    assert said.feed(words(0, ".5 percent")) == ["Sure."]  # 80.5: a dot inside a number is not an end
    assert said.feed(stop(0)) == ["Sure.", "Your battery is at 80.5 percent", "|"]
    said.feed(end("end_turn"))
    assert said.stream.final_spoken


def test_quotes_and_brackets_after_the_full_stop() -> None:
    """SV-02."""
    said = Said()
    said.feed(start(), text(0), words(0, 'It says "The cat is on the mat." That'), words(0, "'s all (really.) Bye"))
    assert said.items == ['It says "The cat is on the mat."', "That's all (really.)"]


def test_words_before_a_tool_are_said_before_the_tool_is_written() -> None:
    """SV-03."""
    said = Said()
    said.feed(start(), text(0), words(0, "On it."), stop(0))
    assert said.items == ["On it.", "|"]
    said.feed(tool(1), stop(1), end("tool_use"))
    assert said.items == ["On it.", "|"] and not said.stream.final_spoken


def test_after_a_tool_one_sentence_waits_for_the_end_of_the_turn() -> None:
    """SV-04: said when Claude ends its turn."""
    said = Said()
    said.feed(start(), tool(0), stop(0), end("tool_use"))
    said.feed(start(), text(0), words(0, "Sent to "), words(0, "Rahul."), stop(0))
    assert said.items == []
    said.feed(end("end_turn"))
    assert said.items == ["Sent to Rahul.", "|"] and said.stream.final_spoken


def test_after_a_tool_narration_is_never_said() -> None:
    """SV-04 (D-64): "Now I open it." then another tool: it was narration."""
    said = Said()
    said.feed(start(), tool(0), stop(0), end("tool_use"))
    said.feed(start(), text(0), words(0, "Now I open it."), stop(0), tool(1), stop(1), end("tool_use"))
    said.feed(start(), text(0), words(0, "Done."), stop(0), end("end_turn"))
    assert said.items == ["Done.", "|"] and said.stream.final_spoken


def test_after_a_tool_a_second_sentence_makes_it_the_answer() -> None:
    """SV-05: from the second sentence on, everything is said as it comes."""
    said = Said()
    said.feed(start(), tool(0), stop(0), end("tool_use"))
    said.feed(start(), text(0), words(0, "The file is a CV. "))
    assert said.items == []
    said.feed(words(0, "It has two pages. It is"))
    assert said.items == ["The file is a CV.", "It has two pages."]  # while Claude still writes
    said.feed(words(0, " from May."), stop(0), end("end_turn"))
    assert said.items == ["The file is a CV.", "It has two pages.", "It is from May.", "|"]
    assert said.stream.final_spoken


def test_thinking_is_ignored() -> None:
    """SV-06 (a sub-agent's events are dropped by LiveBrain: test_brain.py)."""
    said = Said()
    thinking = {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking"}}
    thought = {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Hmm. Ok. "}}
    said.feed(start(), thinking, thought, stop(0), text(1), words(1, "Hi."), stop(1), end("end_turn"))
    assert said.items == ["Hi.", "|"]


def test_final_spoken_only_when_the_whole_last_message_was_said() -> None:
    """SV-07: no text at the end means the call must say the answer itself."""
    said = Said()
    said.feed(start(), text(0), words(0, "On it."), stop(0), tool(1), stop(1), end("tool_use"))
    said.feed(start(), end("end_turn"))
    assert not said.stream.final_spoken


def test_two_waiting_blocks_are_both_said_at_the_end() -> None:
    """SV-04: two one-sentence blocks after a tool, no tool between them: both are the answer."""
    said = Said()
    said.feed(start(), tool(0), stop(0), end("tool_use"))
    said.feed(start(), text(0), words(0, "Done."), stop(0), text(1), words(1, "Anything else?"), stop(1))
    said.feed(end("end_turn"))
    assert said.items == ["Done.", "|", "Anything else?", "|"] and said.stream.final_spoken
