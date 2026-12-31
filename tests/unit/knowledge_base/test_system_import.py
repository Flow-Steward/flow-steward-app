"""The folder of a system description goes into a base and back (ADR 0086 §5)."""

from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path

import pytest

from core.application.knowledge_base import draft_saving, drafts, publication, work_list
from core.application.knowledge_base.bases import create_base, list_bases
from core.application.knowledge_base.export import export_base
from core.application.knowledge_base.queries import describe_base, get_card, list_records
from core.application.knowledge_base.relation_kinds import create_kind
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.system_cards import MARKED
from core.application.knowledge_base.system_import import import_system, unpack
from core.application.knowledge_base.system_standard import read_description, read_folder
from core.application.management.errors import (
    ServiceConflictError,
    ServiceError,
    ServiceValidationError,
)
from tests.unit.knowledge_base.knowledge_world import World, person
from tests.unit.knowledge_base.system_example import (
    CUSTOMER,
    MANIFEST,
    ORDER,
    RELATION,
    RULE,
    SYSTEM,
    changed,
    example,
    import_seen,
    zipped,
)

ADMIN, OPERATOR, VIEWER = person("anna"), person("oleg"), person("vera")
ASSISTANT = OPERATOR.model_copy(
    update={"auth_source": "pat", "token_scopes": frozenset({"knowledge.read", "knowledge.draft"})}
)
OFF = QueryVector(SemanticState.OFF, None)


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def base(world: World) -> str:
    return _base(world, "The shop")


def _base(world: World, name: str, kind: str = "system") -> str:
    raw = {"name": name, "audience": "all_employees", "kind": kind}
    return create_base(world.session, ADMIN, raw)["id"]


def _import(world: World, base: str, files: dict[str, str], *, save: bool = True, who=ADMIN):
    run = import_seen if save else import_system
    return run(world.session, who, base, files=files)


def _publish(world: World, base: str, files: dict[str, str]):
    made = _import(world, base, files)
    return publication.publish(world.session, ADMIN, base, made["draft_id"], 1)


def _changes(result) -> dict[str, str]:
    return {item["card_key"]: item["change"] for item in result["cards"]}


def _cards(world: World, base: str, who=ADMIN, **filters) -> dict[str, dict]:
    rows = list_records(world.session, who, base, filters=filters)["cards"]
    return {row["card_key"]: row for row in rows}


def _read(world: World, base: str, key: str, who=ADMIN) -> dict:
    return get_card(world.session, who, base, _cards(world, base)[key]["card_id"])


def _exported(world: World, base: str) -> dict[str, str]:
    _name, _type, content = export_base(world.session, ADMIN, base, "folder")
    return unpack(base64.b64encode(content).decode())


def _without(files: dict[str, str], *names: str) -> dict[str, str]:
    return {path: text for path, text in files.items() if path not in names}


def _codes(error) -> set[tuple[str, str]]:
    return {(item["path"], item["code"]) for item in error.value.payload["errors"]}


# -- the whole way -----------------------------------------------------------------------


def test_a_folder_is_imported_corrected_exported_and_imported_again(
    world: World, base: str
) -> None:
    preview = _import(world, base, example(), save=False)
    assert set(_changes(preview).values()) == {"new"}
    assert preview["draft_id"] is None
    assert world.storage.t["drafts"] == {}

    done = _publish(world, base, example())
    assert len(done.cards) == 6
    assert len(world.storage.t["publications"]) == 1

    # A person corrects one value in the base.
    order = _read(world, base, "entity.order")
    publication.publish_cards(
        world.session,
        ADMIN,
        base,
        [
            {
                "card_id": order["card_id"],
                "title": order["title"],
                "description": order["description"],
                "standard": {"fields": {"stored_in": "shop_reports, table sales.orders"}},
            }
        ],
    )
    corrected = _read(world, base, "entity.order")
    assert corrected["standard"]["fields"]["stored_in"] == "shop_reports, table sales.orders"
    assert corrected["standard"]["fields"]["statuses"] == order["standard"]["fields"]["statuses"]
    assert [link["title"] for link in corrected["relations"]] == [
        link["title"] for link in order["relations"]
    ]

    folder = _exported(world, base)
    assert read_description(folder).problems == ()
    assert "sales.orders" in folder["quillmere-shop/cards/entity.order.md"]
    # The same folder again changes nothing and makes no draft.
    again = _import(world, base, folder)
    assert set(_changes(again).values()) == {"unchanged"}
    assert (again["draft_id"], again["to_save"]) == (None, 0)
    assert _exported(world, base) == folder
    assert len(world.storage.t["cards"]) == 6


