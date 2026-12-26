"""Embeddings: text turned into a list of numbers, so Kairo can search by meaning (D-61).

Layer 3 (agent core). Texts that mean similar things get similar numbers, so "money" lands near "my salary is
paid on the 1st" even with no word in common. Kairo asks a small model in Ollama on this laptop
(EMBED_MODEL, `ollama pull nomic-embed-text`); nothing leaves the laptop.
nomic-embed-text wants to know what each text is for: "search_document: " for what is stored, "search_query: " for
what is searched. Without these prefixes its scores are worse.
- OllamaEmbedder: the real one. EmbeddingsOff when Ollama is closed or the model is missing: memory then falls
  back to keyword search (agent/memory.py).
- FakeEmbedder: for tests, words to fixed numbers, so tests never need Ollama.
- similarity(): cosine similarity, 1.0 = same direction (same meaning), about 0 = unrelated.
Tests: MEM-05 to MEM-08 in TEST_CASES.md.
"""

import math
from collections.abc import Callable
from typing import Any, Protocol

from agent.model import ModelError, _post_json
from config import EMBED_MODEL, OLLAMA_URL

TIMEOUT_SECONDS = 60  # the first call also loads the model
DOCUMENT, QUERY = "search_document: ", "search_query: "


class EmbeddingsOff(RuntimeError):
    """No embeddings right now (Ollama closed, model missing): the message says why."""


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str], purpose: str) -> list[list[float]]:
        """One vector per text. purpose: DOCUMENT (stored) or QUERY (searched)."""
        ...


class OllamaEmbedder:
    """Embeddings from Ollama's /api/embed on this laptop."""

    def __init__(self, name: str = EMBED_MODEL, url: str = OLLAMA_URL,
                 post: Callable[[str, dict[str, Any], float], dict[str, Any]] = _post_json) -> None:
        self.name, self.url, self.post = name, url.rstrip("/"), post

    def embed(self, texts: list[str], purpose: str) -> list[list[float]]:
        if not texts:
            return []
        try:
            data = self.post(f"{self.url}/api/embed", {"model": self.name, "input": [purpose + text for text in texts]},
                             TIMEOUT_SECONDS)
        except ModelError as error:
            raise EmbeddingsOff(f"No search by meaning right now, only by words. {error}") from error
        vectors = data.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise EmbeddingsOff("Ollama sent embeddings Kairo cannot read.")
        return [[float(number) for number in vector] for vector in vectors]


class OffEmbedder:
    """No embeddings at all (KAIRO_EMBEDDINGS=off, set by the tests): memory searches by words."""

    name = "off"

    def embed(self, texts: list[str], purpose: str) -> list[list[float]]:
        raise EmbeddingsOff("Search by meaning is turned off (KAIRO_EMBEDDINGS=off), so memory searches by words.")


class FakeEmbedder:
    """For tests: each text becomes counts of a few topic words, so "salary" and "money" point the same way."""

    TOPICS = (("money", "salary", "paid", "rupees", "bank", "budget"), ("dentist", "doctor", "health", "tooth"),
              ("cricket", "match", "sport", "game"), ("college", "notes", "dbms", "study", "exam"))

    def __init__(self, name: str = "fake-embed") -> None:
        self.name = name
        self.calls: list[tuple[list[str], str]] = []

    def embed(self, texts: list[str], purpose: str) -> list[list[float]]:
        self.calls.append((list(texts), purpose))
        return [[float(sum(word in text.lower() for word in topic)) + 0.01 for topic in self.TOPICS] for text in texts]


def similarity(first: list[float], second: list[float]) -> float:
    """Cosine similarity: how much two vectors point the same way (1.0 = same meaning, about 0 = unrelated)."""
    if len(first) != len(second):
        return 0.0
    dot = sum(a * b for a, b in zip(first, second, strict=True))
    size = math.sqrt(sum(a * a for a in first)) * math.sqrt(sum(b * b for b in second))
    return dot / size if size else 0.0
