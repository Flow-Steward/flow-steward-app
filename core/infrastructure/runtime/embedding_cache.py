"""Requests to the embedding provider: one place for every index and every question."""

from __future__ import annotations

from array import array
from collections import OrderedDict
from collections.abc import Sequence
from hashlib import sha256
from threading import Lock
from typing import Any

PROBE_TIMEOUT_SECONDS = 20.0


def openai_embeddings(
    api_key: str, model: str, texts: Sequence[str], **client_options: Any
) -> list[list[float]]:
    """The vectors of the texts, in order. ``client_options`` bound the wait and retries."""
    import openai

    client = openai.OpenAI(api_key=api_key, **client_options)
    response = client.embeddings.create(input=list(texts), model=model)
    return [[float(value) for value in item.embedding] for item in response.data]


def probe_openai_embedding(api_key: str, model: str) -> int:
    """Embed one fixed word with this key, uncached, and return the vector size."""
    return len(
        openai_embeddings(api_key, model, ["test"], timeout=PROBE_TIMEOUT_SECONDS, max_retries=0)[0]
    )


class QuestionVectors:
    """The vectors of the last questions, so that a repeated one is not sent again. A
    question is remembered by its hash only, never by its text."""

    def __init__(self, size: int = 1024) -> None:
        self._size = size
        self._vectors: OrderedDict[bytes, array[float]] = OrderedDict()
        self._lock = Lock()

    @staticmethod
    def _name(api_key: str, model: str, query: str) -> bytes:
        return sha256("\0".join((api_key, model, query)).encode("utf-8")).digest()

    def known(self, api_key: str, model: str, query: str) -> tuple[float, ...] | None:
        name = self._name(api_key, model, query)
        with self._lock:
            vector = self._vectors.get(name)
            if vector is None:
                return None
            self._vectors.move_to_end(name)
            return tuple(vector)

    def ask(self, api_key: str, model: str, query: str, **client_options: Any) -> tuple[float, ...]:
        vector = array("d", openai_embeddings(api_key, model, [query], **client_options)[0])
        with self._lock:
            self._vectors[self._name(api_key, model, query)] = vector
            while len(self._vectors) > self._size:
                self._vectors.popitem(last=False)
        return tuple(vector)


question_vectors = QuestionVectors()


def cached_openai_embedding(
    api_key: str, model: str, query: str, **client_options: Any
) -> tuple[float, ...]:
    known = question_vectors.known(api_key, model, query)
    return question_vectors.ask(api_key, model, query, **client_options) if known is None else known
