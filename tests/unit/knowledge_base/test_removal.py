"""Archive and erasure (ADR 0086 §6)."""

from __future__ import annotations

import pytest

from core.application.knowledge_base import draft_saving, publication, removal
from core.application.knowledge_base.bases import create_base, get_base, list_bases
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceNotFoundError,
)
from tests.unit.knowledge_base.knowledge_world import World, person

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
    removal.erase_card(world.session, ADMIN, base, card_id)
    assert SECRET not in world.text_everywhere()
    assert "Second version" not in world.text_everywhere()
    assert world.storage.t["relations"] == []
    assert world.storage.t["erasures"] == [(base, card_id, None)]
    assert get_base(world.session, VIEWER, base)["card_count"] == 1


def test_erasing_a_base_removes_everything_but_the_record(world: World) -> None:
    base = _base(world)
    _publish(world, base, title=SECRET)
    draft_saving.save_draft(world.session, OPERATOR, base, [{"title": f"{SECRET} draft"}])
    removal.delete_base(world.session, ADMIN, base)
    assert SECRET not in world.text_everywhere()
    assert world.storage.t["erasures"] == [(base, None, None)]
    with pytest.raises(ServiceNotFoundError):
        get_base(world.session, ADMIN, base)


def test_an_operator_removes_nothing(world: World) -> None:
    base = _base(world)
    card_id = _publish(world, base)
    for attempt in (
        lambda: removal.archive_base(world.session, OPERATOR, base),
        lambda: removal.delete_base(world.session, OPERATOR, base),
        lambda: removal.erase_card(world.session, OPERATOR, base, card_id),
        lambda: publication.unpublish(world.session, OPERATOR, base, card_id),
    ):
        with pytest.raises(ServiceForbiddenError):
            attempt()
    assert get_base(world.session, VIEWER, base)["card_count"] == 1