def test_a_folder_of_the_first_release_is_imported_and_comes_back_whole(
    world: World, base: str
) -> None:
    """An unchanged copy from when system-knowledge/v1 was released. It must stay importable."""
    frozen = Path(__file__).resolve().parents[2] / "fixtures/system_knowledge/v1/example"
    files = read_folder(frozen)
    _publish(world, base, files)
    assert set(_cards(world, base)) == {
        name.removeprefix("cards/").removesuffix(".md") for name in files if "/" in name
    }
    order = _read(world, base, "entity.order")
    assert order["standard"]["fields"]["statuses"], "the values are there for a reader"
    exported = _exported(world, base)
    assert read_description(exported).cards == read_description(files).cards


def test_reimport_updates_by_key(world: World, base: str) -> None:
    _publish(world, base, example())
    before = _cards(world, base)["entity.order"]
    renamed = changed(example(), ORDER, "title: Order\n", "title: Sales order\n")

    again = _import(world, base, renamed)

    assert _changes(again)["entity.order"] == "changed"
    assert again["to_save"] == 2  # the card, and the manifest on the card of the system
    publication.publish(world.session, ADMIN, base, again["draft_id"], 1)
    after = _cards(world, base)
    assert after["entity.order"]["card_id"] == before["card_id"]
    assert after["entity.order"]["title"] == "Sales order"
    assert len(after) == 6


def test_what_people_added_to_a_card_survives_an_import(world: World, base: str) -> None:
    _publish(world, base, example())
    order, stock = _read(world, base, "entity.order"), "By hand"
    publication.publish_cards(
        world.session, ADMIN, base, [{"card_key": "stock", "title": stock, "description": "x"}]
    )
    publication.publish_cards(
        world.session,
        ADMIN,
        base,
        [
            {
                "card_id": order["card_id"],
                "title": order["title"],
                "description": "Corrected by hand.",
                "tags": ["checked"],
                "review_by": "2027-06-30",
                "relations": [{"kind": "related", "card_key": "stock"}],
            }
        ],
    )

    again = _import(world, base, example())
    [entry] = [item for item in again["cards"] if item["card_key"] == "entity.order"]
    assert (entry["change"], entry["corrected_here"]) == ("changed", True)
    # A card people wrote themselves is no part of the description.
    assert "stock" not in _changes(again)
    publication.publish(world.session, ADMIN, base, again["draft_id"], 1)

    card = _read(world, base, "entity.order")
    assert card["description"].startswith("One order of one customer")
    assert (card["tags"], card["review_by"]) == (["checked"], "2027-06-30")
    assert stock in [link["title"] for link in card["relations"]]


def test_links_of_the_company_survive_an_import(world: World, base: str) -> None:
    raw = {"name": "Explained by", "reverse_name": "Explains", "meaning": "Where to read more"}
    create_kind(world.session, ADMIN, raw)
    _publish(world, base, example())
    order = _read(world, base, "entity.order")

    def write(title: str, *relations: dict, **card) -> None:
        card |= {"title": title, "description": "Text", "relations": list(relations)}
        publication.publish_cards(world.session, ADMIN, base, [card])

    write("Guide", card_key="guide")
    write("Order", {"kind": "Explained by", "card_key": "guide"}, card_id=order["card_id"])
    write("Note", {"kind": "Explained by", "card_id": order["card_id"]}, card_key="note")

    _publish(world, base, changed(example(), ORDER, "title: Order\n", "title: Sales order\n"))

    after = _read(world, base, "entity.order")
    assert after["title"] == "Sales order"
    links = {(link["relation"], link["title"]) for link in after["relations"]}
    assert {("Explained by", "Guide"), ("Explains", "Note")} <= links
    asked = {"card_id": after["card_id"], "kinds": ["Explained by"]}
    page = list_records(world.session, ASSISTANT, base, linked_to=asked)
    assert {row["title"] for row in page["cards"]} == {"Guide", "Note"}


