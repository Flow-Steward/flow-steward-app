"""Categories and tags an administrator manages, for everything that writes cards: people,
an earlier revision, a draft that waits, and another system."""

from __future__ import annotations

import pytest

from core.application.knowledge_base import draft_saving, drafts, publication, taxonomy, types
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.labels import LabelRules, initial
from core.application.knowledge_base.queries import card_history, describe_base, get_card
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceValidationError,
)
from tests.unit.knowledge_base.knowledge_world import World, person, token_of
from tests.unit.knowledge_base.test_sync import Source, hotel, source

__all__ = ["source"]
ADMIN, OPERATOR = person("anna"), person("oleg")


class Shop:
    """A base with two types. Only services are filed under the tree "Work"."""

    def __init__(self) -> None:
        self.world = World()
        self.base = create_base(
            self.world.session, ADMIN, {"name": "Shop", "audience": "all_employees"}
        )["id"]
        self.service, self.product = (
            types.create_type(self.world.session, ADMIN, self.base, {"name": name})["id"]
            for name in ("Service", "Product")
        )
        self.revision = 0
        self.tree = self.change("group", "Work", type_ids=[self.service])["groups"][-1]["id"]

    def change(self, kind: str, name: str, *, scope=ADMIN, **change) -> dict:
        data = taxonomy.change_taxonomy(
            self.world.session,
            scope,
            self.base,
            revision=self.revision,
            kind=kind,
            name=name,
            **change,
        )
        self.revision = data["revision"]
        return data

    def category(self, name: str, **change) -> dict:
        return self.change("category", name, group_id=self.tree, **change)

    def publish(self, **card) -> str:
        card = {"title": "Roof", "description": "Repair", "entity_type": self.service, **card}
        done = publication.publish_cards(self.world.session, ADMIN, self.base, [card])
        return done.cards[0]["card_id"]

    def draft(self, **card) -> str:
        card = {"title": "Roof", "description": "Repair", **card}
        return draft_saving.save_draft(self.world.session, OPERATOR, self.base, [card]).draft_id

    def card(self, card_id: str) -> dict:
        return get_card(self.world.session, ADMIN, self.base, card_id)

    def terms(self) -> list[str]:
        groups = describe_base(self.world.session, ADMIN, self.base)["taxonomy"]["groups"]
        return next(group["terms"] for group in groups if group["id"] == self.tree)


@pytest.fixture
def shop() -> Shop:
    return Shop()


def _codes(refused) -> set[str]:
    return {error["code"] for error in refused.value.payload["errors"]}


def _give_tree_to_products(shop: Shop) -> None:
    shop.change("group", "Work", group_id=shop.tree, type_ids=[shop.product])


def test_a_card_is_still_edited_after_its_tree_went_to_another_type(shop: Shop) -> None:
    shop.category("Roofs")
    shop.category("Walls")
    card = shop.publish(categories=["Roofs"])
    _give_tree_to_products(shop)

    shop.publish(card_id=card, description="Repair in a day")
    assert (shop.card(card)["description"], shop.card(card)["categories"]) == (
        "Repair in a day",
        ["Roofs"],
    )
    waiting = shop.draft(card_id=card, title="Roofs and gutters")
    [row] = drafts.get_draft(shop.world.session, OPERATOR, shop.base, waiting)["cards"]
    assert row["errors"] == []
    publication.publish(shop.world.session, ADMIN, shop.base, waiting, 1)

    # Nothing new is filed there, neither in this card nor in another one.
    for refused_card in (
        {"card_id": card, "categories": ["Roofs", "Walls"]},
        {"categories": ["Roofs"]},
    ):
        with pytest.raises(ServiceValidationError) as refused:
            shop.publish(**refused_card)
        assert _codes(refused) == {"unknown_category"}


def test_another_type_files_the_card_anew(shop: Shop) -> None:
    shop.category("Roofs")
    card = shop.publish(categories=["Roofs"])
    with pytest.raises(ServiceValidationError) as refused:
        shop.publish(card_id=card, entity_type=shop.product)
    assert _codes(refused) == {"unknown_category"}
    shop.publish(card_id=card, entity_type=shop.product, categories=[])
    assert shop.card(card)["categories"] == []


