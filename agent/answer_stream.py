"""The answer as Claude writes it, cut into sentences, so Kairo's voice starts before the answer is done (D-69).

Layer 3 (agent core, plain logic, no Windows and no sound). The warm brain of a call (brain.LiveBrain) asks
Claude Code for its "partial messages": small pieces of text, sent while Claude is still writing. This class
gets each of those events and decides which sentences may be said now:
- Before the first tool of a question, every sentence is said as soon as it is complete: "On it." (said before
  the tool even starts), or a whole answer that needs no tool.
- After a tool, the text may be the answer, or narration between tools ("Now I open WhatsApp."), which Kairo never
  says (Skydive style, D-64). Narration is one short sentence, so the first sentence waits: a second sentence in
  the same block means it is the answer, and from then on everything is said as it comes. A block of one sentence
  is said when Claude ends its turn, and dropped (only shown) when a tool comes next.
- Thinking is ignored (LiveBrain also drops events of a sub-agent).
A sentence ends at . ! ? or … (with any closing quotes or brackets) followed by a space; the rest of a block is its
last sentence. `say(None)` means "this block is done": the voice closes that block's utterance.
`final_spoken` says if the whole final answer went to the voice, so the call does not say it a second time.
Tests: SV-01 to SV-07 in TEST_CASES.md.
"""

import re
from collections.abc import Callable
from typing import Any

SENTENCE_END = re.compile(r"[.!?…][\"'”’)\]]*\s+")
ANSWER_AFTER = 2  # after a tool, this many sentences in one block make it the answer, not narration


class AnswerStream:
    """Turns Claude Code's stream events into sentences to say. `say(sentence)`, then `say(None)` per block."""

    def __init__(self, say: Callable[[str | None], None]) -> None:
        self._say = say
        self.tool_used = False      # a tool has started in this question: text after it may be narration
        self.final_spoken = False   # the last message's text all went to the voice
        self._block: int | None = None  # the text block being written (its index in the message)
        self._text = ""                 # its words not cut into sentences yet
        self._held: list[str] = []      # its sentences that wait: answer or narration?
        self._speaking = False          # this block is said as it comes
        self._waiting: list[tuple[int, list[str]]] = []  # finished blocks after a tool: said if the turn ends
        self._said: list[bool] = []     # for each text block of this message: did it go to the voice?

    def feed(self, event: dict[str, Any]) -> None:
        """One event of Claude Code's stream ("message_start", "content_block_delta"...)."""
        kind = event.get("type")
        if kind == "message_start":
            self._said, self.final_spoken = [], False
        elif kind == "content_block_start":
            self._start(event.get("index"), event.get("content_block") or {})
        elif kind == "content_block_delta":
            delta = event.get("delta") or {}
            if delta.get("type") == "text_delta" and self._block is not None and event.get("index") == self._block:
                self._text += str(delta.get("text", ""))
                self._cut()
        elif kind == "content_block_stop":
            if self._block is not None and event.get("index") == self._block:
                self._stop()
        elif kind == "message_delta":
            self._end_of_message((event.get("delta") or {}).get("stop_reason"))

    # ---------- Helpers ----------

    def _start(self, index: Any, block: dict[str, Any]) -> None:
        if block.get("type") == "tool_use":
            self.tool_used = True
            self._waiting = []  # what waited was narration before this tool: never said
        elif block.get("type") == "text":
            self._block, self._text, self._held = index, "", []
            self._speaking = not self.tool_used

    def _cut(self) -> None:
        """Every complete sentence in the words so far (one followed by a space)."""
        while match := SENTENCE_END.search(self._text):
            sentence, self._text = self._text[:match.end()].strip(), self._text[match.end():]
            self._sentence(sentence)

    def _sentence(self, sentence: str) -> None:
        if not sentence:
            return
        if self._speaking:
            self._say(sentence)
            return
        self._held.append(sentence)
        if len(self._held) >= ANSWER_AFTER:  # two sentences after a tool: this is the answer
            self._speaking = True
            for one in self._held:
                self._say(one)
            self._held = []

    def _stop(self) -> None:
        """The block is written: its last words are a sentence too."""
        self._sentence(self._text.strip())
        self._text, self._block = "", None
        if self._speaking:
            self._say(None)
            self._said.append(True)
        else:
            self._waiting.append((len(self._said), self._held))
            self._said.append(False)
        self._held = []

    def _end_of_message(self, stop_reason: Any) -> None:
        """Claude says why it stopped: a tool comes next (what waited was narration), or its turn is over."""
        if stop_reason == "tool_use":
            self._waiting = []
            return
        for place, sentences in self._waiting:
            for one in sentences:
                self._say(one)
            self._say(None)
            self._said[place] = True
        self._waiting = []
        self.final_spoken = bool(self._said) and all(self._said)