# -- what the system no longer has -------------------------------------------------------


def test_a_missing_card_is_marked_and_left_to_its_owner(world: World, base: str) -> None:
    _publish(world, base, example())
    files = changed(_without(example(), CUSTOMER, RELATION), RULE, ", entity.customer]", "]")

    again = _import(world, base, files)
    assert _changes(again)["entity.customer"] == "absent"
    assert _changes(again)["relation.order-customer"] == "absent"
    publication.publish(world.session, ADMIN, base, again["draft_id"], 1)

    # It is not deleted: people see it with its mark, and assistants do not use it.
    shown = _cards(world, base)["entity.customer"]
    assert shown["notices"] == ["absent_from_system"]
    assert shown["standard"]["absent"] == MARKED
    assert set(_cards(world, base, review="absent")) == {
        "entity.customer",
        "relation.order-customer",
    }
    assert "entity.customer" not in _cards(world, base, ASSISTANT)
    found = search(world.session, VIEWER, "customer", embed=lambda *_: OFF)
    assert "entity.customer" not in {hit["card_key"] for hit in found["results"]}
    assert not any("entity.customer" in path for path in _exported(world, base))
    # The next import says the same and does not mark it a second time.
    assert _import(world, base, files)["draft_id"] is None

    # The owner keeps one of them.
    publication.publish_cards(
        world.session,
        ADMIN,
        base,
        [{**_text(shown), "card_id": shown["card_id"], "standard": {"absent": "kept"}}],
    )
    assert _changes(_import(world, base, files))["entity.customer"] == "kept"
    assert "entity.customer" in _cards(world, base, ASSISTANT)
    assert any("entity.customer" in path for path in _exported(world, base))

    # What is in the folder again loses its mark.
    _publish(world, base, example())
    assert _read(world, base, "relation.order-customer")["standard"]["absent"] == ""


def test_a_marked_card_does_not_come_back_through_its_links(world: World, base: str) -> None:
    _publish(world, base, example())
    order = _read(world, base, "entity.order")["card_id"]
    customer = _read(world, base, "entity.customer")["card_id"]
    guide = {"card_key": "guide", "title": "Guide to buyers", "description": "Text"}
    guide["relations"] = [{"kind": "related", "card_id": card} for card in (order, customer)]
    publication.publish_cards(world.session, ADMIN, base, [guide])
    _publish(
        world,
        base,
        changed(_without(example(), CUSTOMER, RELATION), RULE, ", entity.customer]", "]"),
    )

    def linked(who) -> set[str]:
        return {link["title"] for link in _read(world, base, "guide", who)["relations"]}

    # A person sees what is left to decide on; an assistant is not led to it.
    assert linked(ADMIN) == {"Order", "Customer"}
    assert linked(ASSISTANT) == {"Order"}
    asked = {"card_id": _read(world, base, "guide")["card_id"]}
    page = list_records(world.session, ASSISTANT, base, linked_to=asked)
    assert [row["title"] for row in page["cards"]] == ["Order"]
    for question, narrowed in (("buyers", {}), ("order", {"linked_to": asked})):
        found = search(world.session, ASSISTANT, question, embed=lambda *_: OFF, **narrowed)
        named = {hit["title"] for hit in found["results"]}
        named |= {link["title"] for hit in found["results"] for link in hit["relations"]}
        assert "Customer" not in named and "Order" in named


def _text(row: dict) -> dict:
    return {"title": row["title"], "description": row.get("description") or row["summary"]}


# -- one base, one system ----------------------------------------------------------------


