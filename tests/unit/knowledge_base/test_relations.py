"""Links between cards never lead to, or mention, a base the reader cannot open."""

from __future__ import annotations

import pytest

from core.application.knowledge_base import publication
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.queries import get_card, list_records
from core.application.knowledge_base.relation_kinds import create_kind
from core.application.knowledge_base.relations import LINKS_SHOWN
from core.application.knowledge_base.search import lift, search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.management.errors import ServiceValidationError
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, World, person

ADMIN, VIEWER = person("anna"), person("vera")
OFF = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731


def _world() -> tuple[World, dict[str, str]]:
    """Trip <- condition (open), trip <- margin (closed)."""
    world, cards = World(), {}
    opened = create_base(world.session, ADMIN, {"name": "Trips", "audience": "all_employees"})
    closed = create_base(world.session, ADMIN, {"name": "Costs"})
    for name, base, text, relations in (
        ("trip", opened, "Weekend in Vilnius", []),
        ("deposit", opened, "Thirty percent in advance", ["trip"]),
        ("margin", closed, "Our margin", ["trip"]),
    ):
        card = {
            "title": name.title(),
            "description": text,
            "relations": [{"kind": "applies_to", "card_id": cards[target]} for target in relations],
        }
        done = publication.publish_cards(world.session, ADMIN, base["id"], [card])
        cards[name] = done.cards[0]["card_id"]
    cards["base"] = opened["id"]
    return world, cards


def test_linked_cards_come_with_the_name_of_the_link() -> None:
    world, cards = _world()
    trip = get_card(world.session, VIEWER, cards["base"], cards["trip"])
    assert [(r["relation"], r["title"]) for r in trip["relations"]] == [
        ("has_condition", "Deposit")
    ]
    deposit = get_card(world.session, VIEWER, cards["base"], cards["deposit"])
    assert [(r["relation"], r["title"]) for r in deposit["relations"]] == [("applies_to", "Trip")]


def test_a_closed_card_is_not_mentioned() -> None:
    world, cards = _world()
    assert "Margin" not in repr(get_card(world.session, VIEWER, cards["base"], cards["trip"]))
    assert "Margin" in repr(get_card(world.session, ADMIN, cards["base"], cards["trip"]))
    found = search(world.session, VIEWER, "vilnius", embed=OFF)
    assert "Margin" not in repr(found) and cards["margin"] not in repr(found)


def test_a_found_card_brings_its_conditions() -> None:
    world, cards = _world()
    found = search(world.session, VIEWER, "vilnius", embed=OFF)["results"]
    assert [(hit["card_id"], hit["matched_by"]) for hit in found] == [
        (cards["trip"], ["words"]),
        (cards["deposit"], ["relation"]),
    ]


#: The same shape in three trades: many results, and the card they all lead to.
TRADES = {
    "paint shop": ("Supplied by", "gate enamel", "Marlwick Coatings"),
    "workshop": ("Usually fixed with", "oak board", "Screw 4x40"),
    "travel agency": ("Suits", "tour for a quiet week", "Promenade walk"),
}


def _trade(trade: str, count: int = 30, linked: int = 30) -> tuple[World, str, str]:
    world = World()
    kind, words, target = TRADES[trade]
    create_kind(world.session, ADMIN, {"name": kind, "meaning": "What goes with it"})
    base = create_base(world.session, ADMIN, {"name": trade, "audience": "all_employees"})["id"]
    publication.publish_cards(
        world.session,
        ADMIN,
        base,
        [
            {"title": target, "description": "Ask in the office", "card_key": "target"},
            *(
                {
                    "title": f"{words} {number}",
                    "description": words,
                    "relations": [{"kind": kind, "card_key": "target"}] if number < linked else [],
                }
                for number in range(count)
            ),
        ],
    )
    cards = world.storage.t["cards"].values()
    return world, base, next(card["id"] for card in cards if card["card_key"] == "target")


