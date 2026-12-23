"""A system description on real PostgreSQL: import, search, filters, marks and export."""

from __future__ import annotations

import base64

import pytest

from core.application.knowledge_base import publication
from core.application.knowledge_base.bases import create_base, list_bases
from core.application.knowledge_base.export import export_base
from core.application.knowledge_base.queries import describe_base, get_card, list_records
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.system_import import import_system
from tests.integration._knowledge_world import knowledge_database
from tests.unit.knowledge_base.knowledge_world import person
from tests.unit.knowledge_base.system_example import CUSTOMER, RELATION, changed, example

pytestmark = pytest.mark.integration

ADMIN, VIEWER = person("anna"), person("vera")
ASSISTANT = ADMIN.model_copy(
    update={"auth_source": "pat", "token_scopes": frozenset({"knowledge.read"})}
)


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture
def base(database):
    raw = {"name": "The shop", "audience": "all_employees", "kind": "system"}
    yield create_base(database.session, ADMIN, raw)["id"]
    database.query("DELETE FROM knowledge_bases")


def _publish(database, base: str, files: dict[str, str]) -> dict[str, str]:
    made = import_system(database.session, ADMIN, base, files=files, save=True)
    publication.publish(database.session, ADMIN, base, made["draft_id"], 1)
    return {card["card_key"]: card["change"] for card in made["cards"]}


def _keys(database, base: str, who=VIEWER, **filters) -> set[str]:
    rows = list_records(database.session, who, base, filters=filters)["cards"]
    return {row["card_key"] for row in rows}


def _found(database, base: str, question: str) -> set[str]:
    off = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731
    answer = search(database.session, VIEWER, question, embed=off, base_ids=[base])
    return {item["title"] for item in answer["results"]}


def test_a_description_lives_in_the_database(database, base: str) -> None:
    files = example()
    assert set(_publish(database, base, files).values()) == {"new"}

    view = describe_base(database.session, VIEWER, base)["system"]
    system = get_card(database.session, VIEWER, base, view["card_id"])
    assert view["manifest"] == system["standard"]["manifest"]
    [listed] = list_bases(database.session, VIEWER)
    assert listed["system_card"] == {"card_id": view["card_id"], "card_key": system["card_key"]}
    assert view["manifest"]["system"] == "system.quillmere-shop"
    assert _keys(database, base, entity_type="entity") == {"entity.order", "entity.customer"}
    assert _keys(database, base, entity_type="Measure or rule") == {"rule.weekly-sales"}

    # Only the values of the card say this, not its text.
    assert "Customer" in _found(database, base, "blocked")

    _name, _media, archive = export_base(database.session, VIEWER, base, "folder")
    sent = base64.b64encode(archive).decode()
    again = import_system(database.session, ADMIN, base, archive=sent)
    assert {card["change"] for card in again["cards"]} == {"unchanged"}


def test_a_missing_card_is_marked_searched_by_nobody_and_comes_back(database, base: str) -> None:
    files = example()
    _publish(database, base, files)
    fewer = {name: text for name, text in files.items() if name != RELATION}
    changes = _publish(database, base, fewer)
    assert changes["relation.order-customer"] == "absent"

    assert _keys(database, base, review="absent") == {"relation.order-customer"}
    assert "relation.order-customer" in _keys(database, base)
    assert "relation.order-customer" not in _keys(database, base, who=ASSISTANT)
    title = next(
        line.removeprefix("title: ")
        for line in files[RELATION].splitlines()
        if line.startswith("title: ")
    )
    assert title not in _found(database, base, title)

    [own] = publication.publish_cards(
        database.session,
        ADMIN,
        base,
        [
            {
                "card_key": "guide",
                "title": "Guide",
                "description": "Text",
                "relations": [{"kind": "related", "card_key": "relation.order-customer"}],
            }
        ],
    ).cards
    for who, titles in ((ADMIN, [title]), (ASSISTANT, [])):
        links = get_card(database.session, who, base, own["card_id"])["relations"]
        assert [link["title"] for link in links] == titles

    renamed = changed(files, CUSTOMER, "title: Customer\n", "title: Buyer\n")
    changes = _publish(database, base, renamed)
    assert changes["relation.order-customer"] == "changed"
    assert changes["entity.customer"] == "changed"
    assert _keys(database, base, review="absent") == set()
    assert title in _found(database, base, title)
    assert len(_keys(database, base)) == len(files)
