"""Unit tests for agent/model.py (Phase 2, D-57). Cases LM-01 to LM-07 in docs/TEST_CASES.md.

Ollama is replaced by a fake `post` that returns what Ollama would. One canary asks the REAL qwen3:8b, only when
Ollama runs on this laptop with that model (never on GitHub's computer).
"""

import json
import urllib.error
import urllib.request
from typing import Any

import pytest

from agent import model
from agent.model import FakeModel, ModelError, OllamaModel, ToolCall, Turn
from config import OLLAMA_MODEL, OLLAMA_URL

BATTERY_TOOL = {"type": "function", "function": {
    "name": "battery", "description": "The laptop's battery: percent left and whether it is charging.",
    "parameters": {"type": "object", "properties": {}}}}


def ollama_says(answer: dict[str, Any], sent: list[dict[str, Any]] | None = None) -> OllamaModel:
    """An OllamaModel whose Ollama always gives `answer`, and remembers each request in `sent`."""
    def post(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        (sent if sent is not None else []).append({"url": url, "body": body, "timeout": timeout})
        return answer

    return OllamaModel(post=post)


def test_the_request_has_the_model_the_tools_and_a_big_enough_memory() -> None:
    """LM-01: one request, not streamed, thinking off, temperature 0, room for ~30 tools."""
    sent: list[dict[str, Any]] = []
    ollama_says({"message": {"role": "assistant", "content": "Hi!"}}, sent).chat(
        [{"role": "user", "content": "hello"}], [BATTERY_TOOL])
    request = sent[0]
    assert request["url"] == f"{OLLAMA_URL}/api/chat"
    body = request["body"]
    assert (body["model"], body["stream"], body["think"]) == (OLLAMA_MODEL, False, False)
    assert body["tools"] == [BATTERY_TOOL] and body["messages"] == [{"role": "user", "content": "hello"}]
    assert body["options"] == {"num_ctx": model.CONTEXT_TOKENS, "temperature": 0}


def test_words_tool_calls_and_tokens_are_read() -> None:
    """LM-02: the tools it wants (arguments as a dict, or as JSON text from some models) and the tokens used."""
    turn = ollama_says({"message": {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": "battery", "arguments": {}}},
        {"function": {"name": "list_folder", "arguments": '{"path": "C:\\\\Users"}'}},
    ]}, "prompt_eval_count": 4900, "eval_count": 21}).chat([], [])
    assert turn == Turn("", [ToolCall("battery", {}), ToolCall("list_folder", {"path": "C:\\Users"})], 4921)


def test_thinking_written_into_the_answer_is_removed() -> None:
    """LM-03: qwen3 may still write <think>...</think> before its answer: the user never sees it."""
    turn = ollama_says({"message": {"content": "<think>The user wants the battery.</think>\n\nIt is at 80%."}}).chat([], [])
    assert turn.text == "It is at 80%."


def test_unreadable_answers_are_clear_errors() -> None:
    """LM-04: no message, or a tool call without a name: a clear ModelError; arguments that are not JSON are
    passed on marked, so the loop can tell the model."""
    with pytest.raises(ModelError, match="cannot read"):
        ollama_says({"error": "something"}).chat([], [])
    with pytest.raises(ModelError, match="cannot read"):
        ollama_says({"message": {"tool_calls": [{"function": {"arguments": {}}}]}}).chat([], [])
    turn = ollama_says({"message": {"tool_calls": [{"function": {"name": "battery", "arguments": "{oops"}}]}}).chat([], [])
    assert turn.tool_calls == [ToolCall("battery", {"_unreadable": "{oops"})]


