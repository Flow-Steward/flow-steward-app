"""Card types, their fields and the values of a card (ADR 0086 §5)."""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from core.application.knowledge_base import (
    draft_saving,
    drafts,
    export,
    publication,
    removal,
    taxonomy,
    types,
)
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.chunking import card_passages
from core.application.knowledge_base.queries import (
    card_history,
    describe_base,
    get_card,
    list_records,
)
from core.application.knowledge_base.schema import KINDS
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.types import create_type, delete_type, update_type
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceValidationError,
)
from core.application.registry.workflow_operator_form_model import (
    FILTER_TYPES_BY_KIND,
    WIDGETS_BY_KIND,
)
from core.infrastructure.db.schema_contract_catalog import REQUIRED_RUNTIME_TABLES
from tests.unit.knowledge_base.knowledge_world import World, person

ROOT = Path(__file__).resolve().parents[3]
ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
OFF = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731
SUPPLIER = {
    "name": "Supplier",
    "fields": [
        {"label": "City", "kind": "text", "filter": True},
        {"label": "Contract end", "kind": "date"},
        {"label": "Contact", "kind": "text", "required": True},
    ],
}


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def base(world: World) -> str:
    return create_base(world.session, ADMIN, {"name": "Partners", "audience": "all_employees"})[
        "id"
    ]


def _type(world: World, base: str, raw: dict[str, Any] = SUPPLIER) -> dict[str, Any]:
    return create_type(world.session, ADMIN, base, raw)


def _change(world: World, base: str, view: dict[str, Any], **changes: Any) -> dict[str, Any]:
    sent = {"revision": view["revision"], **changes}
    return update_type(world.session, ADMIN, base, view["id"], sent)


def _publish(world: World, base: str, **card: Any) -> str:
    card = {"title": "Rome Rooms", "description": "Rooms in Rome", **card}
    return publication.publish_cards(world.session, ADMIN, base, [card]).cards[0]["card_id"]


def _supplier(world: World, base: str, **fields: Any) -> str:
    values = {"city": "Rome", "contract_end": "2027-12-31", "contact": "Vilma", **fields}
    return _publish(world, base, entity_type="Supplier", fields=values)


def _problems(refused) -> list[tuple[str, str]]:
    return [(error["path"], error["code"]) for error in refused.value.payload["errors"]]


def _without(view: dict[str, Any], *keys: str) -> list[dict[str, Any]]:
    return [field for field in view["fields"] if field["key"] not in keys]


def test_field_kinds_are_those_of_the_operator_form() -> None:
    for name, kind in KINDS.items():
        assert kind.widget in WIDGETS_BY_KIND[kind.form_kind], name
        assert not kind.filter or kind.filter in FILTER_TYPES_BY_KIND[kind.filter_kind], name