@pytest.mark.parametrize("trade", TRADES)
def test_card_linked_from_best_hits(trade: str) -> None:
    world, base, target = _trade(trade)
    question = TRADES[trade][1]
    found = search(world.session, VIEWER, question, embed=OFF)["results"]
    titles = [hit["title"] for hit in found]
    assert TRADES[trade][2] in titles[:5]
    assert titles[0] != TRADES[trade][2], "what was asked for comes before what it leads to"
    lifted = next(hit for hit in found if hit["card_id"] == target)
    assert lifted["matched_by"] == ["relation"]
    # The card is shown with the first of its links and the way to all of them.
    assert len(lifted["relations"]) == LINKS_SHOWN
    [more] = lifted["more_relations"]
    assert (more["total"], more["base_id"]) == (30, base)
    page = list_records(world.session, VIEWER, base, linked_to=more["linked_to"], limit=200)
    assert page["total"] == 30 and page["linked_to"]["title"] == TRADES[trade][2]


def test_a_link_between_two_results_puts_neither_above_the_better_answer() -> None:
    """Pine and the screw both have a word of the question and lead to each other."""
    world = World()
    create_kind(world.session, ADMIN, {"name": "Fixed with", "meaning": "The screw for it"})
    base = create_base(world.session, ADMIN, {"name": "Wood", "audience": "all_employees"})["id"]
    fixed = [{"kind": "Fixed with", "card_key": "screw"}]
    cards = [
        {"title": "Screw", "description": "Does not split a soft board", "card_key": "screw"},
        {"title": "Pine board", "description": "Soft and light", "relations": fixed},
        {"title": "Oak board", "description": "Solid oak"},
    ]
    publication.publish_cards(world.session, ADMIN, base, cards)
    found = search(world.session, VIEWER, "oak board", embed=OFF)["results"]
    assert found[0]["title"] == "Oak board"
    assert {hit["title"] for hit in found} == {"Oak board", "Pine board", "Screw"}


def test_one_link_does_not_outrank_the_results() -> None:
    world, _base, target = _trade("workshop", linked=1)
    found = search(world.session, VIEWER, "oak board", embed=OFF, limit=20)["results"]
    assert target not in [hit["card_id"] for hit in found]


def test_lift_gives_the_end_of_the_first_five() -> None:
    ranked = [(name, []) for name in "abcdefgh"]
    order = lambda pointed: "".join(name for name, _s in lift(ranked, pointed))  # noqa: E731
    assert order({}) == order({"h": ["a"]}) == "abcdefgh"
    assert order({"h": ["a", "b"]}) == "abcdhefg"
    assert order({"b": ["a", "c"]}) == "abcdefgh"
    # The one more results lead to goes first, and there are never more than two.
    assert order({"f": ["a", "b"], "g": ["a", "b"], "h": ["a", "b", "c"]}) == "abchfdeg"


def _supply() -> tuple[World, dict[str, str], str]:
    """Paint and brush by one supplier; the brush's other maker is known to managers only."""
    world, ids = World(), {}
    for name, meaning in (("Supplied by", "Who delivers it"), ("Made for", "Whom it suits")):
        create_kind(world.session, ADMIN, {"name": name, "meaning": meaning})
    opened = create_base(world.session, ADMIN, {"name": "Shop", "audience": "all_employees"})["id"]
    closed = create_base(world.session, ADMIN, {"name": "Costs"})["id"]
    for name, base, links in (
        ("supplier", opened, []),
        ("secret", closed, []),
        ("beginners", opened, []),
        ("paint", opened, [("Supplied by", "supplier"), ("Made for", "beginners")]),
        ("brush", opened, [("Supplied by", "supplier")]),
        ("roller", opened, [("Made for", "beginners")]),
        ("ladder", opened, []),
    ):
        relations = [{"kind": kind, "card_id": ids[card]} for kind, card in links]
        card = {"title": name.title(), "description": "Text", "relations": relations}
        done = publication.publish_cards(world.session, ADMIN, base, [card])
        ids[name] = done.cards[0]["card_id"]
    # The closed card is the only way from the paint to the ladder.
    for name in ("paint", "ladder"):
        world.storage.t["relations"].append(
            {"source": ids["secret"], "target": ids[name], "kind": "related", "author": "anna"}
        )
    return world, ids, opened


