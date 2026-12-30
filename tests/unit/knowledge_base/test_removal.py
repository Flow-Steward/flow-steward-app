"""Archive, trash and erasure (ADR 0086 §6)."""

from __future__ import annotations

import pytest

from core.application.knowledge_base import draft_saving, feedback, publication, removal
from core.application.knowledge_base.bases import create_base, get_base, list_bases
from core.application.knowledge_base.queries import card_history, get_card, list_withdrawn
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceNotFoundError,
)
from tests.unit.knowledge_base.knowledge_world import World, erase_base, erase_card, person

ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
SECRET = "Quartz-7731"


@pytest.fixture
def world() -> World:
    return World()


def _base(world: World) -> str:
    return create_base(world.session, ADMIN, {"name": "Services", "audience": "all_employees"})[
        "id"
    ]


def _publish(world: World, base: str, **card) -> str:
    card = {"title": "Pets", "description": "Dogs stay free.", **card}
    return publication.publish_cards(world.session, ADMIN, base, [card]).cards[0]["card_id"]


def test_archive_closes_reading_and_can_be_undone(world: World) -> None:
    base = _base(world)
    _publish(world, base)
    removal.archive_base(world.session, ADMIN, base)
    assert list_bases(world.session, VIEWER) == []
    with pytest.raises(ServiceNotFoundError):
        get_base(world.session, VIEWER, base)
    with pytest.raises(ServiceConflictError):
        draft_saving.save_draft(world.session, ADMIN, base, [{"title": "New"}])
    assert get_base(world.session, ADMIN, base)["status"] == "archived"
    removal.archive_base(world.session, ADMIN, base, archived=False)
    assert get_base(world.session, VIEWER, base)["card_count"] == 1


def _trashed(world: World, base: str, card_id: str) -> None:
    removal.trash_card(world.session, ADMIN, base, card_id)


def _gone(read) -> None:
    with pytest.raises(ServiceNotFoundError):
        read()


def test_a_deleted_card_is_nowhere_but_in_the_trash(world: World) -> None:
    base = _base(world)
    card_id = _publish(world, base, title=SECRET)
    other = _publish(
        world, base, title="Other", relations=[{"kind": "related", "card_id": card_id}]
    )
    feedback.report_card(world.session, VIEWER, base, card_id, "Wrong price")
    _trashed(world, base, card_id)
    for who in (VIEWER, ADMIN):
        _gone(lambda who=who: get_card(world.session, who, base, card_id))
        assert get_card(world.session, who, base, other)["relations"] == []
    _gone(lambda: card_history(world.session, ADMIN, base, card_id))
    _gone(lambda: publication.restore(world.session, ADMIN, base, card_id))
    _gone(lambda: _trashed(world, base, card_id))
    assert list_withdrawn(world.session, ADMIN, base) == []
    assert feedback.review(world.session, ADMIN)["reports"] == []
    assert get_base(world.session, VIEWER, base)["card_count"] == 1
    # It is all kept, and nothing is written down as erased.
    assert SECRET in world.text_everywhere() and not world.storage.t["erasures"]


def test_a_restored_card_is_as_it_was(world: World) -> None:
    base = _base(world)
    other = _publish(world, base, title="Other")
    links = [{"kind": "related", "card_id": other}]
    card_id = _publish(world, base, relations=links)
    _trashed(world, base, card_id)
    removal.restore(world.session, ADMIN, removal.CARD, card_id)
    card = get_card(world.session, VIEWER, base, card_id)
    assert (card["title"], card["description"]) == ("Pets", "Dogs stay free.")
    assert [link["card_id"] for link in card["relations"]] == [other]
    assert len(card_history(world.session, ADMIN, base, card_id)["revisions"]) == 2
    _gone(lambda: removal.restore(world.session, ADMIN, removal.CARD, card_id))


def test_an_unpublished_card_comes_back_unpublished(world: World) -> None:
    base = _base(world)
    card_id = _publish(world, base)
    publication.unpublish(world.session, ADMIN, base, card_id)
    _trashed(world, base, card_id)
    removal.restore(world.session, ADMIN, removal.CARD, card_id)
    assert [row["card_id"] for row in list_withdrawn(world.session, ADMIN, base)] == [card_id]
    _gone(lambda: get_card(world.session, VIEWER, base, card_id))


def test_a_card_published_again_leaves_the_trash_with_its_history(world: World) -> None:
    base = _base(world)
    card_id = _publish(world, base, card_key="pets")
    _trashed(world, base, card_id)
    assert _publish(world, base, card_key="pets", description="Cats too.") == card_id
    assert get_card(world.session, VIEWER, base, card_id)["description"] == "Cats too."
    assert len(card_history(world.session, ADMIN, base, card_id)["revisions"]) == 2
    _gone(lambda: removal.erase(world.session, ADMIN, removal.CARD, card_id))