def test_another_system_or_environment_needs_its_own_base(world: World, base: str) -> None:
    _publish(world, base, example())

    test = changed(example(), MANIFEST, "environment: production", "environment: test")
    refused = _import(world, base, test, save=False)
    assert not refused["ready"]
    assert [(item["field"], item["code"]) for item in refused["problems"]] == [
        ("environment", "second_system")
    ]
    with pytest.raises(ServiceValidationError):
        _import(world, base, test)
    assert _import(world, _base(world, "Test"), test)["draft_id"]

    other = changed(example(), SYSTEM, "key: system.quillmere-shop", "key: system.crm")
    other = {
        path.replace("quillmere-shop", "crm"): text.replace("system.quillmere-shop", "system.crm")
        for path, text in other.items()
    }
    assert _import(world, base, other, save=False)["problems"][0]["field"] == "system"


def test_a_base_of_another_kind_takes_no_description(world: World) -> None:
    general = _base(world, "Prices", "general")
    assert [
        item["code"] for item in _import(world, general, example(), save=False)["problems"]
    ] == ["not_a_system_base"]
    with pytest.raises(ServiceValidationError) as refused:
        draft_saving.save_draft(
            world.session,
            ADMIN,
            general,
            [
                {
                    "card_key": "entity.order",
                    "title": "Order",
                    "standard": {"fields": {}, "type": "entity"},
                }
            ],
        )
    assert ("cards[0].standard", "invalid") in _codes(refused)


# -- a draft of a description ------------------------------------------------------------


def test_a_folder_with_errors_is_shown_and_never_saved(world: World, base: str) -> None:
    files = changed(example(), ORDER, "stored_in: shop_reports, table orders\n", "")

    shown = _import(world, base, files, save=False)
    assert (shown["ready"], shown["cards"]) == (False, [])
    assert shown["problems"][0] == {
        "file": ORDER,
        "field": "stored_in",
        "code": "required",
        "level": "error",
        "message": shown["problems"][0]["message"],
    }
    with pytest.raises(ServiceValidationError) as refused:
        _import(world, base, files)
    assert _codes(refused) == {(f"{ORDER} stored_in", "required")}
    assert world.storage.t["drafts"] == {}


def test_the_next_import_takes_the_place_of_an_unfinished_one(world: World, base: str) -> None:
    first = _import(world, base, example(), who=OPERATOR)
    assert first["seen"]["draft"] == "none"
    preview = _import(world, base, example(), save=False, who=OPERATOR)
    waiting = {"draft_id": first["draft_id"], "revision": 1, "status": "open"}
    assert preview["seen"]["draft"] == waiting

    second = _import(world, base, example(), who=OPERATOR)

    [left] = drafts.list_drafts(world.session, OPERATOR, base)
    assert left["id"] == second["draft_id"] != first["draft_id"]
    # Somebody else's import is left alone.
    _import(world, base, example())
    assert len(drafts.list_drafts(world.session, OPERATOR, base)) == 1


def test_a_save_says_what_the_check_showed(world: World, base: str) -> None:
    files = example()
    with pytest.raises(ServiceValidationError) as refused:
        import_system(world.session, ADMIN, base, files=files, save=True)
    assert _codes(refused) == {("seen", "required")}
    assert world.storage.t["drafts"] == {}


@pytest.mark.parametrize("part", ["title", "text", "field", "manifest", "unchanged card"])
def test_another_folder_is_not_saved_with_this_check(world: World, base: str, part: str) -> None:
    published = example()
    _publish(world, base, published)
    checked = changed(published, ORDER, "title: Order\n", "title: Purchase\n")
    seen = _import(world, base, checked, save=False)["seen"]
    other = {
        "title": lambda: changed(checked, ORDER, "title: Purchase\n", "title: Sale\n"),
        "text": lambda: {**checked, ORDER: checked[ORDER].rstrip() + "\n\nOne more sentence.\n"},
        "field": lambda: changed(checked, ORDER, "shop_reports, table orders", "shop, table o"),
        "manifest": lambda: changed(checked, MANIFEST, "shop-folder of 2026-12-14", "another one"),
        "unchanged card": lambda: changed(checked, CUSTOMER, "title: Customer\n", "title: Buyer\n"),
    }[part]()

    with pytest.raises(ServiceConflictError) as refused:
        import_system(world.session, ADMIN, base, files=other, save=True, seen=seen)
    assert refused.value.payload["code"] == "knowledge_import_changed"
    assert refused.value.payload["changed"] == "folder"
    assert "not the one that was checked" in refused.value.message
    assert drafts.list_drafts(world.session, ADMIN, base) == []
    # A check from before the folder was compared cannot say what changed.
    del seen["folder"]
    with pytest.raises(ServiceConflictError) as unknown:
        import_system(world.session, ADMIN, base, files=other, save=True, seen=seen)
    assert unknown.value.payload["changed"] == "cards"