def test_a_list_of_the_cards_linked_to_one_card() -> None:
    world, ids, base = _supply()

    def listed(card: str, *kinds: str, hops: int = 1, who=VIEWER) -> list[str]:
        asked = {"card_id": ids[card], "kinds": list(kinds), "hops": hops}
        page = list_records(world.session, who, base, linked_to=asked)
        return [item["title"].lower() for item in page["cards"]]

    assert listed("supplier") == ["brush", "paint"]
    assert listed("paint") == ["beginners", "supplier"]
    assert listed("paint", "supplied by") == ["supplier"]
    # Two steps: the other products of the supplier, and never the card itself.
    assert listed("paint", "Supplied by", hops=2) == ["brush"]
    assert listed("paint", hops=2) == ["brush", "roller"]
    # A kind for each step, or any kind at one of them.
    assert listed("roller", "Made for", "Supplied by", hops=2) == []
    assert listed("supplier", "Supplied by", "Made for", hops=2) == ["beginners"]
    assert listed("brush", "*", "Supplied by", hops=2) == ["paint"]
    kind = next(row["id"] for row in world.storage.relation_kinds(ACCOUNT))
    assert listed("paint", f"{kind}:out") == ["supplier"] and listed("paint", f"{kind}:in") == []


def test_a_closed_card_cannot_be_passed_through() -> None:
    world, ids, base = _supply()
    through = {"card_id": ids["paint"], "hops": 2}
    seen = list_records(world.session, ADMIN, base, linked_to=through)
    assert "Ladder" in [card["title"] for card in seen["cards"]]
    page = list_records(world.session, VIEWER, base, linked_to=through)
    assert [card["title"] for card in page["cards"]] == ["Brush", "Roller"]
    # The closed card itself is answered exactly like one that does not exist.
    refusals = []
    for card_id in (ids["secret"], "0" * 8 + "-0000-4000-8000-" + "0" * 12):
        for ask in (
            lambda linked: list_records(world.session, VIEWER, base, linked_to=linked),
            lambda linked: search(world.session, VIEWER, "x", embed=OFF, linked_to=linked),
        ):
            with pytest.raises(ServiceValidationError) as refused:
                ask({"card_id": card_id})
            refusals.append(refused.value.payload)
    assert all(refusal == refusals[0] for refusal in refusals)


def test_search_only_among_the_linked_cards() -> None:
    world, ids, _base = _supply()
    linked = {"card_id": ids["supplier"], "kinds": ["Supplied by"]}
    found = search(world.session, VIEWER, "text", embed=OFF, linked_to=linked)
    assert {hit["title"] for hit in found["results"]} == {"Paint", "Brush"}
    assert found["narrowed"]


@pytest.mark.parametrize(
    ("linked_to", "path"),
    [
        ({"card_id": "x"}, "linked_to.card_id"),
        ({"hops": 3}, "linked_to.hops"),
        ({"kinds": ["Glued with"]}, "linked_to.kinds[0]"),
        ({"kinds": ["related", "part_of"]}, "linked_to.kinds"),
        ({"kind": "related"}, "linked_to.kind"),
    ],
)
def test_a_wrong_link_condition_is_refused(linked_to, path) -> None:
    world, ids, base = _supply()
    with pytest.raises(ServiceValidationError) as refused:
        list_records(world.session, VIEWER, base, linked_to={"card_id": ids["paint"], **linked_to})
    assert [error["path"] for error in refused.value.payload["errors"]] == [path]
