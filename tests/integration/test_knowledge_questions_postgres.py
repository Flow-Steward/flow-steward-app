"""The sample questions against real PostgreSQL. Vectors come from a stand-in, so the
figures guard the ranking; they are not a measure of OpenAI's embeddings."""

from __future__ import annotations

from contextlib import contextmanager

import pytest

from core.application.knowledge_base import publication
from core.application.knowledge_base import search as search_module
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState, index_pending
from core.application.knowledge_base.types import create_type
from tests.integration._knowledge_world import knowledge_database
from tests.knowledge_questions.evaluation import Result, load, measure, report, sheet
from tests.unit.knowledge_base.knowledge_world import person
from tests.unit.knowledge_base.stand_in_embeddings import embed as stand_in

pytestmark = pytest.mark.integration

ADMIN, VIEWER = person("anna"), person("vera")
QUESTIONS = load()


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


def _part(ask, questions, lifted: bool) -> Result:
    """The same questions with and without the place given to a card many results lead to."""
    with pytest.MonkeyPatch.context() as patch:
        if not lifted:
            patch.setattr(search_module, "LIFTED", 0)
        return measure(ask, questions)


@pytest.fixture(scope="module")
def measured(database) -> dict[str, Result]:
    """Every question by words, by meaning, and by both, as a reader asks it."""
    raw = {"name": QUESTIONS.name, "language": QUESTIONS.language, "audience": "all_employees"}
    base = create_base(database.session, ADMIN, raw)["id"]
    for name in sorted({card["entity_type"] for card in QUESTIONS.cards if "entity_type" in card}):
        create_type(database.session, ADMIN, base, {"name": name, "fields": []})
    publication.publish_cards(database.session, ADMIN, base, QUESTIONS.cards)
    index_pending(database.session, lambda _account: stand_in)

    @contextmanager
    def without_words():
        with database.session() as storage:
            storage.search_words = lambda **_kwargs: []
            yield storage

    def off(_account: str, _text: str) -> QueryVector:
        return QueryVector(SemanticState.OFF)

    def on(_account: str, text: str) -> QueryVector:
        return QueryVector(SemanticState.ON, tuple(stand_in([text])[0]))

    def ask(session, embed):
        return lambda text: [
            hit["card_key"] for hit in search(session, VIEWER, text, embed=embed)["results"]
        ]

    questions = QUESTIONS.questions
    results = {
        f"both, {'tuned' if tuning else 'held out'}, {'with' if lifted else 'without'} links": _part(
            ask(database.session, on), [q for q in questions if q.tuning is tuning], lifted
        )
        for tuning in (True, False)
        for lifted in (True, False)
    }
    results |= {
        "words": measure(ask(database.session, off), QUESTIONS.questions),
        "meaning (stand-in)": measure(ask(without_words, on), QUESTIONS.questions),
        "both (stand-in)": measure(ask(database.session, on), QUESTIONS.questions),
    }
    for name, result in results.items():
        print(report(name, result))
    return results


def test_the_sample_is_balanced_and_says_that_it_is_a_sample() -> None:
    questions = QUESTIONS.questions
    assert QUESTIONS.sample
    assert len(questions) == 30
    assert sum(question.action == "not_found" for question in questions) >= 5
    assert {question.tuning for question in questions} == {True, False}
    assert any(question.action == "ask" for question in questions)
    assert sheet(questions).count("\n") == len(questions) + 1


def test_words_alone_answer_what_shares_words_with_a_card(measured) -> None:
    by_words = sum(1 for item in QUESTIONS.questions if item.expect and item.needs != "meaning")
    assert measured["words"].hit >= by_words, measured["words"].failures
    assert measured["words"].honest == measured["words"].unanswerable, measured["words"].failures


def test_both_together_are_not_worse_than_words(measured) -> None:
    assert measured["both (stand-in)"].hit >= measured["words"].hit


@pytest.mark.parametrize("part", ["tuned", "held out"])
def test_links_make_no_earlier_answer_worse(measured, part: str) -> None:
    before, after = (measured[f"both, {part}, {way} links"] for way in ("without", "with"))
    assert after.hit >= before.hit, after.failures
    assert after.honest >= before.honest, after.failures