def test_the_same_folder_packed_in_another_way_is_saved(world: World, base: str) -> None:
    files = example()
    ways = [
        {"files": dict(reversed(files.items()))},
        {"archive": zipped(files)},
        {"archive": zipped(dict(reversed(files.items())), "copy/", year=2001)},
    ]
    shown = [import_system(world.session, ADMIN, base, **way)["seen"] for way in ways]
    assert shown[0] == shown[1] == shown[2]
    saved = import_system(world.session, ADMIN, base, **ways[2], save=True, seen=shown[0])
    assert saved["draft_id"]


def test_a_description_is_published_as_a_whole(world: World, base: str) -> None:
    draft_id = _import(world, base, example())["draft_id"]
    draft = drafts.get_draft(world.session, ADMIN, base, draft_id)
    assert [card["errors"] for card in draft["cards"]] == [[]] * 6
    assert draft["cards"][0]["content"]["standard"]["name"] == "Entity"

    with pytest.raises(ServiceConflictError) as refused:
        drafts.remove_from_draft(
            world.session, ADMIN, base, draft_id, [draft["cards"][0]["card_id"]]
        )
    assert refused.value.payload["code"] == "knowledge_description_whole"
    with pytest.raises(ServiceConflictError) as refused:
        publication.publish(
            world.session,
            ADMIN,
            base,
            draft_id,
            draft["revision"],
            card_ids=[draft["cards"][0]["card_id"]],
        )
    assert refused.value.payload["code"] == "knowledge_draft_whole"
    assert (draft["can_publish_part"], draft["can_remove_cards"]) == (False, False)


def test_of_a_description_an_assistant_wrote_cards_can_be_chosen(world: World, base: str) -> None:
    draft_id = _import(world, base, example())["draft_id"]
    world.storage.t["drafts"][draft_id]["arrived_via"] = "mcp"
    draft = drafts.get_draft(world.session, ADMIN, base, draft_id)
    assert (draft["can_publish_part"], draft["can_remove_cards"]) == (True, True)
    cards = {card["card_key"]: card["card_id"] for card in draft["cards"]}

    def publish(*keys: str):
        now = drafts.get_draft(world.session, ADMIN, base, draft_id)["revision"]
        chosen = [cards[key] for key in keys]
        return publication.publish(world.session, ADMIN, base, draft_id, now, card_ids=chosen)

    with pytest.raises(ServiceValidationError) as refused:
        publish("entity.customer")
    assert ("cards[entity.customer].standard.manifest", "required") in _codes(refused)
    # The rule names both entities, and one of them would stay behind.
    with pytest.raises(ServiceValidationError) as refused:
        publish("system.quillmere-shop", "rule.weekly-sales", "entity.customer")
    assert any(path.startswith("cards[rule.weekly-sales].") for path, _code in _codes(refused))
    assert world.storage.t["cards"] == {}

    publish("system.quillmere-shop", "entity.customer")
    assert set(world.storage.t["cards"]) == {
        cards["system.quillmere-shop"],
        cards["entity.customer"],
    }
    # The main card is published now, so the others follow it.
    publish(*(set(cards) - {"system.quillmere-shop", "entity.customer"}))
    assert set(world.storage.t["cards"]) == set(cards.values())


def test_a_described_card_is_checked_when_it_is_saved_and_published(
    world: World, base: str
) -> None:
    _publish(world, base, example())
    order = _read(world, base, "entity.order")

    def save(**standard):
        card = {**_text(order), "card_id": order["card_id"], "standard": standard}
        return publication.publish_cards(world.session, ADMIN, base, [card])

    with pytest.raises(ServiceValidationError) as refused:
        save(fields={"colour": "red", "statuses": [{"value": "1", "color": "x"}]})
    assert _codes(refused) == {
        ("cards[0].standard.colour", "unknown_field"),
        ("cards[0].standard.statuses[0].color", "unknown_field"),
    }
    with pytest.raises(ServiceValidationError) as refused:
        save(fields={"stored_in": None})
    assert _codes(refused) == {("cards[entity.order].standard.stored_in", "required")}
    with pytest.raises(ServiceValidationError) as refused:
        save(fields={"stored_in": "pass" + "word: hunter2024"})
    assert _codes(refused) == {("cards[0].standard.stored_in", "secret")}