@pytest.mark.parametrize("archived", [False, True])
def test_a_deleted_base_returns_with_everything(world: World, archived: bool) -> None:
    base = _base(world)
    card_id = _publish(world, base)
    draft_saving.save_draft(world.session, OPERATOR, base, [{"title": "Waiting"}])
    if archived:
        removal.archive_base(world.session, ADMIN, base)
    removal.trash_base(world.session, ADMIN, base)
    assert list_bases(world.session, ADMIN, archived=True) == []
    for read in (
        lambda: get_base(world.session, ADMIN, base),
        lambda: get_card(world.session, ADMIN, base, card_id),
        lambda: _publish(world, base, title="New"),
        lambda: removal.archive_base(world.session, ADMIN, base, archived=False),
        # Its cards come back with it, not without it.
        lambda: removal.trash(world.session, ADMIN, removal.CARD, card_id),
    ):
        _gone(read)
    removal.restore(world.session, ADMIN, removal.BASE, base)
    assert get_base(world.session, ADMIN, base)["status"] == ("archived" if archived else "active")
    assert "Waiting" in world.text_everywhere()
    if not archived:
        assert get_card(world.session, VIEWER, base, card_id)["title"] == "Pets"


def test_a_card_in_the_trash_waits_for_its_base(world: World) -> None:
    base = _base(world)
    card_id = _publish(world, base)
    _trashed(world, base, card_id)
    removal.trash_base(world.session, ADMIN, base)
    for change in (removal.restore, removal.erase):
        _gone(lambda change=change: change(world.session, ADMIN, removal.CARD, card_id))
    removal.restore(world.session, ADMIN, removal.BASE, base)
    removal.restore(world.session, ADMIN, removal.CARD, card_id)
    assert get_card(world.session, VIEWER, base, card_id)["title"] == "Pets"


def test_only_what_is_in_the_trash_is_erased(world: World) -> None:
    base = _base(world)
    card_id = _publish(world, base)
    _gone(lambda: removal.erase(world.session, ADMIN, removal.CARD, card_id))
    _gone(lambda: removal.erase(world.session, ADMIN, removal.BASE, base))
    assert get_card(world.session, VIEWER, base, card_id)["title"] == "Pets"


def test_erasing_a_card_removes_its_content_everywhere(world: World) -> None:
    base = _base(world)
    card_id = _publish(world, base, title=SECRET)
    _publish(world, base, title="Other", relations=[{"kind": "related", "card_id": card_id}])
    publication.publish_cards(
        world.session,
        ADMIN,
        base,
        [{"card_id": card_id, "title": "Pets", "description": "Second version"}],
    )
    draft_saving.save_draft(
        world.session, OPERATOR, base, [{"card_id": card_id, "title": f"{SECRET} draft"}]
    )
    assert SECRET in world.text_everywhere()
    erase_card(world.session, ADMIN, base, card_id)
    assert SECRET not in world.text_everywhere()
    assert "Second version" not in world.text_everywhere()
    assert world.storage.t["relations"] == []
    assert world.storage.t["erasures"] == [(base, card_id, None)]
    assert get_base(world.session, VIEWER, base)["card_count"] == 1


def test_erasing_a_base_removes_everything_but_the_record(world: World) -> None:
    base = _base(world)
    _publish(world, base, title=SECRET)
    draft_saving.save_draft(world.session, OPERATOR, base, [{"title": f"{SECRET} draft"}])
    erase_base(world.session, ADMIN, base)
    assert SECRET not in world.text_everywhere()
    assert world.storage.t["erasures"] == [(base, None, None)]
    with pytest.raises(ServiceNotFoundError):
        get_base(world.session, ADMIN, base)


def test_an_operator_removes_nothing(world: World) -> None:
    base = _base(world)
    card_id = _publish(world, base)
    for attempt in (
        lambda: removal.archive_base(world.session, OPERATOR, base),
        lambda: removal.trash_base(world.session, OPERATOR, base),
        lambda: removal.trash_card(world.session, OPERATOR, base, card_id),
        lambda: publication.unpublish(world.session, OPERATOR, base, card_id),
    ):
        with pytest.raises(ServiceForbiddenError):
            attempt()
    assert get_base(world.session, VIEWER, base)["card_count"] == 1
    _trashed(world, base, card_id)
    for change in (removal.restore, removal.erase):
        with pytest.raises(ServiceForbiddenError):
            change(world.session, OPERATOR, removal.CARD, card_id)
