"""One list of what is published and what waits in drafts (ADR 0086 §6)."""

from __future__ import annotations

import pytest

from core.application.knowledge_base import draft_parts, drafts, publication, work_list
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.draft_saving import save_draft
from core.application.knowledge_base.queries import list_records
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceValidationError,
)
from tests.unit.knowledge_base.knowledge_world import World, person

ADMIN, OPERATOR, OTHER, VIEWER = (person(name) for name in ("anna", "oleg", "olga", "vera"))


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def base(world: World) -> str:
    raw = {"name": "Services", "audience": "all_employees"}
    return create_base(world.session, ADMIN, raw)["id"]


def _card(title: str, **more) -> dict:
    return {"title": title, "description": f"What we say about {title}.", **more}


def _publish(world: World, base: str, *titles: str) -> list[str]:
    done = publication.publish_cards(world.session, ADMIN, base, [_card(t) for t in titles])
    return [card["card_id"] for card in done.cards]


def _states(world: World, base: str, who=ADMIN, **more) -> dict[str, str]:
    found = work_list.list_with_drafts(world.session, who, base, **more)
    assert found["total"] == len(found["cards"])
    assert found["waiting"] == sum(card["draft"] is not None for card in found["cards"])
    return {card["title"]: card["state"] for card in found["cards"]}


def test_every_card_is_there_once_with_its_state(world: World, base: str) -> None:
    pets, _wifi = _publish(world, base, "Pets", "Wifi")
    save_draft(world.session, OPERATOR, base, [_card("Pets, new", card_id=pets), _card("Parking")])
    everything = {"Pets, new": "changed", "Parking": "draft", "Wifi": "published"}
    assert _states(world, base) == everything
    for state in ("draft", "changed", "published"):
        expected = {title: found for title, found in everything.items() if found == state}
        assert _states(world, base, state=state) == expected
    with pytest.raises(ServiceValidationError):
        _states(world, base, state="hidden")


def test_a_person_sees_the_drafts_they_may_decide_about(world: World, base: str) -> None:
    pets, _wifi = _publish(world, base, "Pets", "Wifi")
    save_draft(world.session, OPERATOR, base, [_card("Pets, new", card_id=pets)])
    save_draft(world.session, OTHER, base, [_card("Parking")])
    published = {"Pets": "published", "Wifi": "published"}
    assert _states(world, base, VIEWER) == published
    assert _states(world, base, OPERATOR) == {"Pets, new": "changed", "Wifi": "published"}
    assert _states(world, base, OTHER) == {"Parking": "draft", **published}
    assert set(_states(world, base)) == {"Pets, new", "Parking", "Wifi"}
    # The list of assistants, workflows and sites has no drafts.
    for who in (ADMIN, OPERATOR, VIEWER):
        listed = list_records(world.session, who, base)["cards"]
        assert {card["title"] for card in listed} == {"Pets", "Wifi"}
        assert all("state" not in card for card in listed)


def test_a_row_says_what_a_decision_needs(world: World, base: str) -> None:
    [pets] = _publish(world, base, "Pets")
    saved = save_draft(
        world.session,
        OPERATOR,
        base,
        [_card("Pets, new", card_id=pets), {"title": "Without text"}],
    )
    rows = work_list.list_with_drafts(world.session, ADMIN, base)["cards"]
    found = {row["title"]: row["draft"] for row in rows}
    assert found["Pets, new"] == {
        "id": saved.draft_id,
        "revision": 1,
        "status": "open",
        "author": "oleg",
        "arrived_via": "interface",
        "conflict": False,
        "incomplete": False,
    }
    assert found["Without text"]["incomplete"] and not found["Without text"]["conflict"]
    publication.publish_cards(world.session, ADMIN, base, [_card("Pets, newest", card_id=pets)])
    rows = work_list.list_with_drafts(world.session, ADMIN, base, state="changed")["cards"]
    assert [row["draft"]["conflict"] for row in rows] == [True]


