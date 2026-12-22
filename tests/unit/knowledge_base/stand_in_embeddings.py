"""A stand-in for the embedding provider: texts about one subject point the same way.

It shows that vectors are stored, filtered and ranked correctly. It says nothing about
how well the real model understands a question.
"""

from __future__ import annotations

from collections.abc import Sequence

from core.application.settings.embedding_repository import EMBEDDING_DIMENSIONS

_SUBJECTS = (
    ("dog", "pet", "animal", "собак", "животн", "šun", "gyvūn"),
    ("price", "cost", "цен", "стоим", "kain"),
    ("refund", "cancel", "отмен", "возврат", "atšauk"),
)


def embed(texts: Sequence[str]) -> list[list[float]]:
    vectors = []
    for text in texts:
        vector = [0.0] * EMBEDDING_DIMENSIONS
        for index, stems in enumerate(_SUBJECTS):
            vector[index] = float(sum(stem in text.lower() for stem in stems))
        if not any(vector):
            vector[-1] = 1.0
        size = sum(value * value for value in vector) ** 0.5
        vectors.append([value / size for value in vector])
    return vectors