def test_links_follow_the_values(world: World, base: str) -> None:
    _publish(world, base, example())
    rule = _read(world, base, "rule.weekly-sales")
    assert {(link["relation"], link["title"]) for link in rule["relations"]} == {
        ("related", "Order"),
        ("related", "Customer"),
    }

    files = changed(example(), RULE, "[entity.order, entity.customer]", "[entity.order]")
    _publish(world, base, files)

    links = _read(world, base, "rule.weekly-sales")["relations"]
    assert [link["title"] for link in links] == ["Order"]

    def name(key: str):
        card = {**_text(rule), "card_id": rule["card_id"]}
        card["standard"] = {"fields": {"entities": [{"entity": key}]}}
        return publication.publish_cards(world.session, ADMIN, base, [card])

    with pytest.raises(ServiceValidationError) as refused:
        name("entity.invoice")
    path = "cards[rule.weekly-sales].standard.entities[0].entity"
    assert _codes(refused) == {(path, "not_found")}


# -- an assistant with a connection ------------------------------------------------------


def test_an_assistant_saves_the_same_cards_through_its_own_tool(world: World, base: str) -> None:
    description = read_description(example())
    cards = [
        {
            "card_key": card.key,
            "title": card.title,
            "description": card.text,
            "standard": {
                "version": description.standard.id,
                "fields": card.values,
                **({"manifest": description.manifest} if card.key.startswith("system.") else {}),
            },
        }
        for card in description.cards
    ]
    entities = draft_saving.save_draft(world.session, ASSISTANT, base, cards[1:3])
    with pytest.raises(ServiceValidationError) as refused:
        publication.publish(world.session, ADMIN, base, entities.draft_id, 1)
    assert ("cards[entity.customer].standard.manifest", "required") in _codes(refused)

    rest = draft_saving.save_draft(
        world.session,
        ASSISTANT,
        base,
        [cards[0], *cards[3:]],
        draft_id=entities.draft_id,
        expected_revision=1,
    )
    publication.publish(world.session, ADMIN, base, entities.draft_id, rest.revision)

    # The folder and the tool give the same cards.
    assert set(_changes(_import(world, base, example())).values()) == {"unchanged"}


# -- reading -----------------------------------------------------------------------------


def test_readers_and_search_see_the_described_values(world: World, base: str) -> None:
    _publish(world, base, example())

    described = describe_base(world.session, VIEWER, base)["system"]
    assert described["manifest"]["environment"] == "production"
    [version] = described["standards"]
    entity = next(item for item in version["types"] if item["type"] == "entity")
    assert entity["fields"][0]["key"] == "stored_in"
    about = next(item for item in entity["fields"] if item["key"] == "sources")["fields"][2]
    assert about["option_labels"]["stored_in"] == "Where it is stored"

    assert set(_cards(world, base, entity_type="entity")) == {"entity.order", "entity.customer"}
    assert "Unit: Euro cents" in _read(world, base, "rule.weekly-sales")["fields_text"]
    found = search(world.session, VIEWER, "credit check", embed=lambda *_: OFF)["results"]
    assert found[0]["card_key"] == "entity.order"
    assert found[0]["standard"]["name"] == "Entity"
    text = export_base(world.session, ADMIN, base, "markdown")[2]
    assert "Multiplicity" not in text
    assert "How many: many to one" in text


# -- the archive -------------------------------------------------------------------------


def _zip(files: dict[str, str]) -> str:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, text in files.items():
            archive.writestr(path, text)
    return base64.b64encode(out.getvalue()).decode()