def test_one_upload_can_be_looked_at_alone(world: World, base: str) -> None:
    _publish(world, base, "Wifi")
    first = save_draft(world.session, OPERATOR, base, [_card("Parking"), _card("Pool")])
    save_draft(world.session, OTHER, base, [_card("Sauna")])
    assert set(_states(world, base, upload=first.draft_id)) == {"Parking", "Pool"}
    assert _states(world, base, upload=first.draft_id, state="published") == {}
    # What belongs to somebody else is not shown to a person who names it.
    assert _states(world, base, OTHER, upload=first.draft_id) == {}


def test_what_belongs_together_is_not_among_the_cards(world: World, base: str) -> None:
    [pets] = _publish(world, base, "Pets")
    kept = save_draft(world.session, OPERATOR, base, [_card("Pets, new", card_id=pets)])
    assert [row["whole"] for row in drafts.list_drafts(world.session, ADMIN, base)] == [False]
    world.storage.t["drafts"][kept.draft_id]["sync_jsonb"] = {"read": {}, "gone": []}
    world.storage.t["drafts"][kept.draft_id]["sync_jsonb"]["workflow_id"] = "w1"
    assert [row["whole"] for row in drafts.list_drafts(world.session, ADMIN, base)] == [True]
    # The published card stays in the list as it is.
    assert _states(world, base) == {"Pets": "published"}


def test_select_all_names_only_what_waits_and_fits(world: World, base: str) -> None:
    pets, _wifi = _publish(world, base, "Pets", "Wifi")
    saved = save_draft(
        world.session,
        OPERATOR,
        base,
        [_card("Pets, new", card_id=pets), _card("Parking"), _card("Pool")],
    )
    select = lambda who=ADMIN, **more: [  # noqa: E731
        (card["title"], card["draft_id"], card["draft_revision"])
        for card in work_list.waiting_cards(world.session, who, base, **more)["cards"]
    ]
    at = (saved.draft_id, 1)
    assert select() == [("Parking", *at), ("Pets, new", *at), ("Pool", *at)]
    assert select(state="changed") == [("Pets, new", *at)]
    assert select(filters={"text": "poo"}) == [("Pool", *at)]
    assert select(state="published") == select(OTHER) == []
    with pytest.raises(ServiceForbiddenError):
        select(VIEWER)


def test_chosen_cards_are_sent_for_review_and_the_others_stay(world: World, base: str) -> None:
    saved = save_draft(world.session, OPERATOR, base, [_card("Parking"), _card("Pool")])
    [parking, pool] = [card["card_id"] for card in saved.cards]
    send = lambda draft_id, cards, revision: draft_parts.submit_cards(  # noqa: E731
        world.session, OPERATOR, base, draft_id, cards, expected_revision=revision
    )
    with pytest.raises(ServiceConflictError):
        send(saved.draft_id, [parking], 7)
    sent = send(saved.draft_id, [parking], 1)
    assert sent["status"] == "submitted" and sent["draft_id"] != saved.draft_id
    rows = work_list.list_with_drafts(world.session, OPERATOR, base)["cards"]
    assert {row["title"]: row["draft"]["status"] for row in rows} == {
        "Parking": "submitted",
        "Pool": "open",
    }
    assert [row["id"] for row in drafts.review_queue(world.session, ADMIN)] == [sent["draft_id"]]
    # The last one takes its draft along.
    assert send(saved.draft_id, [pool], 2)["draft_id"] == saved.draft_id


def test_one_card_of_a_draft_is_read_alone(world: World, base: str) -> None:
    saved = save_draft(world.session, OPERATOR, base, [_card("Parking"), _card("Pool")])
    wanted = saved.cards[1]["card_id"]
    view = drafts.get_draft(world.session, ADMIN, base, saved.draft_id, card_id=wanted)
    assert [card["card_id"] for card in view["cards"]] == [wanted]
    assert (view["card_count"], view["next_after"]) == (2, None)
