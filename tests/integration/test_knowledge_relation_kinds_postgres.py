"""Kinds of links, links followed from card to card, and the upgrade, on real PostgreSQL."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from core.application.knowledge_base import publication
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.draft_saving import save_draft
from core.application.knowledge_base.drafts import get_draft
from core.application.knowledge_base.following import link_targets
from core.application.knowledge_base.proposal_review import decide_kind
from core.application.knowledge_base.queries import get_card, list_records
from core.application.knowledge_base.relation_kinds import (
    create_kind,
    delete_kind,
    list_kinds,
    update_kind,
)
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.types import create_type
from core.application.management.errors import ServiceConflictError, ServiceValidationError
from core.infrastructure.db import knowledge_graph_store, psycopg_runtime
from tests.integration._knowledge_world import knowledge_database
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, OTHER_ACCOUNT, person

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
STRANGER = person("anna", account=OTHER_ACCOUNT)
OFF = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture(autouse=True)
def _clean(database):
    yield
    database.query("DELETE FROM knowledge_bases")
    database.query("DELETE FROM knowledge_relation_kinds")


def _base(database, name: str = "Shop", audience: str = "all_employees") -> str:
    return create_base(database.session, ADMIN, {"name": name, "audience": audience})["id"]


def _kind(database, name: str, **more) -> str:
    raw = {"name": name, "meaning": "What goes with it", **more}
    return create_kind(database.session, ADMIN, raw)["kind"]


def _card(database, base: str, title: str, *links: tuple[str, str], **more) -> str:
    relations = [{"kind": kind, "card_id": card_id} for kind, card_id in links]
    card = {"title": title, "description": "Text", "relations": relations, **more}
    done = publication.publish_cards(database.session, ADMIN, base, [card])
    return done.cards[0]["card_id"]


def _sync_graph(database) -> None:
    conn = psycopg_runtime.connect(database.dsn)
    try:
        with conn:
            knowledge_graph_store.sync_account(conn, ACCOUNT)
    finally:
        conn.close()


def _titles(database, base: str, card_id: str, *kinds: str, hops=1, who=VIEWER, **more):
    linked = {"card_id": card_id, "kinds": list(kinds), "hops": hops}
    page = list_records(database.session, who, base, linked_to=linked, **more)
    return [card["title"] for card in page["cards"]]


def test_a_kind_from_its_creation_to_its_end(database) -> None:
    kind = _kind(database, "Usually fixed with", reverse_name="Fixes")
    base = _base(database)
    screw = _card(database, base, "Screw")
    board = _card(database, base, "Oak board", ("usually fixed with", screw))
    assert get_card(database.session, VIEWER, base, screw)["relations"][0]["relation"] == "Fixes"
    update_kind(database.session, ADMIN, kind, {"revision": 1, "name": "Goes with"})
    view = get_card(database.session, VIEWER, base, board)
    assert view["relations"][0]["relation"] == "Goes with"
    assert view["relation_kinds"][0]["meaning"] == "What goes with it"
    [own] = [item for item in list_kinds(database.session, ADMIN)["kinds"] if not item["built_in"]]
    assert own["link_count"] == 1
    assert "Goes with" not in repr(list_kinds(database.session, STRANGER))
    with pytest.raises(ServiceConflictError):
        delete_kind(database.session, ADMIN, kind)
    # A draft that nobody published counts too.
    unused = _kind(database, "Glued with")
    raw = [{"title": "Pine", "relations": [{"kind": unused, "card_id": screw}]}]
    save_draft(database.session, OPERATOR, base, raw)
    with pytest.raises(ServiceConflictError):
        delete_kind(database.session, ADMIN, unused)
    delete_kind(database.session, ADMIN, _kind(database, "Never used"))


@pytest.mark.parametrize("instead", ["", "Offered with"])
def test_a_proposed_kind_is_decided_before_publication(database, instead) -> None:
    base = _base(database)
    known = _kind(database, "Offered with")
    cards = [
        {"title": "Pensioners", "description": "Text", "card_key": "group"},
        {
            "title": "Promenade",
            "description": "Text",
            "relations": [{"kind": "Suits", "card_key": "group"}],
        },
    ]
    proposal = {"name": "Suits", "reverse_name": "Good choices", "meaning": "Offer it first"}
    draft = save_draft(
        database.session, OPERATOR, base, cards, proposals={"relation_kinds": [proposal]}
    )
    [proposed] = draft.proposals["relation_kinds"]
    with pytest.raises(ServiceValidationError):
        publication.publish(database.session, ADMIN, base, draft.draft_id, 1)
    decided = decide_kind(
        database.session, ADMIN, base, draft.draft_id, proposed["kind"], replace_with=instead
    )
    assert get_draft(database.session, ADMIN, base, draft.draft_id)["proposals"] == {
        "relation_kinds": [],
        "types": [],
    }
    publication.publish(database.session, ADMIN, base, draft.draft_id, decided["revision"])
    assert database.query("SELECT kind FROM knowledge_relations") == [
        (known if instead else proposed["kind"],)
    ]
    names = {kind["name"] for kind in list_kinds(database.session, VIEWER)["kinds"]}
    assert ("Suits" in names) is not bool(instead)


def test_only_cards_of_the_right_type_are_offered(database) -> None:
    base, away = _base(database), _base(database, "Screws")
    closed = _base(database, "Costs", "administrators")
    screw = create_type(database.session, ADMIN, away, {"name": "Screw"})["id"]
    hidden = create_type(database.session, ADMIN, closed, {"name": "Margin"})["id"]
    kind = _kind(database, "Usually fixed with", to_types=[screw, hidden])
    fits = _card(database, away, "Screw 4x40", entity_type="Screw")
    _card(database, base, "Screwdriver")
    _card(database, closed, "Screw margin", entity_type="Margin")
    offered = link_targets(database.session, OPERATOR, base, kind, "screw")["cards"]
    assert [card["card_id"] for card in offered] == [fits]
    offered = link_targets(database.session, OPERATOR, base, "related", "SCREW")["cards"]
    assert [card["title"] for card in offered] == ["Screwdriver", "Screw 4x40"]
    # What a person types is text, not a pattern.
    assert link_targets(database.session, OPERATOR, base, "related", "%")["cards"] == []
    with pytest.raises(ServiceValidationError) as refused:
        _card(database, base, "Oak board", (kind, _card(database, base, "Glue")))
    assert refused.value.payload["errors"][0]["code"] == "wrong_type"


def _supply(database) -> tuple[str, dict[str, str]]:
    supplied, made = _kind(database, "Supplied by"), _kind(database, "Made for")
    base, closed = _base(database), _base(database, "Costs", "administrators")
    ids = {name: _card(database, base, name) for name in ("supplier", "beginners", "ladder")}
    ids["paint"] = _card(
        database, base, "paint", (supplied, ids["supplier"]), (made, ids["beginners"])
    )
    ids["brush"] = _card(database, base, "brush", (supplied, ids["supplier"]))
    ids["roller"] = _card(database, base, "roller", (made, ids["beginners"]))
    ids["secret"] = _card(
        database, closed, "secret", ("related", ids["paint"]), ("related", ids["ladder"])
    )
    return base, ids


def test_the_graph_and_the_tables_lead_to_the_same_cards(database) -> None:
    base, ids = _supply(database)

    def answers() -> list[list[str]]:
        return [
            _titles(database, base, ids["supplier"]),
            _titles(database, base, ids["paint"], "Supplied by", hops=2),
            _titles(database, base, ids["paint"], hops=2),
            _titles(database, base, ids["paint"], hops=2, who=ADMIN),
            _titles(database, base, ids["supplier"], "Supplied by", "Made for", hops=2),
        ]

    everyone = list(ids.values())
    with database.session() as storage:
        assert knowledge_graph_store.links(storage.cur, ACCOUNT, everyone) is None
        by_table = storage.table_links(ACCOUNT, everyone)
    from_tables = answers()
    assert from_tables == [
        ["brush", "paint"],
        ["brush"],
        ["brush", "roller"],
        ["brush", "ladder", "roller"],
        ["beginners"],
    ]
    _sync_graph(database)
    with database.session() as storage:
        assert knowledge_graph_store.links(storage.cur, ACCOUNT, everyone) == by_table
        assert len(by_table) == 6
    assert answers() == from_tables
    # A list is exact at once: a graph older than the last publication is not asked.
    _card(database, base, "varnish", ("Supplied by", ids["supplier"]))
    with database.session() as storage:
        assert knowledge_graph_store.links(storage.cur, ACCOUNT, everyone) is None
    assert _titles(database, base, ids["supplier"]) == ["brush", "paint", "varnish"]
    # A publication without a new link brings the graph up to date again.
    _sync_graph(database)
    _card(database, base, "nothing linked")
    _sync_graph(database)
    with database.session() as storage:
        assert knowledge_graph_store.links(storage.cur, ACCOUNT, everyone) is not None


def test_a_closed_card_is_neither_a_way_nor_a_start(database) -> None:
    base, ids = _supply(database)
    _sync_graph(database)
    assert "ladder" not in _titles(database, base, ids["paint"], hops=2, who=OPERATOR)
    refusals = []
    for card_id in (ids["secret"], "00000000-0000-4000-8000-000000000000"):
        with pytest.raises(ServiceValidationError) as refused:
            _titles(database, base, card_id)
        refusals.append(refused.value.payload)
    assert refusals[0] == refusals[1]


def test_the_list_by_a_link_is_complete_paged_and_combined(database) -> None:
    kind, base = _kind(database, "Supplied by"), _base(database)
    fields = [{"label": "Price", "kind": "number", "filter": True}]
    create_type(database.session, ADMIN, base, {"name": "Paint", "fields": fields})
    supplier = _card(database, base, "Supplier")
    cards = [
        {
            "title": f"Paint {number:02}",
            "description": "Text",
            "entity_type": "Paint",
            "tags": ["matt"] if number % 2 else [],
            "categories": ["Metal"],
            "fields": {"price": number},
            "relations": [{"kind": kind, "card_id": supplier}] if number < 24 else [],
        }
        for number in range(30)
    ]
    publication.publish_cards(database.session, ADMIN, base, cards)
    _card(database, base, "Contract", (kind, supplier))
    linked = {"card_id": supplier}
    seen, cursor, totals = [], None, set()
    while True:
        page = list_records(
            database.session, VIEWER, base, linked_to=linked, limit=10, cursor=cursor
        )
        seen += [card["title"] for card in page["cards"]]
        totals.add(page["total"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == ["Contract", *(f"Paint {number:02}" for number in range(24))]
    assert totals == {25}
    fields_wanted = {"price": "10..25"}
    filters = {
        "entity_type": "Paint",
        "category": "Metal",
        "tag": ["matt"],
        "fields": fields_wanted,
    }
    found = _titles(database, base, supplier, filters=filters)
    assert found == [f"Paint {number}" for number in range(11, 24, 2)]
    # The cursor of one list does not continue another.
    first = list_records(database.session, VIEWER, base, linked_to=linked, limit=10)
    with pytest.raises(Exception, match=r"(?i)cursor|list"):
        list_records(database.session, VIEWER, base, limit=10, cursor=first["next_cursor"])
    answer = search(
        database.session,
        VIEWER,
        "text",
        embed=OFF,
        base_ids=[base],
        filters={"fields": {"price": "20..29"}, "entity_type": "Paint"},
        linked_to=linked,
        limit=20,
    )
    assert {hit["title"] for hit in answer["results"]} == {f"Paint {n}" for n in range(20, 24)}


@pytest.mark.parametrize(
    ("kind", "words", "target"),
    [
        ("Supplied by", "gate enamel", "Marlwick Coatings"),
        ("Usually fixed with", "oak board", "Screw 4x40"),
        ("Suits", "tour for a quiet week", "Promenade walk"),
    ],
)
def test_card_linked_from_best_hits(database, kind: str, words: str, target: str) -> None:
    base = _base(database, words)
    _kind(database, kind)
    linked = _card(database, base, target)
    cards = [
        {
            "title": f"{words} {number}",
            "description": words,
            "relations": [{"kind": kind, "card_id": linked}],
        }
        for number in range(40)
    ]
    publication.publish_cards(database.session, ADMIN, base, cards)
    for _graph in (False, True):
        hits = search(database.session, VIEWER, words, embed=OFF)["results"]
        titles = [hit["title"] for hit in hits]
        assert target in titles[:5] and titles[0].startswith(words)
        _sync_graph(database)


def test_the_upgrade_keeps_links_and_makes_the_same_table(database) -> None:
    """The state before the upgrade, then the migration, twice."""
    base = _base(database)
    screw = _card(database, base, "Screw")
    for kind in ("related", "applies_to", "part_of", "contradicts"):
        _card(database, base, kind, (kind, screw))
    read = "SELECT source_card_id, target_card_id, kind, author FROM knowledge_relations ORDER BY 1"
    before = database.query(read)
    shape = (
        "SELECT column_name, data_type, is_nullable, column_default "
        "FROM information_schema.columns WHERE table_name = 'knowledge_relation_kinds' "
        "ORDER BY ordinal_position"
    )
    checks = (
        "SELECT c.relname, k.conname, pg_get_constraintdef(k.oid) FROM pg_constraint k "
        "JOIN pg_class c ON c.oid = k.conrelid "
        "WHERE c.relname IN ('knowledge_relation_kinds', 'knowledge_relations') ORDER BY 1, 2"
    )
    indexes = "SELECT indexdef FROM pg_indexes WHERE tablename = 'knowledge_relation_kinds'"
    schema = [sorted(database.query(query), key=repr) for query in (shape, checks, indexes)]
    database.query("DROP TABLE knowledge_relation_kinds")
    database.query("ALTER TABLE knowledge_relations DROP CONSTRAINT knowledge_relations_kind_check")
    database.query(
        "ALTER TABLE knowledge_relations ADD CONSTRAINT knowledge_relations_kind_check "
        "CHECK (kind = ANY (ARRAY['applies_to', 'part_of', 'contradicts', 'related']))"
    )
    migration = ROOT / "db/migrations/20261222180000_knowledge_relation_kinds.sql"
    for _ in range(2):
        with psycopg.connect(database.dsn) as conn:
            conn.execute(migration.read_text(encoding="utf-8"))
    assert [sorted(database.query(query), key=repr) for query in (shape, checks, indexes)] == schema
    assert database.query(read) == before and len(before) == 4
    _card(database, base, "Oak board", (_kind(database, "Usually fixed with"), screw))
