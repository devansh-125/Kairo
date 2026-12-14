"""One small interface to a language model, so the agent loop never cares which model it is (Phase 2, D-57).

Layer 3 (agent core). The loop (agent/loop.py) only ever calls `model.chat(messages, tools)` and gets a Turn:
the model's words, the tools it wants to call, and how many tokens that took.
- OllamaModel: a model on this laptop (qwen3:8b), through Ollama's HTTP API on 127.0.0.1. Kairo is only a
  client of it; nothing leaves the laptop.
- FakeModel: plays a script of Turns, for tests: no model needed, the same answer every time.
A paid API later (Claude, D-09) = one more class with the same chat(), plus a daily cost cap.
Each ModelError says whether it may pass (D-58), so the loop knows when asking once more makes sense.
Tests: LM-01 to LM-07 and RT-01 in TEST_CASES.md.
"""

import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from config import OLLAMA_MODEL, OLLAMA_URL

CONTEXT_TOKENS = 16_384   # how much the model can read at once (Ollama's default is too small for ~30 tools)
TIMEOUT_SECONDS = 180     # one answer; the first one also loads the model into the GPU
KEEP_LOADED = "10m"       # Ollama keeps the model in memory this long after a question, so the next is quick
THINKING = re.compile(r"<think>.*?</think>", re.DOTALL)  # some models still write their thinking into the answer


class ModelError(RuntimeError):
    """The model could not answer (Ollama not running, the model missing, a broken reply). Written for me.

    `passing` (D-58): a problem that may be gone a moment later (Ollama's own error 5xx, a dropped connection), so
    the loop asks once more. A lasting one (Ollama closed, the model missing, too slow) is told at once.
    """

    def __init__(self, message: str, passing: bool = False) -> None:
        super().__init__(message)
        self.passing = passing


@dataclass(frozen=True)
class ToolCall:
    """One tool the model wants to call, with its arguments."""

    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Turn:
    """One answer from the model: words, tool calls (none = this is the final answer), tokens used."""

    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tokens: int = 0

    def as_message(self) -> dict[str, Any]:
        """The model's turn as a message for the conversation, so it sees what it asked for."""
        message: dict[str, Any] = {"role": "assistant", "content": self.text}
        if self.tool_calls:
            message["tool_calls"] = [{"type": "function", "function": {"name": call.name, "arguments": call.arguments}}
                                     for call in self.tool_calls]
        return message


class Model(Protocol):
    """Anything that can answer: a name for the log, and chat()."""

    name: str

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn: ...


class OllamaModel:
    """A model running in Ollama on this laptop. `post` is replaced in tests (no Ollama needed)."""

    def __init__(self, name: str = OLLAMA_MODEL, url: str = OLLAMA_URL, think: bool = False,
                 post: Callable[[str, dict[str, Any], float], dict[str, Any]] | None = None) -> None:
        self.name = name
        self.url = url.rstrip("/")
        self.think = think  # qwen3 can think before it answers: better plans, but much slower
        self.post = post or _post_json

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        body = {"model": self.name, "messages": messages, "tools": tools, "stream": False, "think": self.think,
                "keep_alive": KEEP_LOADED, "options": {"num_ctx": CONTEXT_TOKENS, "temperature": 0}}
        data = self.post(f"{self.url}/api/chat", body, TIMEOUT_SECONDS)
        message = data.get("message")
        if not isinstance(message, dict):
            raise ModelError(f"Ollama sent an answer Kairo cannot read: {str(data)[:200]}")
        calls = [_tool_call(call) for call in message.get("tool_calls") or []]
        text = THINKING.sub("", str(message.get("content") or "")).strip()
        tokens = int(data.get("prompt_eval_count") or 0) + int(data.get("eval_count") or 0)
        return Turn(text, calls, tokens)


class FakeModel:
    """For tests: answers with the next Turn of its script, and keeps every conversation it was shown."""

    def __init__(self, *turns: Turn, name: str = "fake") -> None:
        self.name = name
        self.turns = list(turns)
        self.seen: list[list[dict[str, Any]]] = []  # a copy of the messages at each call
        self.tools: list[str] = []                  # the tool names it was offered (last call)

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        self.seen.append([dict(message) for message in messages])
        self.tools = [tool["function"]["name"] for tool in tools]
        return self.turns.pop(0) if self.turns else Turn("(the fake model has nothing more to say)")


# ---------- Helpers ----------


def _tool_call(call: Any) -> ToolCall:
    """Ollama's {"function": {"name": ..., "arguments": {...}}}. Some models send the arguments as JSON text."""
    function = call.get("function") if isinstance(call, dict) else None
    if not isinstance(function, dict) or not isinstance(function.get("name"), str):
        raise ModelError(f"The model asked for a tool in a form Kairo cannot read: {str(call)[:200]}")
    arguments = function.get("arguments") or {}
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            arguments = {"_unreadable": arguments}  # the loop tells the model its arguments were not JSON
    return ToolCall(function["name"], arguments if isinstance(arguments, dict) else {"_unreadable": arguments})


def _post_json(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    """One HTTP POST with JSON to Ollama on this laptop, and its JSON answer. Clear errors for the usual problems."""
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # only OLLAMA_URL, on this laptop
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:300]
        if error.code == 404 and "not found" in detail:
            raise ModelError(f"The model {body.get('model')} is not in Ollama. Run: ollama pull {body.get('model')}") from error
        # 5xx: a problem inside Ollama (like "llama runner process has terminated" when the GPU is full): passing
        raise ModelError(f"Ollama answered with an error ({error.code}): {detail}", passing=error.code >= 500) from error
    except urllib.error.URLError as error:  # nobody answered at OLLAMA_URL (it wraps "connection refused")
        raise ModelError("Ollama is not running, so Kairo's own loop cannot think. Start the Ollama app and "
                         "ask again.") from error
    except ConnectionError as error:  # Ollama answered, then the connection broke mid-answer: passing
        raise ModelError(f"The connection to Ollama broke during the answer ({type(error).__name__}).",
                         passing=True) from error
    except TimeoutError as error:
        raise ModelError(f"The model did not answer within {timeout:g} seconds.") from error
    except json.JSONDecodeError as error:
        raise ModelError("Ollama sent an answer that is not JSON.") from error
