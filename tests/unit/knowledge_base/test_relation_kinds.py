"""Kinds of links a company defines itself (ADR 0086 §5)."""

from __future__ import annotations

import pytest

from core.application.knowledge_base import publication
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.draft_saving import save_draft
from core.application.knowledge_base.drafts import get_draft
from core.application.knowledge_base.export import export_base
from core.application.knowledge_base.following import link_targets
from core.application.knowledge_base.proposal_review import decide_kind
from core.application.knowledge_base.queries import describe_base, get_card
from core.application.knowledge_base.relation_kinds import (
    create_kind,
    delete_kind,
    list_kinds,
    update_kind,
)
from core.application.knowledge_base.types import create_type, delete_type
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from tests.unit.knowledge_base.knowledge_world import World, person

ADMIN, OPERATOR, VIEWER = person("anna"), person("oleg"), person("vera")
FIXED_WITH = {
    "name": "Usually fixed with",
    "reverse_name": "Fixes",
    "meaning": "The screw our workshop normally takes for this board",
}


@pytest.fixture
def world() -> World:
    return World()


def _base(world: World, name: str = "Workshop", audience: str = "all_employees") -> str:
    return create_base(world.session, ADMIN, {"name": name, "audience": audience})["id"]


def _publish(world: World, base: str, title: str, who=ADMIN, **card) -> str:
    raw = {"title": title, "description": "Text", **card}
    return publication.publish_cards(world.session, who, base, [raw]).cards[0]["card_id"]


def _link(kind: str, card_id: str) -> dict:
    return {"relations": [{"kind": kind, "card_id": card_id}]}


def _refused(world: World, base: str, who=ADMIN, **card) -> dict:
    with pytest.raises(ServiceValidationError) as refused:
        save_draft(world.session, who, base, [{"title": "Oak board", **card}])
    [error] = refused.value.payload["errors"]
    return error


def test_a_kind_reads_differently_from_each_card(world) -> None:
    kind = create_kind(world.session, ADMIN, FIXED_WITH)
    base = _base(world)
    screw = _publish(world, base, "Screw 4x40")
    # An assistant writes the name; the card keeps the ID.
    board = _publish(world, base, "Oak board", **_link("usually FIXED with", screw))
    [link] = get_card(world.session, VIEWER, base, board)["relations"]
    assert (link["relation"], link["kind"], link["direction"]) == (
        "Usually fixed with",
        kind["kind"],
        "out",
    )
    [back] = get_card(world.session, VIEWER, base, screw)["relations"]
    assert (back["relation"], back["direction"], back["title"]) == ("Fixes", "in", "Oak board")
    _name, _media, text = export_base(world.session, VIEWER, base, "markdown")
    assert text.count("Usually fixed with: Screw 4x40") == 1 and "Fixes" not in text


def test_an_unknown_kind_is_an_error_that_names_the_known_ones(world) -> None:
    create_kind(world.session, ADMIN, FIXED_WITH)
    base = _base(world)
    screw = _publish(world, base, "Screw")
    error = _refused(world, base, OPERATOR, **_link("Glued with", screw))
    assert (error["path"], error["code"]) == ("cards[0].relations[0].kind", "not_found")
    assert "“Usually fixed with”" in error["message"] and "contradicts" in error["message"]
    assert len(list_kinds(world.session, ADMIN)["kinds"]) == 5


def test_renaming_loses_no_link_and_changes_no_card(world) -> None:
    kind = create_kind(world.session, ADMIN, FIXED_WITH)
    base = _base(world)
    screw = _publish(world, base, "Screw")
    board = _publish(world, base, "Oak board", **_link(kind["kind"], screw))
    change = {"revision": kind["revision"], "name": "Goes with"}
    renamed = update_kind(world.session, ADMIN, kind["kind"], change)
    assert (renamed["name"], renamed["meaning"]) == ("Goes with", FIXED_WITH["meaning"])
    view = get_card(world.session, VIEWER, base, board)
    assert view["relations"][0]["relation"] == "Goes with"
    same = {"card_id": board, "title": "Oak board", "description": "Text"}
    done = publication.publish_cards(
        world.session, ADMIN, base, [{**same, **_link("Goes with", screw)}]
    )
    assert done.cards[0]["change"] == "unchanged"
    with pytest.raises(ServiceConflictError) as stale:
        update_kind(world.session, ADMIN, kind["kind"], change)
    assert stale.value.payload["code"] == "knowledge_relation_kind_changed"