def test_an_earlier_revision_returns_without_the_labels_that_are_gone(shop: Shop) -> None:
    shop.category("Roofs")
    shop.category("Walls")
    shop.change("tag", "Summer")
    card = shop.publish(categories=["Roofs", "Walls"], tags=["Summer"])
    shop.category("Facades", old="Walls")
    shop.publish(card_id=card, title="New", categories=[], tags=[])
    shop.change("tag", "Summer", operation="delete")

    publication.restore(shop.world.session, ADMIN, shop.base, card, 1)

    now = shop.card(card)
    assert (now["title"], now["categories"], now["tags"]) == ("Roof", ["Roofs"], [])
    first = card_history(shop.world.session, ADMIN, shop.base, card)["revisions"][-1]
    assert first["content"]["categories"] == ["Roofs", "Walls"]


def test_an_unpublished_card_can_be_published_again_after_its_category_is_gone(shop: Shop) -> None:
    shop.category("Roofs")
    card = shop.publish(categories=["Roofs"])
    publication.unpublish(shop.world.session, ADMIN, shop.base, card)
    shop.category("Roofs", operation="delete")
    publication.restore(shop.world.session, ADMIN, shop.base, card)
    assert (shop.card(card)["title"], shop.card(card)["categories"]) == ("Roof", [])


def test_a_rename_leaves_waiting_drafts_without_a_conflict(shop: Shop) -> None:
    """Also one in which the category was replaced already: the card has a new revision."""
    shop.category("Roofs")
    shop.category("Walls")
    card = shop.publish(categories=["Roofs"])
    same = shop.draft(card_id=card, title="Same category")
    other = shop.draft(card_id=card, title="Another category", categories=["Walls"])

    shop.category("Roofing", old="Roofs")

    seen = {}
    for draft_id in (same, other):
        [row] = drafts.get_draft(shop.world.session, OPERATOR, shop.base, draft_id)["cards"]
        seen[row["content"]["title"]] = (row["conflict"], row["content"]["categories"])
    assert seen == {
        "Same category": (False, ["Roofing"]),
        "Another category": (False, ["Walls"]),
    }


def test_a_rename_needs_the_right_to_publish(shop: Shop) -> None:
    shop.category("Roofs")
    card = shop.publish(categories=["Roofs"])
    assistant = token_of(ADMIN)
    limited = assistant.model_copy(
        update={"token_scopes": assistant.token_scopes - {"knowledge.publish"}}
    )
    with pytest.raises(ServiceForbiddenError):
        shop.category("Roofing", old="Roofs", scope=limited)
    assert (shop.card(card)["revision"], shop.terms()) == (1, ["Roofs"])
    # It may add one, which changes no card.
    shop.category("Walls", scope=limited)
    shop.category("Roofing", old="Roofs", scope=assistant)
    assert shop.card(card)["categories"] == ["Roofing"]


def test_one_word_in_two_spellings_is_one_term() -> None:
    names = [{"name": name} for name in ("Sale", "sale", "Winter")]
    assert initial({}, names, names)["tags"] == ["Sale", "Winter"]
    assert initial({}, names, names)["groups"][0]["terms"] == ["Sale", "Winter"]


def test_a_label_is_stored_as_the_vocabulary_writes_it(shop: Shop) -> None:
    shop.category("Roofs")
    shop.change("tag", "Sale")
    card = shop.publish(categories=["roofs"], tags=["SALE"])
    assert (shop.card(card)["categories"], shop.card(card)["tags"]) == (["Roofs"], ["Sale"])


@pytest.mark.parametrize(
    "change",
    [
        {"name": "Roofs / Flat", "old": "Roofs"},
        {"name": "Missing / Flat"},
        {"name": "ROOFS"},
        {"name": "Walls", "old": "Missing"},
        {"name": "x" * 201},
        {"name": "y" * 199, "old": "Roofs"},
        {"name": "Walls", "target_group_id": "default"},
        {"name": "Roofs", "operation": "delete", "target_group_id": "default"},
    ],
)
def test_a_term_that_cannot_be_is_refused(shop: Shop, change: dict) -> None:
    shop.category("Roofs")
    shop.category("Roofs / Steep")
    with pytest.raises(ServiceValidationError):
        shop.category(**change)
    assert shop.terms() == ["Roofs", "Roofs / Steep"]