def test_systems_name_each_other_across_their_bases(world: World, base: str) -> None:
    """The other system is not described yet, and nobody is told that a base is closed."""
    _publish(world, base, example())
    [listed] = list_bases(world.session, VIEWER)
    card = get_card(world.session, VIEWER, base, listed["system_card"]["card_id"])
    assert listed["system_card"]["card_key"] == "system.quillmere-shop"
    [exchange] = card["standard"]["fields"]["exchanges"]
    assert (exchange["system"], exchange["field_here"]) == ("system.brindle-books", "orders.id")
    assert card["relations"] == []
    found = search(world.session, VIEWER, "Brindle", embed=lambda *_args: OFF, base_ids=[base])
    assert "system.quillmere-shop" in {hit["card_key"] for hit in found["results"]}

    raw = {"name": "Books", "audience": "administrators", "kind": "system"}
    books = create_base(world.session, ADMIN, raw)["id"]
    cards = {item["name"]: item["system_card"] for item in list_bases(world.session, ADMIN)}
    assert cards == {"Books": None, "The shop": listed["system_card"]}
    _publish(world, books, {k: v.replace("quillmere-shop", "books") for k, v in _books().items()})
    assert [item["id"] for item in list_bases(world.session, VIEWER)] == [base]
    assert get_card(world.session, VIEWER, base, card["card_id"]) == card


def test_a_place_to_look_at_needs_its_address(world: World, base: str) -> None:
    made = _import(world, base, example())
    [row] = [
        row
        for row in world.storage.draft_cards(made["draft_id"])
        if row["card_key"] == "system.quillmere-shop"
    ]
    manifest = {**row["standard_jsonb"]["manifest"], "studied_from": [{"kind": "file"}]}
    card = {"card_id": str(row["card_id"]), "standard": {"manifest": manifest}}
    saved = draft_saving.save_draft(
        world.session, ADMIN, base, [card], draft_id=made["draft_id"], expected_revision=1
    )
    with pytest.raises(ServiceValidationError) as refused:
        publication.publish(world.session, ADMIN, base, saved.draft_id, saved.revision)
    path = "cards[system.quillmere-shop].standard.manifest.studied_from[0].place"
    assert (path, "required") in _codes(refused)


def _books() -> dict[str, str]:
    files = example()
    return {path.replace("quillmere-shop", "books"): text for path, text in files.items()}


def test_an_archive_is_the_same_as_its_folder(world: World, base: str) -> None:
    archive = _zip({f"shop/{path}": text for path, text in example().items()} | {"shop/a.sql": "x"})
    result = import_system(world.session, ADMIN, base, archive=archive)
    assert result["ready"]
    assert len(result["cards"]) == 6


@pytest.mark.parametrize(
    "archive",
    ["not base64", base64.b64encode(b"not a zip").decode(), _zip({"a.md": "x" * 900_000})],
)
def test_a_broken_or_huge_archive_is_refused(world: World, base: str, archive: str) -> None:
    with pytest.raises(ServiceValidationError) as refused:
        import_system(world.session, ADMIN, base, archive=archive)
    assert refused.value.payload["code"] == "knowledge_import_invalid"


def test_a_viewer_cannot_import(world: World, base: str) -> None:
    with pytest.raises(ServiceError):
        _import(world, base, example(), save=False, who=VIEWER)


def test_a_base_without_a_description_has_no_folder(world: World, base: str) -> None:
    with pytest.raises(ServiceValidationError):
        export_base(world.session, ADMIN, base, "folder")


def test_an_imported_folder_waits_beside_the_list_and_an_assistants_cards_in_it(
    world: World, base: str
) -> None:
    draft_id = _import(world, base, example())["draft_id"]
    show = lambda: work_list.list_with_drafts(world.session, ADMIN, base)["cards"]  # noqa: E731
    [waiting] = drafts.list_drafts(world.session, ADMIN, base)
    assert (waiting["whole"], show()) == (True, [])
    world.storage.t["drafts"][draft_id]["arrived_via"] = "mcp"
    [waiting] = drafts.list_drafts(world.session, ADMIN, base)
    assert (waiting["whole"], len(show())) == (False, waiting["card_count"])
    # The cards name each other, and each finds the others in the draft.
    assert not any(card["draft"]["incomplete"] for card in show())