def test_every_knowledge_table_is_required_at_start() -> None:
    schema = (ROOT / "db/schema/001_schema_part_13.sql").read_text(encoding="utf-8")
    tables = set(re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?public\.(\w+)", schema))
    assert "knowledge_types" in tables
    assert tables <= set(REQUIRED_RUNTIME_TABLES)


def test_a_new_type_needs_only_names_and_kinds(world: World, base: str) -> None:
    view = _type(world, base)
    assert [(f["key"], f["kind"], f["required"]) for f in view["fields"]] == [
        ("city", "text", False),
        ("contract_end", "date", False),
        ("contact", "text", True),
    ]
    city, end, _contact = view["fields"]
    assert (city["search"], city["meaning"], city["sort"]) == (True, True, False)
    assert (end["search"], end["filter"], end["sort"]) == (False, True, True)
    # Until an administrator chooses, the list shows the title and the filters.
    assert view["list"] == {
        "columns": ["f.city", "f.contract_end"],
        "filters": ["category", "tag", "f.city", "f.contract_end"],
        "sort": "title",
        "chosen": False,
    }
    chosen = _change(world, base, view, list={"columns": ["f.contact"], "filters": ["f.city"]})
    assert chosen["list"]["columns"] == ["f.contact"] and chosen["list"]["chosen"]


def test_keys_are_unique_in_a_type_and_free_in_another(world: World, base: str) -> None:
    fields = [{"label": "Price", "kind": "number"}, {"label": "Price!", "kind": "number"}]
    service = _type(world, base, {"name": "Service", "fields": fields})
    tour = _type(world, base, {"name": "Tour", "fields": [{"label": "Price", "kind": "text"}]})
    assert [f["key"] for f in service["fields"]] == ["price", "price_2"]
    assert tour["fields"][0]["key"] == "price"
    named = _type(world, base, {"name": "Miestas", "fields": [{"label": "Šalis", "kind": "text"}]})
    assert named["fields"][0]["key"] == "salis"


@pytest.mark.parametrize(
    ("raw", "path"),
    [
        ({"name": " "}, "name"),
        ({"name": "supplier"}, "name"),
        ({"name": "A", "table": "x"}, "table"),
        ({"name": "A", "fields": [{"label": "", "kind": "text"}]}, "fields[0].label"),
        ({"name": "A", "fields": [{"label": "X", "kind": "file"}]}, "fields[0].kind"),
        ({"name": "A", "fields": [{"label": "X", "kind": "choice"}]}, "fields[0].options"),
        ({"name": "A", "fields": [{"label": "X", "kind": "rows"}]}, "fields[0].fields"),
        ({"name": "A", "list": {"columns": ["f.nothing"]}}, "list.columns[0]"),
        ({"name": "A", "list": {"sort": "f.nothing"}}, "list.sort"),
    ],
)
def test_a_wrong_type_is_refused_by_name(world: World, base: str, raw, path) -> None:
    _type(world, base)
    with pytest.raises(ServiceValidationError) as refused:
        create_type(world.session, ADMIN, base, raw)
    assert path in [name for name, _code in _problems(refused)]


def test_only_an_administrator_changes_types(world: World, base: str) -> None:
    view = _type(world, base)
    for who in (OPERATOR, VIEWER):
        with pytest.raises(ServiceForbiddenError):
            create_type(world.session, who, base, {"name": "Mine"})
        with pytest.raises(ServiceForbiddenError):
            update_type(world.session, who, base, view["id"], {"revision": 1, "name": "Mine"})
        with pytest.raises(ServiceForbiddenError):
            delete_type(world.session, who, base, view["id"])
        [seen] = describe_base(world.session, who, base)["types"]
        assert seen["name"] == "Supplier" and "removed_fields" not in seen


def test_only_a_change_that_search_reads_writes_the_search_text_again(
    world: World, base: str, monkeypatch
) -> None:
    fields = [
        {"key": "city", "label": "City", "kind": "text", "search": True},
        {"key": "note", "label": "Note", "kind": "text", "search": False, "meaning": False},
    ]
    view = create_type(world.session, ADMIN, base, {"name": "Supplier", "fields": fields})
    written: list[str] = []
    monkeypatch.setattr(types, "reindex_base", lambda *_a, **more: written.append(more["type_id"]))
    fields[0] |= {"filter": True, "required": True}
    fields[1] |= {"label": "Remark"}
    view = _change(world, base, view, fields=fields)
    assert written == []
    fields[0] |= {"label": "Town"}
    view = _change(world, base, view, fields=fields)
    _change(world, base, view, name="Partner")
    assert written == [view["id"]] * 2


def test_required_is_asked_when_publishing_and_zero_is_a_value(world: World, base: str) -> None:
    fields = [
        {"label": "Price", "kind": "number", "required": True},
        {"label": "Active", "kind": "yes_no", "required": True},
    ]
    _type(world, base, {"name": "Service", "fields": fields})
    card = {"title": "Pets", "description": "Dogs", "entity_type": "service"}
    saved = draft_saving.save_draft(world.session, OPERATOR, base, [card])
    [seen] = drafts.get_draft(world.session, OPERATOR, base, saved.draft_id)["cards"]
    assert [error["path"] for error in seen["errors"]] == ["fields.price", "fields.active"]
    with pytest.raises(ServiceValidationError) as refused:
        publication.publish(world.session, ADMIN, base, saved.draft_id, 1)
    assert _problems(refused)[0] == (f"cards[{seen['card_key']}].fields.price", "required")
    card_id = _publish(world, base, entity_type="Service", fields={"price": 0, "active": False})
    assert get_card(world.session, VIEWER, base, card_id)["fields"] == {
        "price": 0,
        "active": False,
    }


def test_each_wrong_value_is_named(world: World, base: str) -> None:
    kinds = {
        "number": "ten",
        "date": "tomorrow",
        "choice": "Paris",
        "choices": ["Rome", "Paris"],
        "yes_no": "perhaps",
        "link": "javascript:alert(1)",
        "email": "vilma",
        "group": [1],
    }
    fields = [
        {
            "label": kind,
            "kind": kind,
            "options": ["Rome"],
            "fields": [{"label": "Street", "kind": "text"}],
        }
        for kind in kinds
    ]
    _type(world, base, {"name": "All", "fields": fields})
    with pytest.raises(ServiceValidationError) as refused:
        draft_saving.save_draft(
            world.session, OPERATOR, base, [{"entity_type": "All", "fields": {**kinds, "no": 1}}]
        )
    assert _problems(refused) == [
        *((f"cards[0].fields.{kind}", "invalid") for kind in kinds),
        ("cards[0].fields.no", "unknown_field"),
    ]
    with pytest.raises(ServiceValidationError) as refused:
        draft_saving.save_draft(world.session, OPERATOR, base, [{"fields": {"number": 1}}])
    assert _problems(refused) == [("cards[0].fields.number", "unknown_field")]
    with pytest.raises(ServiceValidationError) as refused:
        draft_saving.save_draft(world.session, OPERATOR, base, [{"entity_type": "Tour"}])
    assert "Types: All" in refused.value.message


@pytest.mark.parametrize(
    "given",
    ["2026-12-23", "2026-12-23T14:30:00+00:00", "2026-12-23 00:00:00", datetime(2026, 12, 23)],
)
def test_a_date_field_takes_the_day_of_a_moment(world: World, base: str, given) -> None:
    _type(world, base, {"name": "Tour", "fields": [{"label": "Starts", "kind": "date"}]})
    card_id = _publish(world, base, entity_type="Tour", fields={"starts": given})
    assert get_card(world.session, VIEWER, base, card_id)["fields"] == {"starts": "2026-12-23"}


def test_groups_and_rows_keep_their_fields(world: World, base: str) -> None:
    inside = [
        {"label": "Season", "kind": "text", "required": True},
        {"label": "Price", "kind": "number"},
    ]
    _type(
        world,
        base,
        {"name": "Tour", "fields": [{"label": "Prices", "kind": "rows", "fields": inside}]},
    )
    rows = [{"season": "Summer", "price": "80"}, {"season": "", "price": None}]
    card_id = _publish(world, base, entity_type="Tour", fields={"prices": rows})
    card = get_card(world.session, VIEWER, base, card_id)
    assert card["fields"] == {"prices": [{"season": "Summer", "price": 80}]}
    assert card["fields_text"] == "Prices: Season: Summer, Price: 80"
    with pytest.raises(ServiceValidationError) as refused:
        _publish(world, base, entity_type="Tour", fields={"prices": [{"price": 1}]})
    assert _problems(refused)[0][0].endswith("fields.prices[0].season")


def test_a_renamed_field_keeps_its_key_and_values(world: World, base: str) -> None:
    view = _type(world, base)
    card_id = _supplier(world, base)
    fields = [{**f, "label": "Town"} if f["key"] == "city" else f for f in view["fields"]]
    renamed = _change(world, base, view, name="Partner", fields=fields)
    assert renamed["fields"][0]["key"] == "city"
    card = get_card(world.session, VIEWER, base, card_id)
    assert (card["entity_type"], card["fields"]["city"]) == ("Partner", "Rome")
    # The new names are searched at once, and the card itself did not change.
    assert "Town: Rome" in repr(world.storage.t["passages"][card_id])
    assert card["revision"] == 1
    same = {"card_id": card_id, "title": "Rome Rooms", "description": "Rooms in Rome"}
    saved = draft_saving.save_draft(world.session, ADMIN, base, [same])
    assert saved.cards[0]["change"] == "unchanged"


def test_the_kind_of_a_field_with_values_stays(world: World, base: str) -> None:
    view = _type(world, base)
    as_number = [{**f, "kind": "number"} if f["key"] == "city" else f for f in view["fields"]]
    changed = _change(world, base, view, fields=as_number)
    back = _change(world, base, changed, fields=view["fields"])
    _supplier(world, base)
    with pytest.raises(ServiceValidationError) as refused:
        _change(world, base, back, fields=as_number)
    assert _problems(refused) == [("fields[0].kind", "in_use")]


def test_hidden_field_values_return(world: World, base: str) -> None:
    view = _type(world, base)
    first, second = _supplier(world, base), _supplier(world, base, city="Vilnius")
    _supplier(world, base, city=None)
    left = _without(view, "city")
    with pytest.raises(ServiceConflictError) as asked:
        _change(world, base, view, fields=left)
    assert asked.value.payload["fields"] == [{"key": "city", "label": "City", "cards": 2}]
    assert asked.value.payload["cards"] == 2
    hidden = _change(world, base, view, fields=left, confirmed=True)
    assert [f["key"] for f in hidden["removed_fields"]] == ["city"]

    # Nowhere: card, list, search, history, draft, export; and saving does not lose it.
    found = search(world.session, VIEWER, "vilnius", embed=OFF)
    assert found["status"] == "not_found"
    same = {"card_id": second, "title": "Rome Rooms", "description": "New text"}
    saved = draft_saving.save_draft(world.session, ADMIN, base, [same])
    everywhere = [
        get_card(world.session, ADMIN, base, second),
        list_records(world.session, ADMIN, base),
        card_history(world.session, ADMIN, base, second),
        drafts.get_draft(world.session, ADMIN, base, saved.draft_id),
        export.export_base(world.session, ADMIN, base, "csv"),
        export.export_base(world.session, ADMIN, base, "markdown"),
        describe_base(world.session, VIEWER, base),
    ]
    assert "Vilnius" not in repr(everywhere) and "_hidden" not in repr(everywhere)
    publication.publish(world.session, ADMIN, base, saved.draft_id, 1)
    # The key stays taken for as long as the values exist.
    with_new = [*hidden["fields"], {"label": "City", "kind": "text"}]
    renewed = _change(world, base, hidden, fields=with_new)
    assert renewed["fields"][-1]["key"] == "city_2"

    returned = [*_without(renewed, "city_2"), *renewed["removed_fields"]]
    view = _change(world, base, renewed, fields=returned)
    assert view["removed_fields"] == []
    assert get_card(world.session, VIEWER, base, first)["fields"]["city"] == "Rome"
    assert get_card(world.session, VIEWER, base, second)["fields"]["city"] == "Vilnius"
    assert search(world.session, VIEWER, "vilnius", embed=OFF)["status"] == "found"


def test_values_return_with_the_type(world: World, base: str) -> None:
    _type(world, base)
    _type(
        world,
        base,
        {"name": "Tour", "fields": [{"label": "City", "kind": "choice", "options": ["Oslo"]}]},
    )
    card_id = _supplier(world, base)
    _publish(world, base, card_id=card_id, entity_type="Tour")
    card = get_card(world.session, ADMIN, base, card_id)
    assert (card["entity_type"], card["fields"]) == ("Tour", {})
    _publish(world, base, card_id=card_id, entity_type="Tour", fields={"city": "oslo"})
    assert get_card(world.session, ADMIN, base, card_id)["fields"] == {"city": "Oslo"}
    _publish(world, base, card_id=card_id, entity_type="Supplier")
    assert get_card(world.session, ADMIN, base, card_id)["fields"]["city"] == "Rome"
    _publish(world, base, card_id=card_id, entity_type="")
    card = get_card(world.session, ADMIN, base, card_id)
    assert (card["entity_type"], card["fields"]) == ("", {})
    removal.erase_card(world.session, ADMIN, base, card_id)
    assert "Oslo" not in repr(world.storage.t["revisions"]) and "Vilma" not in repr(
        world.storage.t["revisions"]
    )


def test_a_type_in_use_is_not_deleted_and_a_late_change_is_refused(world: World, base: str) -> None:
    view = _type(world, base)
    card_id = _supplier(world, base)
    with pytest.raises(ServiceConflictError) as refused:
        delete_type(world.session, ADMIN, base, view["id"])
    assert refused.value.payload["cards"] == 1
    _change(world, base, view, name="Partner")
    with pytest.raises(ServiceConflictError) as refused:
        _change(world, base, view, name="Vendor")
    assert refused.value.payload["code"] == "knowledge_type_changed"
    _publish(world, base, card_id=card_id, entity_type="")
    delete_type(world.session, ADMIN, base, view["id"])
    assert describe_base(world.session, ADMIN, base)["types"] == []


def test_a_model_gets_the_fields_and_leaves_out_what_the_document_lacks(
    world: World, base: str
) -> None:
    """The document names a service and no price: the card is saved without one, and only
    publishing asks for it."""
    price = {"label": "Price", "kind": "number", "required": True}
    _type(world, base, {"name": "Service", "fields": [price, {"label": "Unit", "kind": "text"}]})
    [described] = describe_base(world.session, OPERATOR, base)["types"]
    assert [(f["key"], f["kind"], f["required"]) for f in described["fields"]] == [
        ("price", "number", True),
        ("unit", "text", False),
    ]
    card = {"title": "Late check-out", "description": "Until 14:00, by request."}
    card |= {"entity_type": "Service", "fields": {"price": None, "unit": "per room"}}
    saved = draft_saving.save_draft(world.session, OPERATOR, base, [card], via="mcp")
    [seen] = drafts.get_draft(world.session, OPERATOR, base, saved.draft_id)["cards"]
    assert seen["content"]["fields"] == {"unit": "per room"}
    assert [error["path"] for error in seen["errors"]] == ["fields.price"]


def test_each_way_of_searching_takes_only_the_fields_switched_on(world: World, base: str) -> None:
    fields = [
        {"label": "Both", "kind": "text"},
        {"label": "Words", "kind": "text", "meaning": False},
        {"label": "Sense", "kind": "text", "search": False},
        {"label": "Neither", "kind": "text", "search": False, "meaning": False},
    ]
    _type(world, base, {"name": "A", "fields": fields})
    values = {name: f"value-{name}" for name in ("both", "words", "sense", "neither")}
    card_id = _publish(world, base, entity_type="A", fields=values)
    passages = world.storage.t["passages"][card_id]
    by_words = "\n".join(p["search_text"] for p in passages)
    by_meaning = "\n".join(p["body"] for p in passages)
    assert "value-both" in by_words and "value-words" in by_words
    assert "value-sense" not in by_words and "value-neither" not in by_words + by_meaning
    assert "value-both" in by_meaning and "value-sense" in by_meaning
    assert "value-words" not in by_meaning
    # A card without a type keeps the passages, and so the vectors, it had before.
    plain = {"title": "T", "description": "Text"}
    assert card_passages(plain, "k") == card_passages(plain, "k", None, {"left": "over"})


def test_export_has_a_column_for_every_field_of_every_type(world: World, base: str) -> None:
    _type(world, base)
    price = {"label": "Price", "kind": "number"}
    _type(world, base, {"name": "Tour", "fields": [price]})
    _supplier(world, base, contact="=cmd()")
    _publish(world, base, title="Walk", entity_type="Tour", fields={"price": -5})
    _name, _media, text = export.export_base(world.session, ADMIN, base, "csv")
    rows = {row["title"]: row for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff")))}
    assert rows["Rome Rooms"]["Supplier: City"] == "Rome"
    assert rows["Rome Rooms"]["Supplier: Contact"] == "'=cmd()"
    assert (rows["Walk"]["Tour: Price"], rows["Walk"]["Supplier: City"]) == ("-5", "")
    _name, _media, text = export.export_base(world.session, ADMIN, base, "markdown")
    assert "- Type: Supplier" in text and "- City: Rome" in text


def test_taxonomies_are_shared_by_assigned_types_and_tags_by_the_base(world, base):
    a, b, c = [_type(world, base, {"name": name}) for name in ("Hotel", "Room", "Person")]

    def change(rev, kind, name, **kw):
        return taxonomy.change_taxonomy(
            world.session, ADMIN, base, revision=rev, kind=kind, name=name, **kw
        )

    group = change(0, "group", "Travel", type_ids=[a["id"], b["id"]])["groups"][-1]["id"]
    change(1, "category", "Trips", group_id=group)
    change(2, "category", "Trips / Italy", group_id=group)
    change(3, "tag", "Summer")
    with pytest.raises(ServiceConflictError):
        change(2, "tag", "Lost edit")
    with pytest.raises(ServiceForbiddenError):
        taxonomy.change_taxonomy(
            world.session, OPERATOR, base, revision=4, kind="tag", name="Wrong"
        )
    with pytest.raises(ServiceValidationError):
        change(4, "group", "Wrong", type_ids=["outside"])
    with pytest.raises(ServiceValidationError):
        change(4, "category", "Trips", group_id=group)
    with pytest.raises(ServiceConflictError):
        types.delete_type(world.session, ADMIN, base, a["id"])
    _publish(world, base, entity_type=c["id"], tags=["Summer"])
    with pytest.raises(ServiceValidationError):
        _publish(world, base, entity_type=c["id"], categories=["Trips"])
    card = {
        "title": "Stay",
        "description": "Bed",
        "categories": ["Trips / Italy"],
        "tags": ["Summer"],
    }
    saved = draft_saving.save_draft(
        world.session, OPERATOR, base, [{**card, "entity_type": a["id"]}]
    )
    published = _publish(world, base, **card, entity_type=b["id"])
    change(4, "category", "Holidays", group_id=group, old="Trips")
    change(5, "tag", "June", old="Summer")
    draft = drafts.get_draft(world.session, OPERATOR, base, saved.draft_id)
    assert draft["revision"] == 3
    assert draft["cards"][0]["content"]["categories"] == ["Holidays / Italy"]
    assert draft["cards"][0]["content"]["tags"] == ["June"]
    with pytest.raises(ServiceConflictError):
        publication.publish(world.session, ADMIN, base, saved.draft_id, 1)
    publication.publish(world.session, ADMIN, base, saved.draft_id, 3)
    assert get_card(world.session, ADMIN, base, published)["categories"] == ["Holidays / Italy"]
    assert card_history(world.session, ADMIN, base, published)["revisions"][-1]["content"][
        "tags"
    ] == ["Summer"]
    change(6, "group", "Travel", group_id=group, type_ids=[a["id"]])
    with pytest.raises(ServiceValidationError):
        _publish(world, base, entity_type=b["id"], categories=["Holidays"])


def test_type_reassignment_rechecks_an_open_draft(world, base):
    a, b = [_type(world, base, {"name": name}) for name in ("Hotel", "Room")]
    taxonomy.change_taxonomy(
        world.session, ADMIN, base, revision=0, kind="category", group_id="default", name="Trips"
    )
    saved = draft_saving.save_draft(
        world.session,
        OPERATOR,
        base,
        [{"title": "Test", "description": "Text", "entity_type": a["id"], "categories": ["Trips"]}],
    )
    taxonomy.change_taxonomy(
        world.session,
        ADMIN,
        base,
        revision=1,
        kind="group",
        group_id="default",
        name="Places",
        type_ids=[b["id"]],
    )
    with pytest.raises(ServiceValidationError) as refused:
        publication.publish(world.session, ADMIN, base, saved.draft_id, 1)
    assert _problems(refused)[0][1] == "unknown_category"


def test_type_editor_shares_existing_trees_and_preserves_global_scope(world, base):
    hotel = _type(world, base, {"name": "Hotel"})
    room = _type(world, base, {"name": "Room"})
    for rev, (name, members) in enumerate(
        [("Travel", [hotel["id"]]), ("Stay", [room["id"]]), ("Shared", [])]
    ):
        data = taxonomy.change_taxonomy(
            world.session,
            ADMIN,
            base,
            revision=rev,
            kind="group",
            name=name,
            type_ids=members,
            all_types=not members,
        )
    travel, stay, _ = data["groups"][-3:]
    tour = _type(
        world,
        base,
        {"name": "Tour", "taxonomies": {"ids": [travel["id"], stay["id"]], "revision": 3}},
    )
    view = describe_base(world.session, ADMIN, base)["taxonomy"]
    assert view["revision"] == 4
    assert [g["type_ids"] for g in view["groups"][-3:]] == [
        [hotel["id"], tour["id"]],
        [room["id"], tour["id"]],
        [],
    ]
    _change(world, base, tour, taxonomies={"ids": [stay["id"]], "revision": 4})
    view = describe_base(world.session, ADMIN, base)["taxonomy"]
    assert view["revision"] == 5
    assert [g["type_ids"] for g in view["groups"][-3:]] == [
        [hotel["id"]],
        [room["id"], tour["id"]],
        [],
    ]
    with pytest.raises(ServiceConflictError):
        taxonomy.change_taxonomy(
            world.session, ADMIN, base, revision=4, kind="group", name="Lost", group_id=stay["id"]
        )


def test_type_taxonomy_errors_roll_back_the_whole_save(world, base):
    hotel = _type(world, base, {"name": "Hotel"})
    data = taxonomy.change_taxonomy(
        world.session, ADMIN, base, revision=0, kind="group", name="Travel", type_ids=[hotel["id"]]
    )
    group = data["groups"][-1]
    with pytest.raises(ServiceConflictError):
        _type(world, base, {"name": "Tour", "taxonomies": {"ids": [group["id"]], "revision": 0}})
    for ids in ([], ["foreign"], ["default"], "bad", [None]):
        with pytest.raises(ServiceValidationError):
            _change(world, base, hotel, name="Lost", taxonomies={"ids": ids, "revision": 1})
    view = describe_base(world.session, ADMIN, base)
    assert [(t["name"], t["revision"]) for t in view["types"]] == [("Hotel", hotel["revision"])]
    assert view["taxonomy"] == data