def test_a_branch_moves_and_goes_as_a_whole(shop: Shop) -> None:
    for name in ("Roofs", "Roofs / Flat", "Roofs / Flat / Green", "Roofs2"):
        shop.category(name)
    other = shop.change("group", "Other", type_ids=[shop.service])["groups"][-1]["id"]
    data = shop.category("Roofs", old="Roofs", target_group_id=other)
    assert shop.terms() == ["Roofs2"]
    assert data["groups"][-1]["terms"] == ["Roofs", "Roofs / Flat", "Roofs / Flat / Green"]
    data = shop.change("category", "Roofs / Flat", group_id=other, operation="delete")
    assert data["groups"][-1]["terms"] == ["Roofs"]


def test_a_returned_draft_keeps_its_terms_too(shop: Shop) -> None:
    shop.category("Roofs")
    waiting = shop.draft(entity_type=shop.service, categories=["Roofs"])
    session = shop.world.session
    drafts.submit_draft(session, OPERATOR, shop.base, waiting, expected_revision=1)
    drafts.return_draft(session, ADMIN, shop.base, waiting, comment="Why?", expected_revision=1)
    with pytest.raises(ServiceConflictError) as refused:
        shop.category("Roofs", operation="delete")
    assert refused.value.payload["code"] == "knowledge_taxonomy_in_use"


def test_starting_categories_follow_a_rename_and_a_deletion(shop: Shop) -> None:
    rows = shop.world.storage.t["bases"][shop.base]
    rows["starting_categories"] = ["Roofs", "Roofs / Flat", "Walls"]
    for name in ("Roofs", "Roofs / Flat", "Walls"):
        shop.category(name)
    shop.category("Tops", old="Roofs")
    assert rows["starting_categories"] == ["Tops", "Tops / Flat", "Walls"]
    shop.category("Tops", operation="delete")
    assert rows["starting_categories"] == ["Walls"]


def test_labels_nobody_manages_are_free() -> None:
    rules = LabelRules({"taxonomy_jsonb": {"tags_managed": True, "tags": ["Sale"], "groups": []}})
    assert rules.problems(None, {"categories": ["Anything"], "tags": ["Sale"]}) == []
    [problem] = rules.problems(None, {"categories": ["Anything"], "tags": ["Other"]})
    assert (problem.path, problem.code) == ("tags", "unknown_tag")


def test_an_unknown_label_of_a_source_does_not_stop_the_other_values(source: Source) -> None:
    session, base = source.world.session, source.base
    source.rows = [hotel(1, area="Sea", mark="new"), hotel(2, area="Forest", mark="NEW")]
    source.save["card"] = {**source.save["card"], "categories": "area", "tags": "mark"}
    change = lambda revision, kind, name, **more: taxonomy.change_taxonomy(  # noqa: E731
        session, ADMIN, base, revision=revision, kind=kind, name=name, **more
    )
    change(0, "category", "Sea", group_id="default")
    change(1, "tag", "New")

    done = source.run()

    assert done["counts"]["new"] == 2
    cards = {
        title: get_card(session, ADMIN, base, source.card_id(title)) for title in source.cards()
    }
    assert {title: card["categories"] for title, card in cards.items()} == {
        "Hotel 1": ["Sea"],
        "Hotel 2": [],
    }
    assert {tuple(card["tags"]) for card in cards.values()} == {("New",)}

    # Renamed here, and the source still says the old name: the card keeps the new one.
    change(2, "category", "Seaside", group_id="default", old="Sea")
    source.publishes = False
    source.rows[0] = hotel(1, area="Sea", mark="new", price_eur=5)
    saved = source.run()
    assert saved["unknown_labels"] == ["Sea"]
    source.step("publish", {"saved": saved}, draft="state.saved")
    card = get_card(session, ADMIN, base, source.card_id("Hotel 1"))
    assert (card["fields"]["price"], card["categories"]) == (5, ["Seaside"])


def test_a_record_that_comes_back_leaves_a_deleted_category(source: Source) -> None:
    session, base = source.world.session, source.base
    source.rows = [hotel(number, area="Sea") for number in range(1, 11)]
    source.save["card"] = {**source.save["card"], "categories": "area"}
    taxonomy.change_taxonomy(
        session, ADMIN, base, revision=0, kind="category", name="Sea", group_id="default"
    )
    source.run()
    gone = source.rows.pop(4)
    source.run()
    for title in source.cards():
        card = {"card_id": source.card_id(title), "title": title, "categories": []}
        publication.publish_cards(session, ADMIN, base, [card])
    taxonomy.change_taxonomy(
        session,
        ADMIN,
        base,
        revision=1,
        kind="category",
        name="Sea",
        group_id="default",
        operation="delete",
    )
    source.rows.append(gone)
    source.run()
    assert get_card(session, ADMIN, base, source.card_id("Hotel 5"))["categories"] == []