def test_a_used_kind_is_hidden_not_deleted(world) -> None:
    kind = create_kind(world.session, ADMIN, FIXED_WITH)
    base = _base(world)
    screw = _publish(world, base, "Screw")
    board = _publish(world, base, "Oak board", **_link(kind["kind"], screw))
    with pytest.raises(ServiceConflictError) as refused:
        delete_kind(world.session, ADMIN, kind["kind"])
    assert refused.value.payload["cards"] == 1
    update_kind(world.session, ADMIN, kind["kind"], {"revision": 1, "hidden": True})
    assert _refused(world, base, **_link(kind["kind"], screw))["code"] == "hidden"
    # The card that has it keeps it, also when the card is written again.
    _publish(world, base, "Oak board", card_id=board, **_link(kind["kind"], screw))
    assert get_card(world.session, VIEWER, base, board)["relations"][0]["title"] == "Screw"
    # Taken out of the card, it is still in an older version.
    _publish(world, base, "Oak board", card_id=board, relations=[])
    with pytest.raises(ServiceConflictError):
        delete_kind(world.session, ADMIN, kind["kind"])
    unused = create_kind(world.session, ADMIN, {"name": "Glued with", "meaning": "Glue"})
    delete_kind(world.session, ADMIN, unused["kind"])
    with pytest.raises(ServiceNotFoundError):
        delete_kind(world.session, ADMIN, unused["kind"])


def test_the_four_built_in_kinds_stay(world) -> None:
    kinds = list_kinds(world.session, VIEWER)["kinds"]
    assert [kind["kind"] for kind in kinds] == ["applies_to", "part_of", "contradicts", "related"]
    assert all(kind["built_in"] and kind["meaning"] for kind in kinds)
    for attempt in (
        lambda: delete_kind(world.session, ADMIN, "related"),
        lambda: update_kind(world.session, ADMIN, "related", {"revision": 0, "hidden": True}),
    ):
        with pytest.raises(ServiceConflictError) as refused:
            attempt()
        assert refused.value.payload["code"] == "knowledge_relation_kind_built_in"


@pytest.mark.parametrize(
    ("raw", "path", "code"),
    [
        ({"meaning": "x"}, "name", "required"),
        ({"name": "Suits"}, "meaning", "required"),
        ({"name": "Part of", "meaning": "x"}, "name", "duplicate"),
        (
            {"name": "Suits", "reverse_name": "has_part", "meaning": "x"},
            "reverse_name",
            "duplicate",
        ),
        ({"name": "USUALLY FIXED WITH", "meaning": "x"}, "name", "duplicate"),
        ({"name": "Suits", "meaning": "x", "to_types": ["t9"]}, "to_types", "not_found"),
        ({"name": "Suits", "meaning": "x", "condition": "age"}, "condition", "unknown_field"),
    ],
)
def test_a_wrong_kind_is_refused_by_the_name_of_its_field(world, raw, path, code) -> None:
    create_kind(world.session, ADMIN, FIXED_WITH)
    with pytest.raises(ServiceValidationError) as refused:
        create_kind(world.session, ADMIN, raw)
    assert [(e["path"], e["code"]) for e in refused.value.payload["errors"]] == [(path, code)]


def test_a_kind_connects_the_chosen_types(world) -> None:
    base, away = _base(world), _base(world, "Screws")
    board = create_type(world.session, ADMIN, base, {"name": "Board"})["id"]
    screw = create_type(world.session, ADMIN, away, {"name": "Screw"})["id"]
    kind = create_kind(
        world.session, ADMIN, {**FIXED_WITH, "from_types": [board], "to_types": [screw]}
    )
    assert kind["to_types"] == [
        {"id": screw, "name": "Screw", "base_id": away, "base_name": "Screws"}
    ]
    fits = _publish(world, away, "Screw 4x40", entity_type="Screw")
    other = _publish(world, base, "Screwdriver")
    # Only fitting cards are offered, from every base; without a kind, any card.
    offered = link_targets(world.session, OPERATOR, base, kind["kind"], "screw")["cards"]
    assert [card["card_id"] for card in offered] == [fits]
    assert len(link_targets(world.session, OPERATOR, base, "related", "screw")["cards"]) == 2
    _publish(world, base, "Oak board", entity_type="Board", **_link(kind["kind"], fits))
    error = _refused(world, base, entity_type="Board", **_link(kind["kind"], other))
    assert error["code"] == "wrong_type" and "leads to a card of the type Screw" in error["message"]
    error = _refused(world, base, **_link(kind["kind"], fits))
    assert "starts from a card of the type Board" in error["message"]


