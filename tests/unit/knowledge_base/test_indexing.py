"""Passages, their hashes, the words of a question and background vectors."""

from __future__ import annotations

from contextlib import contextmanager

import pytest

from core.application.knowledge_base.chunking import card_passages
from core.application.knowledge_base.provider_renewal import renew_embedding_checks
from core.application.knowledge_base.semantic import index_pending
from core.application.knowledge_base.words import is_stop_word, query_words
from core.application.management.errors import ServiceError
from core.application.settings.embedding_repository import EMBEDDING_DIMENSIONS


def _hashes(description: str, **more) -> list[str]:
    content = {"title": "Trip", "description": description, **more}
    return [row["embedding_input_hash"] for row in card_passages(content, "trip")]


def test_price_edit_reuses_vectors() -> None:
    text = "# Program\n\nRome and Florence.\n\n# Price\n\n{} EUR"
    before, after = _hashes(text.format(500)), _hashes(text.format(550))
    assert before[0] == after[0] and before[1] != after[1]
    # Labels are searched by words only, so changing them costs no vectors either.
    assert _hashes(text.format(500), tags=["Italy"], categories=["Trips"]) == before


def test_small_words_and_codes() -> None:
    assert query_words("Ar galima su šunimi? AR QZ-7731, A/12") == [
        "ar",
        "galima",
        "su",
        "šunimi",
        "qz-7731",
        "a/12",
    ]
    assert is_stop_word("lt", "ar") and is_stop_word("lt", "o")
    assert not is_stop_word("lt", "šunimi")
    assert not is_stop_word("en", "ar")


class _Queue:
    def __init__(self) -> None:
        self.waiting = {
            account: [
                {
                    "card_id": account,
                    "ordinal": 0,
                    "title": "Pets",
                    "heading": "",
                    "body": f"text of {account}",
                    "embedding_input_hash": "h",
                }
            ]
            for account in ("one", "two", "off")
        }
        self.stored: list[str] = []
        self.postponed: list[str] = []
        self.open = False

    @contextmanager
    def session(self):
        self.open = True
        yield self
        self.open = False

    def accounts_to_index(self):
        return list(self.waiting)

    def claim_passages(self, account_id, *, limit, seconds):
        return self.waiting.pop(account_id)

    def store_vectors(self, vectors):
        self.stored += [vector[0] for vector in vectors]
        return len(vectors)

    def postpone_passages(self, passages, *, max_seconds):
        self.postponed += [passage["card_id"] for passage in passages]


def test_vectors_are_computed_outside_a_transaction_and_failures_wait() -> None:
    queue, sent = _Queue(), []

    def embedder(account_id):
        def embed(texts):
            assert not queue.open
            sent.extend(texts)
            if account_id == "two":
                raise TimeoutError
            return [[0.0] * EMBEDDING_DIMENSIONS for _ in texts]

        return None if account_id == "off" else embed

    assert index_pending(queue.session, embedder) == 1
    assert (queue.stored, queue.postponed) == (["one"], ["two"])
    assert sent == ["Pets\ntext of one", "Pets\ntext of two"]
    assert list(queue.waiting) == ["off"]


def test_a_vector_of_another_size_is_not_stored() -> None:
    queue = _Queue()
    assert index_pending(queue.session, lambda _account: lambda texts: [[1.0]] * len(texts)) == 0
    assert queue.stored == []


class _Providers:
    def __init__(self, *rows) -> None:
        self.rows = rows
        self.conn = self

    @contextmanager
    def cursor(self):
        yield self

    def execute(self, *_args):
        return None

    def fetchall(self):
        return self.rows


@pytest.mark.parametrize(
    "status, answers, checked", [("passed", True, 1), ("passed", False, 0), ("failed", False, 1)]
)
def test_a_provider_check_is_renewed_only_when_the_provider_answers(
    status, answers, checked
) -> None:
    calls: list[tuple] = []

    def embed(_texts):
        if not answers:
            raise TimeoutError

    def reverify(provider_id, scope):
        calls.append((provider_id, scope.account_id))
        return {"verification_status": "passed"}

    account = "00000000-0000-0000-0000-000000000002"
    store = _Providers((account, "p1", status))
    embedder = (lambda _account: embed) if status == "passed" else (lambda _account: None)
    assert renew_embedding_checks(lambda: store, embedder, reverify) == checked
    assert calls == [("p1", account)] * checked


def test_one_refused_renewal_does_not_stop_the_others() -> None:
    account = "00000000-0000-0000-0000-000000000002"
    store = _Providers((account, "busy", "failed"), (account, "p2", "failed"))

    def reverify(provider_id, _scope):
        if provider_id == "busy":
            raise ServiceError("too often", status_code=429)
        return {"verification_status": "passed"}

    assert renew_embedding_checks(lambda: store, lambda _account: None, reverify) == 1