# -- a taxonomy that serves types of other bases -------------------------------------------


@pytest.fixture
def shared(shop):
    """A second base whose Tour takes the taxonomy of the shop."""
    session = shop.world.session
    other = create_base(session, ADMIN, {"name": "Travel", "audience": "all_employees"})["id"]
    tour, guide = (
        types.create_type(session, ADMIN, other, {"name": name})["id"] for name in ("Tour", "Guide")
    )
    shop.category("Roofs")
    shop.category("Roofs / Flat")
    entry = {"base_id": shop.base, "revision": shop.revision, "ids": [shop.tree]}
    _assign_tour(shop, other, tour, entry)
    shop.revision += 1
    shop.other, shop.tour, shop.guide = other, tour, guide
    return shop


def _assign_tour(shop, other: str, tour: str, *entries: dict) -> None:
    listed = describe_base(shop.world.session, ADMIN, other)["types"]
    revision = next(item["revision"] for item in listed if item["id"] == tour)
    raw = {"name": "Tour", "revision": revision, "taxonomies": list(entries)}
    types.update_type(shop.world.session, ADMIN, other, tour, raw)


def _file(shop, type_id: str, *categories: str) -> str:
    card = {
        "title": "Trip",
        "description": "Day",
        "entity_type": type_id,
        "categories": categories,
    }
    done = publication.publish_cards(shop.world.session, ADMIN, shop.other, [card])
    return done.cards[0]["card_id"]


def _manage_other(shop) -> None:
    """From now on the other base accepts only the categories it is given."""
    taxonomy.change_taxonomy(
        shop.world.session,
        ADMIN,
        shop.other,
        revision=0,
        kind="category",
        group_id="default",
        name="Own",
    )


def test_a_type_uses_a_taxonomy_of_another_base(shared) -> None:
    session = shared.world.session
    view = describe_base(session, OPERATOR, shared.other)["taxonomy"]
    [seen] = [group for group in view["groups"] if group.get("shared")]
    # The reader learns the choices, and nothing about the types of the other base.
    assert seen == {
        "id": f"{shared.base}:{shared.tree}",
        "name": "Work",
        "type_ids": [shared.tour],
        "terms": ["Roofs", "Roofs / Flat"],
        "shared": True,
    }
    [own] = [
        g for g in describe_base(session, ADMIN, shared.base)["taxonomy"]["groups"] if g["name"]
    ]
    assert own["type_ids"] == [shared.service]
    _manage_other(shared)
    _file(shared, shared.tour, "Roofs / Flat")
    _file(shared, shared.tour, "Own")
    with pytest.raises(ServiceValidationError):
        _file(shared, shared.guide, "Roofs")


def test_a_renamed_category_changes_in_every_base_that_uses_it(shared) -> None:
    session = shared.world.session
    _manage_other(shared)
    here, there = shared.publish(categories=["Roofs / Flat"]), _file(shared, shared.tour, "Roofs")
    draft = draft_saving.save_draft(
        session,
        OPERATOR,
        shared.other,
        [
            {
                "title": "Walk",
                "description": "Hour",
                "entity_type": shared.tour,
                "categories": ["Roofs / Flat"],
            }
        ],
    ).draft_id
    shared.category("Covers", old="Roofs")
    assert shared.card(here)["categories"] == ["Covers / Flat"]
    assert get_card(session, ADMIN, shared.other, there)["categories"] == ["Covers"]
    [card] = drafts.get_draft(session, OPERATOR, shared.other, draft)["cards"]
    assert card["content"]["categories"] == ["Covers / Flat"]