def test_both_ends_may_come_in_one_draft(world) -> None:
    base = _base(world)
    screw = create_type(world.session, ADMIN, base, {"name": "Screw"})["id"]
    create_kind(world.session, ADMIN, {**FIXED_WITH, "to_types": [screw]})
    cards = [
        {"title": "Oak", "relations": [{"kind": "Usually fixed with", "card_key": "s"}]},
        {"title": "Screw 4x40", "card_key": "s", "entity_type": "Screw"},
    ]
    draft = save_draft(world.session, OPERATOR, base, cards)
    view = get_draft(world.session, OPERATOR, base, draft.draft_id)
    links = [link for card in view["cards"] for link in card["content"]["relations"]]
    assert [(link["relation"], link["title"]) for link in links] == [
        ("Usually fixed with", "Screw 4x40")
    ]


def test_a_type_that_is_gone_asks_for_nothing(world) -> None:
    base = _base(world)
    gone = create_type(world.session, ADMIN, base, {"name": "Nail"})["id"]
    kind = create_kind(world.session, ADMIN, {**FIXED_WITH, "to_types": [gone]})
    screw = _publish(world, base, "Screw")
    assert _refused(world, base, **_link(kind["kind"], screw))["code"] == "wrong_type"
    delete_type(world.session, ADMIN, base, gone)
    _publish(world, base, "Oak board", **_link(kind["kind"], screw))


def test_a_kind_between_closed_types_is_not_mentioned(world) -> None:
    opened, closed = _base(world), _base(world, "Costs", "administrators")
    margin = create_type(world.session, ADMIN, closed, {"name": "Margin"})["id"]
    create_kind(
        world.session,
        ADMIN,
        {"name": "Earns", "meaning": "What we earn on it", "to_types": [margin]},
    )
    card = _publish(world, opened, "Oak board")
    assert "Earns" in repr(describe_base(world.session, ADMIN, opened))
    for who in (OPERATOR, VIEWER):
        assert "Earns" not in repr(describe_base(world.session, who, opened))
        assert "Earns" not in repr(list_kinds(world.session, who))
    error = _refused(world, opened, OPERATOR, **_link("Earns", card))
    assert error["code"] == "not_found" and "Margin" not in error["message"]


def test_only_an_administrator_defines_kinds(world) -> None:
    kind = create_kind(world.session, ADMIN, FIXED_WITH)
    for who in (OPERATOR, VIEWER):
        for attempt in (
            lambda who=who: create_kind(world.session, who, {"name": "Suits", "meaning": "x"}),
            lambda who=who: update_kind(world.session, who, kind["kind"], {"revision": 1}),
            lambda who=who: delete_kind(world.session, who, kind["kind"]),
        ):
            with pytest.raises(ServiceForbiddenError):
                attempt()
        seen = list_kinds(world.session, who)
        assert "types" not in seen and "link_count" not in seen["kinds"][-1]


PROPOSED = {"name": "Suits", "reverse_name": "Good choices", "meaning": "A good choice for it"}
WALK = [
    {"title": "Pensioners", "description": "A group", "card_key": "group"},
    {
        "title": "Promenade",
        "description": "Two flat kilometres",
        "card_key": "walk",
        "relations": [{"kind": "suits", "card_key": "group"}],
    },
]


def _propose(world: World, base: str, who=OPERATOR, cards=WALK, kinds=(PROPOSED,), **more):
    raw = {"relation_kinds": list(kinds)}
    return save_draft(world.session, who, base, cards, proposals=raw, **more)


def _publish_draft(world: World, base: str, draft_id: str) -> dict[str, str]:
    revision = get_draft(world.session, ADMIN, base, draft_id)["revision"]
    done = publication.publish(world.session, ADMIN, base, draft_id, revision)
    return {
        get_card(world.session, ADMIN, base, card["card_id"])["title"]: card["card_id"]
        for card in done.cards
    }


