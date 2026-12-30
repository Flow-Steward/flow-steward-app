"""Fields, filters and narrowed search on real PostgreSQL, and the upgrade that adds them."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest

from core.application.canonical_json import canonical_json_hash
from core.application.knowledge_base import draft_saving, drafts, feedback, publication, taxonomy
from core.application.knowledge_base.bases import create_base, get_base, list_bases, list_places
from core.application.knowledge_base.queries import (
    cards_about_workflow,
    describe_base,
    get_card,
    list_records,
    list_structures,
)
from core.application.knowledge_base.removal import archive_base
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState, index_pending
from core.application.knowledge_base.types import create_type, delete_type, update_type
from core.application.knowledge_base.workflow_access import save_settings
from core.application.management.errors import ServiceConflictError, ServiceValidationError
from tests.integration._knowledge_world import knowledge_database
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, person
from tests.unit.knowledge_base.stand_in_embeddings import embed as stand_in

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
OFF = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731
FENCE = "Paint for a fence"
PRODUCT = {
    "name": "Product",
    "fields": [
        {"label": "Price", "kind": "number"},
        {"label": "Colour", "kind": "choice", "options": ["Red", "Grey"]},
        {"label": "Uses", "kind": "choices", "options": ["Indoor", "Outdoor"]},
        {"label": "Matt", "kind": "yes_no"},
        {"label": "Since", "kind": "date"},
        {"label": "Maker", "kind": "text", "filter": True, "sort": True},
    ],
}


def meaning(_account: str, text: str) -> QueryVector:
    return QueryVector(SemanticState.ON, tuple(stand_in([text])[0]))


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture(autouse=True)
def _clean(database):
    yield
    database.query("DELETE FROM knowledge_bases")
    database.query("DELETE FROM knowledge_unanswered")


def _base(database, name: str = "Shop", **raw) -> str:
    raw = {"name": name, "audience": "all_employees", **raw}
    return create_base(database.session, ADMIN, raw)["id"]


def _publish(database, base: str, *cards: dict) -> list[str]:
    cards = [{"title": "Card", "description": "Text", **card} for card in cards]
    done = publication.publish_cards(database.session, ADMIN, base, cards)
    by_title = {
        get_card(database.session, ADMIN, base, card["card_id"])["title"]: card["card_id"]
        for card in done.cards
    }
    return [by_title[card["title"]] for card in cards]


def _products(database, base: str, **prices) -> dict[str, str]:
    create_type(database.session, ADMIN, base, PRODUCT)
    cards = [
        {"title": title, "entity_type": "Product", "fields": {"price": price} if price else {}}
        for title, price in prices.items()
    ]
    return dict(zip(prices, _publish(database, base, *cards), strict=True))


def _found(database, question: str, embed=OFF, **narrowing) -> set[str]:
    base_ids = narrowing.pop("base_ids", None)
    answer = search(
        database.session, VIEWER, question, embed=embed, base_ids=base_ids, filters=narrowing
    )
    return {hit["card_id"] for hit in answer["results"]}


def test_search_inside_type_and_category(database) -> None:
    base = _base(database)
    create_type(database.session, ADMIN, base, PRODUCT)
    create_type(database.session, ADMIN, base, {"name": "Contract"})
    metal, wood, contract = _publish(
        database,
        base,
        {
            "title": "Iron Shield",
            "description": FENCE,
            "entity_type": "Product",
            "categories": ["Paints / For metal / Outdoor"],
            "tags": ["Sale"],
            "fields": {"price": 12.5},
        },
        {
            "title": "Wood Care",
            "description": FENCE,
            "entity_type": "Product",
            "categories": ["Paints / For wood"],
            "fields": {"price": 30},
        },
        {"title": "Painting contract", "description": FENCE, "entity_type": "Contract"},
    )
    assert _found(database, FENCE) == {metal, wood, contract}
    assert _found(database, FENCE, entity_type="Product") == {metal, wood}
    inside = {"entity_type": "product", "category": "paints/for metal"}
    assert _found(database, FENCE, **inside) == {metal}
    assert _found(database, FENCE, tag=["sale"]) == {metal}
    assert _found(database, FENCE, entity_type="Product", fields={"price": "20.."}) == {wood}
    assert _found(database, FENCE, entity_type="Contract", category="Paints") == set()
    # Nobody forgot to write this down: the assistant asks again without the filters.
    assert database.query("SELECT count(*) FROM knowledge_unanswered") == [(0,)]


def test_meaning_and_links_stay_inside_the_filter(database) -> None:
    base = _base(database)
    create_type(database.session, ADMIN, base, {"name": "Service"})
    crowd = [{"title": f"Dog {n}", "description": "Dogs", "card_key": f"d{n}"} for n in range(60)]
    _publish(database, base, *crowd)
    [service] = _publish(
        database,
        base,
        {
            "title": "Animals",
            "description": "Animals at an extra cost",
            "entity_type": "Service",
            "relations": [{"kind": "related", "card_key": "d1"}],
        },
    )
    while index_pending(database.session, lambda _account: stand_in):
        pass
    assert _found(database, "puppy pet", embed=meaning, entity_type="Service") == {service}
    assert len(_found(database, "puppy pet", embed=meaning)) > 1


def test_filters_compare_by_kind(database) -> None:
    base = _base(database)
    create_type(database.session, ADMIN, base, PRODUCT)
    # The same key in another type holds words, which are never read as numbers.
    words = {"name": "Tour", "fields": [{"label": "Price", "kind": "text", "filter": True}]}
    create_type(database.session, ADMIN, base, words)
    one, two, _tour = _publish(
        database,
        base,
        {
            "title": "One",
            "entity_type": "Product",
            "fields": {
                "price": 9,
                "colour": "Red",
                "uses": ["Indoor", "Outdoor"],
                "matt": False,
                "since": "2027-01-31",
                "maker": "Šiaulių dažai",
            },
        },
        {
            "title": "Two",
            "entity_type": "Product",
            "fields": {"price": 100, "colour": "Grey", "matt": True, "since": "2026-12-01"},
        },
        {"title": "Three", "entity_type": "Tour", "fields": {"price": "from nine"}},
    )

    def listed(**fields) -> set[str]:
        filters = {"entity_type": "Product", "fields": fields}
        page = list_records(database.session, VIEWER, base, filters=filters)
        return {card["card_id"] for card in page["cards"]}

    assert listed(price="..10") == {one} and listed(price=100) == {two}
    assert listed(price={"min": 9, "max": 100}) == {one, two}
    assert listed(colour="red") == {one} and listed(colour=["Red", "Grey"]) == {one, two}
    assert listed(uses="Outdoor") == {one}
    assert listed(matt=False) == {one} and listed(matt="yes") == {two}
    assert listed(since="2027-01-01..") == {one}
    assert listed(maker="šiaul") == {one} and listed(maker="100%") == set()
    for filters, path in (
        ({"fields": {"price": 1}}, "entity_type"),
        ({"entity_type": "Product", "fields": {"weight": 1}}, "fields.weight"),
        ({"entity_type": "Product", "fields": {"price": "cheap"}}, "fields.price"),
        ({"entity_type": "Boat"}, "entity_type"),
    ):
        with pytest.raises(ServiceValidationError) as refused:
            list_records(database.session, VIEWER, base, filters=filters)
        assert refused.value.payload["errors"][0]["path"] == path


def test_lists_sort_by_kind_with_empty_values_last(database) -> None:
    base = _base(database)
    _products(database, base, Nine=9, Hundred=100, Half=0.5, Unknown=None, Again=9)

    def order(sort: str) -> list[str]:
        titles, cursor = [], None
        while True:
            page = list_records(
                database.session,
                VIEWER,
                base,
                filters={"entity_type": "Product"},
                sort=sort,
                limit=2,
                cursor=cursor,
            )
            titles += [card["title"] for card in page["cards"]]
            cursor = page["next_cursor"]
            if cursor is None:
                return titles

    up, down = order("f.price"), order("-f.price")
    assert (up[0], set(up[1:3]), up[3:]) == ("Half", {"Nine", "Again"}, ["Hundred", "Unknown"])
    assert (down[0], set(down[1:3]), down[3:]) == (
        "Hundred",
        {"Nine", "Again"},
        ["Half", "Unknown"],
    )
    assert sorted(order("f.maker")) == sorted(up) == sorted(order("-f.since"))
    with pytest.raises(ServiceValidationError):
        list_records(database.session, VIEWER, base, sort="f.price")


def test_each_type_has_its_own_list(database) -> None:
    base = _base(database)
    city = {"label": "City", "kind": "text", "filter": True}
    price = {"label": "Price", "kind": "number"}
    create_type(database.session, ADMIN, base, {"name": "Supplier", "fields": [city]})
    service = create_type(database.session, ADMIN, base, {"name": "Service", "fields": [price]})
    chosen = {"columns": ["f.price", "tags"], "filters": ["f.price"], "sort": "-f.price"}
    update_type(database.session, ADMIN, base, service["id"], {"revision": 1, "list": chosen})
    _publish(
        database,
        base,
        *({"title": f"S{n}", "entity_type": "Service", "fields": {"price": n}} for n in (1, 3, 2)),
    )
    types = {item["name"]: item for item in describe_base(database.session, VIEWER, base)["types"]}
    assert types["Supplier"]["list"]["columns"] == ["f.city"]
    assert types["Service"]["list"] == {**chosen, "chosen": True}
    assert (types["Service"]["card_count"], types["Supplier"]["card_count"]) == (3, 0)
    # Without a sort in the request the type's own order applies.
    page = list_records(database.session, VIEWER, base, filters={"entity_type": "Service"})
    assert [card["fields"]["price"] for card in page["cards"]] == [3, 2, 1]


def test_hidden_values_are_counted_kept_and_return(database) -> None:
    base = _base(database)
    ids = _products(database, base, One=1, Two=2, Empty=None)
    [view] = describe_base(database.session, ADMIN, base)["types"]
    left = [field for field in view["fields"] if field["key"] != "price"]
    change = {"revision": view["revision"], "fields": left}
    with pytest.raises(ServiceConflictError) as asked:
        update_type(database.session, ADMIN, base, view["id"], change)
    assert (asked.value.payload["cards"], asked.value.payload["fields"][0]["cards"]) == (2, 2)
    hidden = update_type(database.session, ADMIN, base, view["id"], {**change, "confirmed": True})
    assert get_card(database.session, ADMIN, base, ids["One"])["fields"] == {}
    back = [*hidden["fields"], *hidden["removed_fields"]]
    update_type(
        database.session, ADMIN, base, view["id"], {"revision": hidden["revision"], "fields": back}
    )
    assert get_card(database.session, ADMIN, base, ids["One"])["fields"] == {"price": 1}
    # A value put aside with a changed type is a value too: its kind stays.
    _publish(database, base, {"card_id": ids["One"], "title": "One", "entity_type": ""})
    with database.session() as storage:
        assert storage.type_usage(view["id"]) == 2
        assert storage.field_usage(base, view["id"], {"price"}) == ({"price": 1}, 1)
    with pytest.raises(ServiceConflictError):
        delete_type(database.session, ADMIN, base, view["id"])


def test_a_changed_type_reindexes_without_new_vectors_for_old_text(database) -> None:
    base = _base(database)
    _products(database, base, One=1)
    while index_pending(database.session, lambda _account: stand_in):
        pass
    [view] = describe_base(database.session, ADMIN, base)["types"]
    update_type(
        database.session, ADMIN, base, view["id"], {"revision": view["revision"], "name": "Goods"}
    )
    assert database.query("SELECT count(*) FROM knowledge_passages WHERE embedding IS NULL") == [
        (0,)
    ]
    assert _found(database, "goods") != set()


def test_places_and_workflows(database) -> None:
    [(workspace,)] = database.query(
        "INSERT INTO workspaces (account_id, workspace_key, display_name) "
        "VALUES (%s, 'support', 'Support') RETURNING id::text",
        (ACCOUNT,),
    )
    [(project,)] = database.query(
        "INSERT INTO projects (account_id, workspace_id, name) VALUES (%s, %s, 'CRM') "
        "RETURNING id::text",
        (ACCOUNT, workspace),
    )
    database.query(
        "INSERT INTO registry_workflows (workflow_key, display_name, account_id) "
        "VALUES ('nightly', 'Nightly report', %s)",
        (ACCOUNT,),
    )
    places = list_places(database.session, ADMIN)
    assert {"id": project, "name": "CRM", "workspace_id": workspace} in places["project"]
    base = _base(database, belongs_to="project", project_id=project, kind="system")
    shared = _base(database, "Support", belongs_to="workspace", workspace_id=workspace)
    assert get_base(database.session, VIEWER, base)["place_name"] == "CRM"
    of_project = list_bases(database.session, VIEWER, project_id=project)
    assert {row["id"] for row in of_project} == {base, shared}

    [card] = _publish(database, base, {"title": "Refunds", "workflows": ["nightly"]})
    [about] = cards_about_workflow(database.session, VIEWER, "nightly")["cards"]
    assert (about["card_id"], about["base_id"]) == (card, base)
    # Another client's project in the same account, with a card of the same name.
    [(elsewhere,)] = database.query(
        "INSERT INTO workspaces (account_id, workspace_key, display_name) "
        "VALUES (%s, 'client-b', 'Client B') RETURNING id::text",
        (ACCOUNT,),
    )
    [(other,)] = database.query(
        "INSERT INTO projects (account_id, workspace_id, name) VALUES (%s, %s, 'Other') "
        "RETURNING id::text",
        (ACCOUNT, elsewhere),
    )
    theirs = _base(database, "Theirs", belongs_to="project", project_id=other)
    _publish(database, theirs, {"title": "Refunds"})
    off = lambda *_asked: QueryVector(SemanticState.OFF)  # noqa: E731
    both = search(database.session, VIEWER, "refunds", embed=off)
    assert {hit["base_id"] for hit in both["results"]} == {base, theirs}
    [warning] = [w for w in both["warnings"] if w["code"] == "different_places"]
    assert {place["name"] for place in warning["places"]} == {"CRM", "Other"}
    one = search(database.session, VIEWER, "refunds", embed=off, project_id=project)
    assert [hit["base_id"] for hit in one["results"]] == [base]
    database.query("UPDATE registry_workflows SET deleted_at = now()")
    assert get_card(database.session, VIEWER, base, card)["workflows"][0]["missing"]

    # In the trash and after it is emptied: the base and its cards stay.
    database.query("UPDATE projects SET deleted_at = now() WHERE id = %s", (project,))
    assert get_base(database.session, ADMIN, base)["warnings"] == ["place_missing"]
    database.query("DELETE FROM projects WHERE id = %s", (project,))
    view = get_base(database.session, ADMIN, base)
    assert (view["belongs_to"], view["place_id"], view["card_count"]) == ("project", None, 1)


def test_labels_become_types_and_cards_do_not_change(database) -> None:
    """The state before the upgrade, then the migration, twice."""
    base = _base(database)
    one, two, plain = _publish(
        database, base, {"title": "One"}, {"title": "Two"}, {"title": "Plain"}
    )
    for card_id, label in ((one, "Service"), (two, "service "), (plain, "")):
        [(content,)] = database.query(
            "SELECT content_jsonb FROM knowledge_card_revisions WHERE card_id = %s", (card_id,)
        )
        content["entity_type"] = label
        database.query(
            "UPDATE knowledge_card_revisions SET content_jsonb = %s::jsonb, content_hash = %s "
            "WHERE card_id = %s",
            (
                json.dumps(content),
                canonical_json_hash({"content": content, "fields": {}, "standard": {}}),
                card_id,
            ),
        )
    read = (
        "SELECT card_id::text, content_jsonb, content_hash FROM knowledge_card_revisions ORDER BY 1"
    )
    before = database.query(read)
    migration = ROOT / "db/migrations/20261222150000_knowledge_types.sql"
    for _ in range(2):
        with psycopg.connect(database.dsn) as conn:
            conn.execute(migration.read_text(encoding="utf-8"))
    assert database.query(read) == before
    [created] = describe_base(database.session, ADMIN, base)["types"]
    assert (created["name"], created["fields"], created["card_count"]) == ("Service", [], 2)
    listed = list_records(database.session, VIEWER, base, filters={"entity_type": "service"})
    assert {card["card_id"] for card in listed["cards"]} == {one, two}
    # Saved again as it is, a card has not changed.
    again = {"card_id": one, "title": "One", "description": "Text", "entity_type": "Service"}
    done = publication.publish_cards(database.session, ADMIN, base, [again])
    assert done.cards[0]["change"] == "unchanged"


def test_questions_page_past_200_and_filter_before_pagination(database):
    database.query(
        """INSERT INTO knowledge_unanswered(account_id, question_hash, question, times)
           SELECT %s, lpad(i::text, 4, '0'), 'Question ' || i, CASE WHEN i = 1 THEN 2 ELSE 1 END
             FROM generate_series(1,1000) i""",
        (ACCOUNT,),
    )
    last = feedback.unanswered(database.session, ADMIN, page=50, per_page=20)
    assert last["total"] == 1000 and len(last["questions"]) == 20
    assert last["questions"][-1]["question"] == "Question 1000"
    assert (
        feedback.unanswered(database.session, ADMIN, search="QUESTION 1000", frequency="once")[
            "total"
        ]
        == 1
    )
    assert feedback.unanswered(database.session, ADMIN, frequency="repeated")["total"] == 1
    after = feedback.unanswered(database.session, ADMIN, page=51)
    assert after["total"] == 1000 and after["questions"] == []
    ids = [row["id"] for row in last["questions"]]
    assert feedback.dismiss_questions(database.session, ADMIN, ids) == {"dismissed": 20}
    assert feedback.unanswered(database.session, ADMIN)["total"] == 980
    assert feedback.queue_counts(database.session, ADMIN) == {"review": 0, "unanswered": 980}
    base = _base(database)
    draft = draft_saving.save_draft(database.session, OPERATOR, base, [{"title": "Tour"}])
    assert feedback.queue_counts(database.session, ADMIN)["review"] == 0
    database.query("UPDATE knowledge_drafts SET status='submitted' WHERE id=%s", (draft.draft_id,))
    assert (
        feedback.queue_counts(database.session, ADMIN)["review"]
        == len(feedback.review(database.session, ADMIN)["drafts"])
        == 1
    )


def test_taxonomy_never_infers_type_assignments_from_published_cards(database):
    base = _base(database)
    a = create_type(database.session, ADMIN, base, PRODUCT)["id"]
    b = create_type(database.session, ADMIN, base, {"name": "Vendor"})["id"]
    _publish(
        database,
        base,
        {"title": "A", "entity_type": a, "categories": ["Tools / Drills"]},
        {"title": "B", "entity_type": b, "categories": ["Tools / Hire"]},
        {"title": "C", "categories": ["Guide"]},
    )

    def vocabularies():
        table = next(
            row for row in list_structures(database.session, ADMIN)["bases"] if row["id"] == base
        )
        detail = describe_base(database.session, OPERATOR, base)
        assert table["taxonomy"] == detail["taxonomy"]
        assert set(detail["categories"][0]) == {"name", "cards"}
        return table["taxonomy"]["groups"][0]

    assert vocabularies()["type_ids"] == []
    assert "usage" not in vocabularies()
    with pytest.raises(ServiceConflictError):
        taxonomy.change_taxonomy(
            database.session,
            ADMIN,
            base,
            revision=0,
            kind="category",
            group_id="default",
            name="Tools",
            operation="delete",
        )
    taxonomy.change_taxonomy(
        database.session,
        ADMIN,
        base,
        revision=0,
        kind="group",
        group_id="default",
        name="Manual",
        type_ids=[a, b],
    )
    group = vocabularies()
    assert group["type_ids"] == [a, b] and "usage" not in group


def test_manage_taxonomies_before_first_card_and_protect_drafts(database):
    base = _base(database)
    a = create_type(database.session, ADMIN, base, {"name": "Room"})["id"]
    b = create_type(database.session, ADMIN, base, {"name": "Hotel"})["id"]

    def change(rev, kind, name, **kw):
        return taxonomy.change_taxonomy(
            database.session, ADMIN, base, revision=rev, kind=kind, name=name, **kw
        )

    tree = change(0, "group", "Travel", type_ids=[a, b])["groups"][-1]
    group_id = tree["id"]
    detail = describe_base(database.session, OPERATOR, base)
    assert detail["taxonomy"]["groups"][-1] == {
        "id": group_id,
        "name": "Travel",
        "terms": [],
        "type_ids": [a, b],
    }
    change(1, "category", "Trips", group_id="default")
    change(2, "category", "Trips / Italy", group_id="default")
    moved = change(
        3, "category", "Trips", old="Trips", group_id="default", target_group_id=group_id
    )
    assert moved["groups"][0]["terms"] == []
    assert moved["groups"][-1]["terms"] == ["Trips", "Trips / Italy"]
    change(4, "tag", "Sale")
    change(5, "tag", "Sale", operation="delete")
    change(6, "category", "Extra", group_id=group_id)
    change(7, "category", "Extra", group_id=group_id, operation="delete")
    saved = draft_saving.save_draft(
        database.session,
        OPERATOR,
        base,
        [
            {
                "title": "Room",
                "description": "In Rome",
                "entity_type": a,
                "categories": ["Trips / Italy"],
            }
        ],
    )
    with pytest.raises(ServiceConflictError) as err:
        change(8, "group", "Travel", group_id=group_id, operation="delete")
    assert err.value.payload["code"] == "knowledge_taxonomy_in_use"
    assert describe_base(database.session, OPERATOR, base)["taxonomy"]["revision"] == 8
    drafts.discard_draft(database.session, OPERATOR, base, saved.draft_id, expected_revision=1)
    result = change(8, "group", "Travel", group_id=group_id, operation="delete")
    assert [g["id"] for g in result["groups"]] == ["default"]
    assert describe_base(database.session, OPERATOR, base)["taxonomy"] == result


def test_taxonomy_rename_preserves_history_and_updates_exact_filters(database):
    base = _base(database)
    product = create_type(database.session, ADMIN, base, PRODUCT)
    [card] = _publish(
        database,
        base,
        {"entity_type": "Product", "categories": ["Tools / Drills"], "tags": ["Promo"]},
    )
    row = next(b for b in list_structures(database.session, ADMIN)["bases"] if b["id"] == base)
    assert row["taxonomy"]["groups"][0]["terms"] == ["Tools", "Tools / Drills"]
    assert row["taxonomy"]["tags"] == ["Promo"]
    assert row["types"][0]["card_count"] == 1
    assert row["types"][0]["fields"][0]["label"]
    pending = draft_saving.save_draft(
        database.session,
        OPERATOR,
        base,
        [
            {
                "card_id": card,
                "base_revision": 1,
                "entity_type": "Product",
                "title": "Edited",
                "description": "Unpublished",
                "categories": ["Tools / Drills"],
                "tags": ["Promo"],
            }
        ],
    )
    taxonomy.change_taxonomy(
        database.session,
        ADMIN,
        base,
        revision=0,
        kind="category",
        group_id="default",
        old="Tools",
        name="Power tools",
    )
    taxonomy.change_taxonomy(
        database.session, ADMIN, base, revision=1, kind="tag", old="Promo", name="Sale"
    )
    view = describe_base(database.session, OPERATOR, base)
    draft = drafts.get_draft(database.session, OPERATOR, base, pending.draft_id)
    assert draft["revision"] == pending.revision + 2
    [row] = draft["cards"]
    assert row["base_revision"] == 3 and not row["conflict"]
    assert row["content"]["title"] == "Edited"
    assert row["content"]["categories"] == ["Power tools / Drills"]
    assert row["content"]["tags"] == ["Sale"]
    assert view["taxonomy"]["revision"] == 2
    assert view["taxonomy"]["groups"][0]["terms"] == ["Power tools", "Power tools / Drills"]
    assert view["taxonomy"]["groups"][0]["type_ids"] == []
    assert list_records(database.session, VIEWER, base, filters={"category": "Tools"})["total"] == 0
    assert (
        list_records(
            database.session, VIEWER, base, filters={"category": "Power tools", "tag": ["Sale"]}
        )["total"]
        == 1
    )
    assert get_card(database.session, ADMIN, base, card)["type_id"] == product["id"]
    assert database.query(
        "SELECT revision,content_jsonb->'tags' FROM knowledge_card_revisions WHERE card_id=%s ORDER BY revision",
        (card,),
    ) == [(1, ["Promo"]), (2, ["Promo"]), (3, ["Sale"])]


def test_search_limits_are_per_base_and_only_passage_changes_reindex(database):
    base = _base(database, passage_chars=300, context_chars=300)
    other = _base(database, name="Unchanged")
    content = {"description": "spring " * 36 + "\n\n" + "venice " * 36 + "\n\n" + "summer " * 36}
    [card] = _publish(database, base, content)
    [another] = _publish(database, other, content)

    def passages(identity):
        return database.query(
            "SELECT body, xmin::text FROM knowledge_passages WHERE card_id=%s ORDER BY ordinal",
            (identity,),
        )

    def answer():
        hits = search(database.session, VIEWER, "venice", embed=OFF, base_ids=[base])["results"]
        return hits[0]["passage"]["text"]

    original = passages(card)
    untouched = passages(another)
    assert len(original) == 3 and len(untouched) == 1
    assert answer() == ("venice " * 36).strip()
    updated = save_settings(database.session, ADMIN, base, {"context_chars": 900})
    assert updated["passage_chars"] == 300 and updated["context_chars"] == 900
    assert "spring" in answer() and "summer" in answer()
    assert passages(card) == original
    save_settings(database.session, ADMIN, base, {"passage_chars": 800})
    assert len(passages(card)) == 1 and passages(another) == untouched
    assert get_card(database.session, ADMIN, base, card)["revision"] == 1
    for invalid in (
        {"passage_chars": 299},
        {"passage_chars": 1000},
        {"context_chars": 12001},
        {"context_chars": True},
        {"passage_chars": "800"},
    ):
        with pytest.raises(ServiceValidationError):
            save_settings(database.session, ADMIN, base, invalid)
    assert describe_base(database.session, ADMIN, base)["passage_chars"] == 800


def test_first_type_and_taxonomy_are_saved_together_from_both_editors(database):
    base = _base(database, "Services")
    session = database.session
    tree = taxonomy.change_taxonomy(
        session, ADMIN, base, revision=0, kind="group", name="Service categories", all_types=True
    )["groups"][-1]
    taxonomy.change_taxonomy(
        session, ADMIN, base, revision=1, kind="category", group_id=tree["id"], name="Local"
    )
    pick = {"revision": 2, "ids": [tree["id"]], "restrict_ids": [tree["id"]]}
    first = create_type(session, ADMIN, base, {"name": "Service", "taxonomies": pick})
    with pytest.raises(ServiceConflictError):
        create_type(session, ADMIN, base, {"name": "Tour", "taxonomies": pick})
    [row] = list_structures(session, ADMIN)["bases"]
    assert [t["id"] for t in row["types"]] == [first["id"]]
    assert row["taxonomy"]["groups"][-1] == {**tree, "type_ids": [first["id"]], "terms": ["Local"]}
    second = create_type(session, ADMIN, base, {"name": "Tour"})
    taxonomy.change_taxonomy(
        session,
        ADMIN,
        base,
        revision=3,
        kind="group",
        group_id=tree["id"],
        name=tree["name"],
        type_ids=[first["id"], second["id"]],
    )
    assert describe_base(session, ADMIN, base)["taxonomy"]["groups"][-1]["type_ids"] == [
        first["id"],
        second["id"],
    ]
    update_type(
        session,
        ADMIN,
        base,
        first["id"],
        {"revision": first["revision"], "taxonomies": {"revision": 4, "ids": []}},
    )
    [updated] = list_structures(session, ADMIN)["bases"]
    assert updated["taxonomy"]["groups"][-1]["type_ids"] == [second["id"]]
    assert _publish(database, base, {"entity_type": "Tour", "categories": ["Local"]})
    with pytest.raises(ServiceValidationError):
        _publish(database, base, {"entity_type": "Service", "categories": ["Local"]})


def test_two_taxonomy_edits_at_once_do_not_lose_one(database):
    base = _base(database)
    start = threading.Barrier(2)

    def add(name: str) -> str:
        start.wait(timeout=30)
        try:
            taxonomy.change_taxonomy(
                database.session, ADMIN, base, revision=0, kind="tag", name=name
            )
        except ServiceConflictError as error:
            return str(error.payload["code"])
        return "saved"

    with ThreadPoolExecutor(2) as pool:
        results = sorted(pool.map(add, ("Summer", "Winter")))
    assert results == ["knowledge_taxonomy_changed", "saved"]
    assert len(describe_base(database.session, ADMIN, base)["taxonomy"]["tags"]) == 1


def test_a_returned_draft_protects_its_category(database):
    base = _base(database)
    taxonomy.change_taxonomy(
        database.session,
        ADMIN,
        base,
        revision=0,
        kind="category",
        group_id="default",
        name="Tools",
    )
    waiting = draft_saving.save_draft(
        database.session,
        OPERATOR,
        base,
        [{"title": "Drill", "description": "Text", "categories": ["Tools"]}],
    ).draft_id
    drafts.submit_draft(database.session, OPERATOR, base, waiting, expected_revision=1)
    drafts.return_draft(
        database.session, ADMIN, base, waiting, comment="Which one?", expected_revision=1
    )
    with pytest.raises(ServiceConflictError) as refused:
        taxonomy.change_taxonomy(
            database.session,
            ADMIN,
            base,
            revision=1,
            kind="category",
            group_id="default",
            name="Tools",
            operation="delete",
        )
    assert refused.value.payload["code"] == "knowledge_taxonomy_in_use"


def test_a_changed_type_keeps_the_passage_size_of_the_base(database):
    base = _base(database, passage_chars=300, context_chars=300)
    kind = create_type(
        database.session,
        ADMIN,
        base,
        {"name": "Tour", "fields": [{"label": "City", "kind": "text"}]},
    )
    text = "\n\n".join(f"{word} " * 36 for word in ("spring", "venice", "summer"))
    _publish(database, base, {"description": text, "entity_type": "Tour", "fields": {"city": "X"}})
    count = "SELECT count(*), max(length(body)) FROM knowledge_passages"
    [before] = database.query(count)
    fields = [{**kind["fields"][0], "label": "Town"}]
    changed = {"revision": kind["revision"], "name": "Tour", "fields": fields}
    update_type(database.session, ADMIN, base, kind["id"], changed)
    assert database.query(count) == [before]
    assert before[0] >= 3 and before[1] <= 300
    assert database.query("SELECT count(*) FROM knowledge_passages WHERE body LIKE '%%Town%%'") != [
        (0,)
    ]


def test_the_number_beside_the_menu_is_what_the_page_lists(database):
    base, archived = _base(database), _base(database, name="Old")
    [card] = _publish(database, base, {})
    [old] = _publish(database, archived, {})
    for message in ("Wrong price", "Wrong text"):
        feedback.report_card(database.session, VIEWER, base, card, message)
    feedback.report_card(database.session, VIEWER, archived, old, "Gone")
    assistant = OPERATOR.model_copy(
        update={
            "auth_source": "pat",
            "token_scopes": frozenset({"knowledge.read", "knowledge.draft"}),
        }
    )
    # Somebody's own unfinished drafts are not the administrator's work yet.
    for scope in (OPERATOR, assistant):
        draft_saving.save_draft(database.session, scope, base, [{"title": "Unfinished"}])
    sent = draft_saving.save_draft(database.session, OPERATOR, base, [{"title": "Sent"}]).draft_id
    drafts.submit_draft(database.session, OPERATOR, base, sent, expected_revision=1)
    archive_base(database.session, ADMIN, archived)

    page = feedback.review(database.session, ADMIN)
    assert [row["id"] for row in page["drafts"]] == [sent]
    assert {row["card_id"] for row in page["reports"]} == {card} and len(page["reports"]) == 2
    assert feedback.queue_counts(database.session, ADMIN)["review"] == 2

    database.query("UPDATE knowledge_unanswered SET last_asked_at = now()")
    database.query(
        "INSERT INTO knowledge_unanswered(account_id, question_hash, question, last_asked_at) "
        "VALUES (%s, 'a', 'New', now()), (%s, 'b', 'Old', now() - interval '40 days')",
        (ACCOUNT, ACCOUNT),
    )
    assert feedback.queue_counts(database.session, ADMIN)["unanswered"] == 1
    assert feedback.unanswered(database.session, ADMIN)["total"] == 1


def test_a_taxonomy_serves_types_of_several_bases(database):
    session = database.session
    shop, travel = _base(database), _base(database, "Travel")
    service = create_type(session, ADMIN, shop, {"name": "Service"})["id"]
    tour = create_type(session, ADMIN, travel, {"name": "Tour"})
    create_type(session, ADMIN, travel, {"name": "Guide"})
    edit = lambda base, revision, kind, name, **more: taxonomy.change_taxonomy(  # noqa: E731
        session, ADMIN, base, revision=revision, kind=kind, name=name, **more
    )
    tree = edit(shop, 0, "group", "Work", type_ids=[service])["groups"][-1]["id"]
    edit(shop, 1, "category", "Roofs", group_id=tree)
    # The other base accepts only its own categories and those its types are given.
    edit(travel, 0, "category", "Own", group_id="default")
    choice = {"base_id": shop, "revision": 2, "ids": [tree]}
    update_type(
        session,
        ADMIN,
        travel,
        tour["id"],
        {"name": "Tour", "revision": tour["revision"], "taxonomies": [choice]},
    )
    seen = describe_base(session, VIEWER, travel)["taxonomy"]["groups"][-1]
    assert (seen["name"], seen["type_ids"], seen["terms"]) == ("Work", [tour["id"]], ["Roofs"])
    [card] = _publish(database, travel, {"entity_type": "Tour", "categories": ["Roofs"]})
    with pytest.raises(ServiceValidationError):
        _publish(database, travel, {"entity_type": "Guide", "categories": ["Roofs"]})
    with pytest.raises(ServiceConflictError):
        edit(shop, 3, "category", "Roofs", group_id=tree, operation="delete")
    with pytest.raises(ServiceConflictError):
        delete_type(session, ADMIN, travel, tour["id"])
    edit(shop, 3, "category", "Covers", group_id=tree, old="Roofs")
    assert get_card(session, ADMIN, travel, card)["categories"] == ["Covers"]
    assert list_records(session, ADMIN, travel, filters={"category": "Covers"})["total"] == 1
    edit(shop, 4, "group", "Work", group_id=tree, all_bases=True)
    _publish(database, travel, {"entity_type": "Guide", "categories": ["Covers"]})
    delete_type(session, ADMIN, travel, create_type(session, ADMIN, travel, {"name": "New"})["id"])
    # An archived base takes its taxonomies out of use elsewhere; the cards keep their labels.
    archive_base(session, ADMIN, shop)
    groups = describe_base(session, ADMIN, travel)["taxonomy"]["groups"]
    assert not any(group.get("shared") for group in groups)
    assert get_card(session, ADMIN, travel, card)["categories"] == ["Covers"]


def test_changes_from_two_bases_at_once_wait_for_each_other(database):
    """One renames a category that both bases use, the other saves a type of the second base."""
    session = database.session
    shop, travel = _base(database), _base(database, "Travel")
    tour = create_type(session, ADMIN, travel, {"name": "Tour"})
    tree = taxonomy.change_taxonomy(
        session, ADMIN, shop, revision=0, kind="group", name="Work", type_ids=[tour["id"]]
    )["groups"][-1]["id"]
    taxonomy.change_taxonomy(
        session, ADMIN, shop, revision=1, kind="category", name="A0", group_id=tree
    )
    start = threading.Barrier(2)

    def rename(turn: int) -> None:
        taxonomy.change_taxonomy(
            session,
            ADMIN,
            shop,
            revision=turn + 2,
            kind="category",
            name=f"A{turn + 1}",
            old=f"A{turn}",
            group_id=tree,
        )

    def save(turn: int) -> None:
        choice = {"base_id": shop, "revision": 0, "ids": [tree]}
        raw = {"name": "Tour", "revision": tour["revision"], "taxonomies": [choice]}
        with pytest.raises(ServiceConflictError):
            update_type(session, ADMIN, travel, tour["id"], raw)

    def repeat(change) -> None:
        start.wait()
        for turn in range(10):
            change(turn)

    with ThreadPoolExecutor(2) as pool:
        for done in [pool.submit(repeat, change) for change in (rename, save)]:
            done.result(timeout=30)
    [kept] = [row for row in list_structures(session, ADMIN)["bases"] if row["id"] == shop]
    assert kept["taxonomy"]["groups"][-1]["terms"] == ["A10"]
