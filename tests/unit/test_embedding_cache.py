"""A repeated question is not sent to the embedding provider again, and is not kept."""

from __future__ import annotations

from core.infrastructure.runtime import embedding_cache
from core.infrastructure.runtime.embedding_cache import QuestionVectors, cached_openai_embedding


def test_a_repeated_question_is_not_sent_again(monkeypatch) -> None:
    sent = []

    def embed(_key, _model, texts, **_options):
        sent.extend(texts)
        return [[0.5, float(len(texts[0]))] for _ in texts]

    monkeypatch.setattr(embedding_cache, "openai_embeddings", embed)
    monkeypatch.setattr(embedding_cache, "question_vectors", vectors := QuestionVectors(2))
    assert cached_openai_embedding("key", "model", "paint") == (0.5, 5.0)
    assert cached_openai_embedding("key", "model", "paint") == (0.5, 5.0)
    assert sent == ["paint"]
    # Another key or model never gets this answer.
    assert vectors.known("other", "model", "paint") is None
    assert vectors.known("key", "other", "paint") is None
    assert "paint" not in repr(vars(vectors))
    for question in ("oil", "glue"):
        cached_openai_embedding("key", "model", question)
    assert vectors.known("key", "model", "paint") is None and sent == ["paint", "oil", "glue"]