@pytest.mark.parametrize(("problem", "words"), [
    (urllib.error.URLError(ConnectionRefusedError(10061, "refused")), "Ollama is not running"),
    (urllib.error.HTTPError(OLLAMA_URL, 404, "Not Found", None, None), "is not in Ollama. Run: ollama pull"),  # type: ignore[arg-type]
    (TimeoutError("timed out"), "did not answer within"),
])
def test_the_usual_problems_say_what_to_do(problem: Exception, words: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """LM-05: Ollama closed, the model not downloaded, or too slow: a sentence I can act on."""
    if isinstance(problem, urllib.error.HTTPError):
        problem.read = lambda *args: b'{"error":"model \\"qwen3:8b\\" not found, try pulling it first"}'  # type: ignore[method-assign]

    def fail(*args: object, **options: object) -> None:
        raise problem

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    with pytest.raises(ModelError, match=words):
        OllamaModel().chat([], [])


def http_error(code: int, body: bytes) -> urllib.error.HTTPError:
    error = urllib.error.HTTPError(OLLAMA_URL, code, "Error", None, None)  # type: ignore[arg-type]
    error.read = lambda *args: body  # type: ignore[method-assign]
    return error


@pytest.mark.parametrize(("problem", "passing"), [
    (http_error(500, b'{"error":"llama runner process has terminated"}'), True),
    (http_error(503, b'{"error":"server busy"}'), True),
    (ConnectionResetError(10054, "An existing connection was forcibly closed"), True),
    (http_error(404, b'{"error":"model \\"qwen3:8b\\" not found, try pulling it first"}'), False),
    (http_error(400, b'{"error":"invalid request"}'), False),
    (urllib.error.URLError(ConnectionRefusedError(10061, "refused")), False),
    (TimeoutError("timed out"), False),
])
def test_which_problems_may_pass(problem: Exception, passing: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    """RT-01 (D-58): only a problem inside Ollama (5xx) or a connection that broke mid-answer is worth asking
    once more. Ollama closed, a missing model, a bad request or a 3-minute wait would only fail again."""
    def fail(*args: object, **options: object) -> None:
        raise problem

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    with pytest.raises(ModelError) as caught:
        OllamaModel().chat([], [])
    assert caught.value.passing is passing


def test_a_turn_becomes_the_message_the_model_sees_next_time() -> None:
    """LM-06: the model must see the tools it asked for, in Ollama's form."""
    assert Turn("ok").as_message() == {"role": "assistant", "content": "ok"}
    assert Turn("", [ToolCall("battery", {})]).as_message() == {"role": "assistant", "content": "", "tool_calls": [
        {"type": "function", "function": {"name": "battery", "arguments": {}}}]}


def test_the_fake_model_plays_its_script_and_remembers_what_it_saw() -> None:
    """LM-06: for the loop's tests."""
    fake = FakeModel(Turn("first"), Turn("second"))
    assert fake.chat([{"role": "user", "content": "a"}], [BATTERY_TOOL]).text == "first"
    assert fake.chat([], []).text == "second"
    assert fake.chat([], []).text == "(the fake model has nothing more to say)"
    assert fake.seen[0] == [{"role": "user", "content": "a"}] and fake.tools == []


# ---------- The real model (canary) ----------


def ollama_has_the_model() -> bool:
    """Ollama runs on this laptop and has the model (never on GitHub's computer)."""
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2) as response:
            names = [entry["name"] for entry in json.loads(response.read())["models"]]
    except (OSError, ValueError, KeyError):
        return False
    return OLLAMA_MODEL in names


@pytest.mark.skipif(not ollama_has_the_model(), reason=f"Ollama with {OLLAMA_MODEL} is not running here")
def test_the_real_model_asks_for_the_right_tool() -> None:
    """LM-07: qwen3:8b on this laptop, asked about the battery, calls the battery tool (not words, not a guess)."""
    turn = OllamaModel().chat([{"role": "system", "content": "You are Kairo. Use your tools; never guess."},
                               {"role": "user", "content": "What's my battery level?"}], [BATTERY_TOOL])
    assert [call.name for call in turn.tool_calls] == ["battery"]
    assert turn.tokens > 0