def test_a_proposed_kind_waits_for_an_administrator(world) -> None:
    base = _base(world)
    draft = _propose(world, base)
    [proposal] = draft.proposals["relation_kinds"]
    assert {k: v for k, v in proposal.items() if k != "kind"} == {**PROPOSED, "link_count": 1}
    # Nobody else can use it, and the draft that has it is not published.
    assert "Suits" not in repr(list_kinds(world.session, ADMIN))
    assert _refused(world, base, **_link("Suits", draft.cards[0]["card_id"]))["code"] == "not_found"
    with pytest.raises(ServiceValidationError) as refused:
        publication.publish(world.session, ADMIN, base, draft.draft_id, draft.revision)
    [error] = refused.value.payload["errors"]
    assert (error["path"], error["code"]) == ("cards[walk].relations[0].kind", "not_confirmed")
    view = get_draft(world.session, ADMIN, base, draft.draft_id)
    assert view["proposals"]["relation_kinds"] == [proposal]
    [walk] = [card for card in view["cards"] if card["card_key"] == "walk"]
    assert walk["content"]["relations"][0]["relation"] == "Suits"
    assert [error["code"] for error in walk["errors"]] == ["not_confirmed"]
    with pytest.raises(ServiceForbiddenError):
        decide_kind(world.session, OPERATOR, base, draft.draft_id, proposal["kind"])


def test_a_confirmed_kind_keeps_the_links_of_its_draft(world) -> None:
    base = _base(world)
    draft = _propose(world, base)
    kind = draft.proposals["relation_kinds"][0]["kind"]
    decide_kind(world.session, ADMIN, base, draft.draft_id, kind)
    assert get_draft(world.session, ADMIN, base, draft.draft_id)["proposals"] == {
        "relation_kinds": [],
        "types": [],
    }
    with pytest.raises(ServiceNotFoundError):
        decide_kind(world.session, ADMIN, base, draft.draft_id, kind)
    cards = _publish_draft(world, base, draft.draft_id)
    [link] = get_card(world.session, VIEWER, base, cards["Pensioners"])["relations"]
    assert (link["kind"], link["relation"], link["title"]) == (kind, "Good choices", "Promenade")


def test_an_existing_kind_can_replace_the_proposed_one(world) -> None:
    base = _base(world)
    known = create_kind(world.session, ADMIN, FIXED_WITH)["kind"]
    draft = _propose(world, base)
    kind = draft.proposals["relation_kinds"][0]["kind"]
    with pytest.raises(ServiceValidationError):
        decide_kind(world.session, ADMIN, base, draft.draft_id, kind, replace_with="Glued with")
    decided = decide_kind(world.session, ADMIN, base, draft.draft_id, kind, replace_with=known)
    # What was reviewed before is not what is there now.
    assert decided["revision"] == draft.revision + 1
    cards = _publish_draft(world, base, draft.draft_id)
    [link] = get_card(world.session, VIEWER, base, cards["Promenade"])["relations"]
    assert link["relation"] == "Usually fixed with"
    assert "Suits" not in repr(list_kinds(world.session, ADMIN))


def test_a_proposal_goes_on_with_its_draft(world) -> None:
    base = _base(world)
    draft = _propose(world, base)
    [first] = draft.proposals["relation_kinds"]
    more = [{"title": "Garden", "relations": [{"kind": "Suits", "card_key": "group"}]}]
    again = {**PROPOSED, "name": "SUITS", "meaning": "Offer it first"}
    unused = {"name": "Never used", "meaning": "x"}
    draft = _propose(
        world, base, cards=more, kinds=(again, unused), draft_id=draft.draft_id, expected_revision=1
    )
    [kind] = draft.proposals["relation_kinds"]
    assert (kind["kind"], kind["meaning"], kind["link_count"]) == (
        first["kind"],
        "Offer it first",
        2,
    )
    # A person who saves the draft in the browser proposes nothing and takes nothing away.
    saved = save_draft(
        world.session, ADMIN, base, WALK, draft_id=draft.draft_id, expected_revision=2
    )
    assert saved.proposals["relation_kinds"][0]["kind"] == first["kind"]


@pytest.mark.parametrize(
    ("raw", "path", "code"),
    [
        ({"name": "Suits"}, "relation_kinds[0].meaning", "required"),
        ({**PROPOSED, "name": "related"}, "relation_kinds[0].name", "duplicate"),
        ({**PROPOSED, "to_types": []}, "relation_kinds[0].to_types", "unknown_field"),
    ],
)
def test_a_wrong_proposal_is_refused(world, raw, path, code) -> None:
    cards = [{"title": "Promenade"}]
    with pytest.raises(ServiceValidationError) as refused:
        _propose(world, _base(world), cards=cards, kinds=(raw,))
    assert [(e["path"], e["code"]) for e in refused.value.payload["errors"]] == [
        (f"proposals.{path}", code)
    ]