def test_a_rename_leaves_a_category_of_the_same_name_from_another_taxonomy(shared) -> None:
    session = shared.world.session
    taxonomy.change_taxonomy(
        session,
        ADMIN,
        shared.other,
        revision=0,
        kind="category",
        group_id="default",
        name="Roofs",
    )
    guide, tour = _file(shared, shared.guide, "Roofs"), _file(shared, shared.tour, "Roofs")
    shared.category("Covers", old="Roofs")
    # Both are still under "Roofs" of their own base.
    for card in (guide, tour):
        assert get_card(session, ADMIN, shared.other, card)["categories"] == ["Roofs"]


def test_a_category_used_in_another_base_is_not_deleted(shared) -> None:
    _manage_other(shared)
    _file(shared, shared.tour, "Roofs")
    for kind, name in (("category", "Roofs"), ("group", "Work")):
        with pytest.raises(ServiceConflictError) as refused:
            shared.change(kind, name, group_id=shared.tree, operation="delete")
        assert refused.value.payload["code"] == "knowledge_taxonomy_in_use"
    shared.category("Roofs / Flat", operation="delete")


def test_a_type_named_by_a_taxonomy_of_another_base_is_not_deleted(shared) -> None:
    with pytest.raises(ServiceConflictError):
        types.delete_type(shared.world.session, ADMIN, shared.other, shared.tour)
    entry = {"base_id": shared.base, "revision": shared.revision, "ids": []}
    _assign_tour(shared, shared.other, shared.tour, entry)
    types.delete_type(shared.world.session, ADMIN, shared.other, shared.tour)
    groups = describe_base(shared.world.session, ADMIN, shared.base)["taxonomy"]["groups"]
    assert [group["type_ids"] for group in groups if group["name"]] == [[shared.service]]


def test_types_of_other_bases_stand_beside_all_types_of_the_own(shared) -> None:
    session = shared.world.session
    data = shared.change(
        "group", "Work", group_id=shared.tree, all_types=True, type_ids=[shared.tour]
    )
    [group] = [item for item in data["groups"] if item["id"] == shared.tree]
    assert (group["type_ids"], group["all_types"]) == ([shared.tour], True)
    shared.publish(entity_type=shared.product, categories=["Roofs"])
    # Without the type of the other base it is what it was: all types of its own.
    _assign_tour(
        shared,
        shared.other,
        shared.tour,
        {"base_id": shared.base, "revision": shared.revision, "ids": []},
    )
    shared.revision += 1
    [own] = [
        g for g in describe_base(session, ADMIN, shared.base)["taxonomy"]["groups"] if g["name"]
    ]
    assert own["type_ids"] == []
    assert not any(
        group.get("shared")
        for group in describe_base(session, ADMIN, shared.other)["taxonomy"]["groups"]
    )
    for wrong in (
        {"all_types": True, "type_ids": [shared.service]},
        {"all_bases": True, "type_ids": [shared.tour]},
        {"all_bases": True, "all_types": True},
        {},
    ):
        with pytest.raises(ServiceValidationError):
            shared.change("group", "Work", group_id=shared.tree, **wrong)


def test_a_taxonomy_of_all_types_reaches_every_base(shared) -> None:
    session = shared.world.session
    _manage_other(shared)
    shared.change("group", "Work", group_id=shared.tree, all_bases=True)
    card = _file(shared, shared.guide, "Roofs")
    shared.category("Covers", old="Roofs")
    assert get_card(session, ADMIN, shared.other, card)["categories"] == ["Covers"]
    # A type takes it for itself only when that is confirmed.
    entry = {"base_id": shared.base, "revision": shared.revision, "ids": [shared.tree]}
    with pytest.raises(ServiceValidationError):
        _assign_tour(shared, shared.other, shared.tour, entry)
    _assign_tour(shared, shared.other, shared.tour, {**entry, "restrict_ids": [shared.tree]})
    with pytest.raises(ServiceValidationError):
        _file(shared, shared.guide, "Covers / Flat")
    _file(shared, shared.tour, "Covers / Flat")


def test_a_stale_or_doubled_selection_saves_nothing(shared) -> None:
    entry = {"base_id": shared.base, "revision": shared.revision - 1, "ids": []}
    with pytest.raises(ServiceConflictError):
        _assign_tour(shared, shared.other, shared.tour, entry)
    current = {**entry, "revision": shared.revision}
    for wrong in ([current, current], [{**current, "base_id": "nowhere"}]):
        with pytest.raises(ServiceValidationError):
            _assign_tour(shared, shared.other, shared.tour, *wrong)
