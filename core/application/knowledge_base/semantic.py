"""Search by meaning: the provider, the question's vector and background indexing.

Only the text of published revisions is sent to the provider, never a draft
(ADR 0086 §10). Without a provider everything else works, and the answer says so.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from core.application.knowledge_base.chunking import embedding_input
from core.application.knowledge_base.storage import StorageSession
from core.application.settings.embedding_repository import (
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL,
)

logger = logging.getLogger(__name__)

INDEX_BATCH = 64
#: How long a claimed passage is left alone before another worker may take it.
CLAIM_SECONDS = 120
MAX_RETRY_SECONDS = 3600
#: A person waits for the answer to a question, so that request gives up early.
QUERY_TIMEOUT_SECONDS = 8.0
INDEX_TIMEOUT_SECONDS = 60.0

#: ``(texts) -> vectors`` for one account.
Embed = Callable[[Sequence[str]], Sequence[Sequence[float]]]


class SemanticState(StrEnum):
    ON = "on"
    #: No provider is chosen in Settings.
    OFF = "off"
    #: A provider is chosen, but the request to it failed.
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class QueryVector:
    state: SemanticState
    vector: tuple[float, ...] | None = None


def _checked(vectors: Sequence[Sequence[float]], expected: int) -> list[tuple[float, ...]]:
    result = [tuple(vector) for vector in vectors]
    if len(result) != expected or any(len(vector) != EMBEDDING_DIMENSIONS for vector in result):
        raise ValueError("the embedding provider returned vectors of an unexpected size")
    return result


class SemanticIndex:
    """The account's embedding provider, as chosen in Settings."""

    def __init__(self, get_logger: Callable[[], Any]) -> None:
        self._get_logger = get_logger

    def _key(self, account_id: str) -> str | None:
        from core.application.settings.embedding_credentials import (
            resolve_embedding_openai_api_key,
        )

        bl = self._get_logger()
        if bl is None:
            return None
        return resolve_embedding_openai_api_key(account_id=account_id, conn=bl.conn)

    def query(
        self, account_id: str, text: str, may_ask: Callable[[], bool] | None = None
    ) -> QueryVector:
        """The question's vector. A repeated question is not sent again, and ``may_ask``
        decides about a new one."""
        key = self._key(account_id)
        if not key:
            return QueryVector(self.state(account_id))
        from core.infrastructure.runtime.embedding_cache import question_vectors

        try:
            vector = question_vectors.known(key, EMBEDDING_MODEL, text)
            if vector is None and may_ask is not None and not may_ask():
                return QueryVector(SemanticState.UNAVAILABLE)
            if vector is None:
                vector = question_vectors.ask(
                    key, EMBEDDING_MODEL, text, timeout=QUERY_TIMEOUT_SECONDS, max_retries=1
                )
            return QueryVector(SemanticState.ON, _checked([vector], 1)[0])
        except Exception as exc:
            # The provider's message may quote the question, so only its kind is logged.
            logger.warning("Knowledge search by meaning is unavailable: %s", type(exc).__name__)
            return QueryVector(SemanticState.UNAVAILABLE)

    def embedder(self, account_id: str) -> Embed | None:
        key = self._key(account_id)
        if not key:
            return None
        from core.infrastructure.runtime.embedding_cache import openai_embeddings

        return lambda texts: openai_embeddings(
            key, EMBEDDING_MODEL, texts, timeout=INDEX_TIMEOUT_SECONDS, max_retries=1
        )

    def state(self, account_id: str) -> SemanticState:
        """Off when nothing is chosen; unavailable when the choice cannot be used, for
        example because the provider's check has expired."""
        if self._key(account_id):
            return SemanticState.ON
        from core.application.settings.embedding_repository import get_embedding_provider

        bl = self._get_logger()
        chosen = bl is not None and get_embedding_provider(account_id=account_id, conn=bl.conn)
        return SemanticState.UNAVAILABLE if chosen else SemanticState.OFF


def index_pending(
    session: StorageSession, embedder: Callable[[str], Embed | None], *, limit: int = INDEX_BATCH
) -> int:
    """Compute the vectors of one batch of published passages; returns how many.

    The table is the queue. A claim and its result are separate short transactions, so
    no lock is held during the provider's request, and a vector is stored only while the
    passage still has the text it was computed from.
    """
    done = 0
    with session() as storage:
        accounts = storage.accounts_to_index()
    for account_id in accounts:
        embed = embedder(account_id)
        if embed is None:
            continue
        with session() as storage:
            passages = storage.claim_passages(account_id, limit=limit, seconds=CLAIM_SECONDS)
        if not passages:
            continue
        texts = [embedding_input(p["title"], p["heading"], p["body"]) for p in passages]
        try:
            vectors = _checked(embed(texts), len(texts))
        except Exception as exc:
            logger.warning("Knowledge indexing failed, will retry: %s", type(exc).__name__)
            with session() as storage:
                storage.postpone_passages(passages, max_seconds=MAX_RETRY_SECONDS)
            continue
        with session() as storage:
            done += storage.store_vectors(
                [
                    (
                        passage["card_id"],
                        passage["ordinal"],
                        passage["embedding_input_hash"],
                        vector,
                    )
                    for passage, vector in zip(passages, vectors, strict=True)
                ]
            )
    return done


__all__ = [
    "INDEX_BATCH",
    "Embed",
    "QueryVector",
    "SemanticIndex",
    "SemanticState",
    "index_pending",
]
