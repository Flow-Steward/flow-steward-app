"""A large catalogue beside a few company rules, on real PostgreSQL (ADR 0086 §10).

The usual run is small and guards the answers and the way they are found. Set
KNOWLEDGE_SCALE_CARDS=100000 to measure: the times are printed and must stay below the
goal. The vectors are artificial, so no provider is asked.
"""

from __future__ import annotations

import json
import os
import statistics
import time

import pytest

from core.application.knowledge_base import imports, publication, queries, removal
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState, index_pending
from core.application.knowledge_base.types import create_type
from tests.integration._knowledge_catalogue import FIELDS, RULES, embed, goods, rule_cards
from tests.integration._knowledge_world import knowledge_database
from tests.unit.knowledge_base.knowledge_world import person

pytestmark = pytest.mark.integration

ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
CARDS = int(os.environ.get("KNOWLEDGE_SCALE_CARDS", "600"))
#: Seconds, without the answer of the provider.
GOAL = 1.0


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture(scope="module")
def shop(database) -> dict[str, str]:
    raw = {"language": "en", "audience": "all_employees"}
    rules = create_base(database.session, ADMIN, {**raw, "name": "House rules"})["id"]
    publication.publish_cards(database.session, ADMIN, rules, rule_cards())
    catalogue = create_base(database.session, ADMIN, {**raw, "name": "Goods", "kind": "catalogue"})[
        "id"
    ]
    create_type(database.session, ADMIN, catalogue, {"name": "Product", "fields": FIELDS})
    lines = list(goods(CARDS))
    for start in range(0, CARDS, 10_000):
        part = [{"file": {"type": "Product"}}, *lines[start : start + 10_000]]
        file = imports.read_file("\n".join(map(json.dumps, part)).encode())
        draft = imports.prepare_batch(database.session, OPERATOR, catalogue, file)
        publication.publish(
            database.session, ADMIN, catalogue, draft["draft_id"], draft["revision"]
        )
    while index_pending(database.session, lambda _account: embed):
        pass
    database.query("ANALYZE")
    return {"rules": rules, "goods": catalogue}


def _ask(database, question: str, **more) -> list[dict]:
    vector = QueryVector(SemanticState.ON, tuple(embed([question])[0]))
    answer = search(database.session, VIEWER, question, embed=lambda *_asked: vector, **more)
    return answer["results"]


@pytest.mark.parametrize(("title", "question"), [(rule[0], rule[2]) for rule in RULES])
def test_the_catalogue_does_not_push_out_the_rules(database, shop, title, question) -> None:
    assert title in [hit["title"] for hit in _ask(database, question)[:5]]


def test_goods_are_found_by_words_codes_and_with_a_misspelling(database, shop) -> None:
    assert "Nordex wood screw" in _ask(database, "nordex wood screw")[0]["title"]
    [first, *_rest] = _ask(database, f"{CARDS // 2:07d}")
    assert first["title"].endswith(f" {CARDS // 2}")
    assert "mineral wool" in _ask(database, "minreal wool")[0]["title"]
    inside = _ask(database, "white paint", filters={"category": "Paints / Metal"})
    assert inside and all("metal paint" in hit["title"] for hit in inside)


def test_an_erased_word_is_not_kept(database, shop) -> None:
    card = {"card_key": "person", "title": "Zebrowskaja", "description": "Works on Mondays."}
    done = publication.publish_cards(database.session, ADMIN, shop["rules"], [card])
    count = "SELECT count(*) FROM knowledge_words WHERE base_id = %s AND word = %s"
    assert database.query(count, (shop["rules"], "zebrowskaja")) == [(1,)]
    removal.erase_card(database.session, ADMIN, shop["rules"], done.cards[0]["card_id"])
    assert database.query(count, (shop["rules"], "zebrowskaja")) == [(0,)]
    assert database.query(count, (shop["rules"], "delivery")) == [(1,)]


def test_the_description_of_a_base_is_limited_and_says_so(database, shop, monkeypatch) -> None:
    monkeypatch.setattr(queries, "MAX_CATEGORIES", 10)
    monkeypatch.setattr(queries, "MAX_TAGS", 3)
    view = queries.describe_base(database.session, VIEWER, shop["goods"])
    names = [row["name"] for row in view["categories"]]
    # The eight upper branches come before any of those below, each before its own.
    assert len(names) == 10 and sum(" / " not in name for name in names) == 8
    assert names == sorted(names) and view["more_categories"] == 18
    assert len(view["tags"]) == 3 and view["more_tags"] == 23
    found = queries.find_tags(database.session, VIEWER, shop["goods"], "maker  nor")
    assert found["tags"] and {row["name"] for row in found["tags"]} <= {
        "maker nordex",
        "maker normira",
        "maker nortek",
        "maker norlund",
    }


def test_the_times(database, shop, capsys) -> None:
    listed = {
        "list": {},
        "list by category": {"filters": {"category": "Paints"}},
        "list by tag": {"filters": {"tag": "sale"}},
        "list by price": {
            "filters": {"entity_type": "Product", "fields": {"price": "10..20"}},
            "sort": "-f.price",
        },
        "list by text": {"filters": {"text": "nordex metal"}},
    }
    actions = {
        name: lambda more=more: queries.list_records(
            database.session, VIEWER, shop["goods"], **more
        )
        for name, more in listed.items()
    }
    actions["base"] = lambda: queries.describe_base(database.session, VIEWER, shop["goods"])
    asked = [rule[2] for rule in RULES] + ["white metal paint for a gate", "0000123", "unicorns"]
    vectors = {
        question: QueryVector(SemanticState.ON, tuple(embed([question])[0])) for question in asked
    }
    for question, vector in vectors.items():
        actions[f"search: {question}"] = lambda q=question, v=vector: search(
            database.session, VIEWER, q, embed=lambda *_asked: v
        )
    took: dict[str, float] = {}
    for name, action in actions.items():
        times = []
        for _ in range(3):
            started = time.perf_counter()
            action()
            times.append(time.perf_counter() - started)
        took[name] = round(statistics.median(times), 3)
    [[size]] = database.query("SELECT pg_size_pretty(pg_database_size(current_database()))")
    with capsys.disabled():
        print(f"\n{CARDS} cards, {size}; seconds: {json.dumps(took, indent=1)}")
    assert max(took.values()) < GOAL, took
