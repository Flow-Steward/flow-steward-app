"""Requests to the embedding provider: one place for every index and every question."""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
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


@lru_cache(maxsize=256)
def cached_openai_embedding(
    api_key: str, model: str, query: str, **client_options: Any
) -> tuple[float, ...]:
    return tuple(openai_embeddings(api_key, model, [query], **client_options)[0])
