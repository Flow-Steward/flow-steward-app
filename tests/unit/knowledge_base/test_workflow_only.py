"""A base whose cards come from another system: people read them here and change them there."""

from __future__ import annotations

import pytest

from core.application.knowledge_base import removal
from core.application.knowledge_base.bases import get_base
from core.application.knowledge_base.draft_saving import save_draft
from core.application.knowledge_base.drafts import (
    discard_draft,
    get_draft,
    remove_from_draft,
    return_draft,
    submit_draft,
)
from core.application.knowledge_base.publication import publish, publish_cards, restore, unpublish
from core.application.knowledge_base.queries import card_history, describe_base, get_card
from core.application.knowledge_base.taxonomy import change_taxonomy
from core.application.knowledge_base.types import create_type
from core.application.knowledge_base.workflow_access import (
    change_workflow_access,
    save_settings,
    workflow_access,
)
from core.application.management.errors import ServiceForbiddenError, ServiceValidationError
from tests.unit.knowledge_base.knowledge_world import erase_card, person, token_of
from tests.unit.knowledge_base.test_sync import ADMIN, Source, hotel, source
from tests.unit.knowledge_base.test_sync_originals import FILE, prices

__all__ = ["prices", "source"]
MINE = {"title": "Mine", "description": "Text"}


def _close(source: Source, only: bool | None = True, *, update: bool = True) -> dict:
    session, base = source.world.session, source.base
    return change_workflow_access(session, ADMIN, base, read=False, update=update, only=only)


def _corrected(source: Source, title: str) -> dict:
    """A person writes another price and text into the published card."""
    card = get_card(source.world.session, ADMIN, source.base, source.card_id(title))
    mine = {
        "card_id": card["card_id"],
        "title": title,
        "description": "Mine.",
        "entity_type": "Hotel",
        "fields": {**card["fields"], "price": 1},
        "base_revision": card["revision"],
    }
    publish_cards(source.world.session, ADMIN, source.base, [mine])
    return card


def _refused(call, *args, **kwargs) -> None:
    with pytest.raises(ServiceForbiddenError) as refused:
        call(*args, **kwargs)
    assert refused.value.payload["code"] == "knowledge_base_workflow_only"


@pytest.mark.parametrize("who", [ADMIN, token_of(ADMIN), person("oleg")])
def test_nobody_writes_a_card_by_hand(source: Source, who) -> None:
    source.run()
    session, base, card = source.world.session, source.base, source.card_id("Hotel 1")
    _close(source)

    _refused(save_draft, session, who, base, [MINE])
    if who.principal_type == "admin":
        _refused(publish_cards, session, who, base, [MINE])
        _refused(unpublish, session, who, base, card)
        _refused(restore, session, who, base, card, 1)

    # Reading goes on, also what a card said before.
    assert get_card(session, who, base, card)["title"] == "Hotel 1"
    assert len(card_history(session, who, base, card)["revisions"]) == 1
    assert describe_base(session, who, base)["workflow_only"] is True


def test_the_workflow_goes_on_and_the_structure_stays_with_the_administrator(
    source: Source,
) -> None:
    source.run()
    _close(source)
    session, base = source.world.session, source.base
    source.rows[0] = hotel(1, price_eur=5)
    del source.rows[9]
    assert source.run()["counts"]["changed"] == 1
    assert source.cards()["Hotel 1"]["fields"]["price"] == 5
    assert "Hotel 10" not in source.cards()

    create_type(session, ADMIN, base, {"name": "Room", "fields": []})
    # What must be forgotten is erased here too.
    erase_card(session, ADMIN, base, source.card_id("Hotel 2"))
    assert "Hotel 2" not in source.cards()


@pytest.mark.parametrize("closed", [False, True])
def test_the_workflow_leaves_a_deleted_card_in_the_trash(source: Source, closed: bool) -> None:
    source.run()
    if closed:
        _close(source)
    session, base = source.world.session, source.base
    card = source.card_id("Hotel 3")
    removal.trash_card(session, ADMIN, base, card)
    source.rows[2] = hotel(3, price_eur=7)
    source.run()
    # Neither when its record was gone for a while and came back.
    record = source.rows.pop(2)
    source.run()
    source.rows.insert(2, record)
    source.run()
    assert "Hotel 3" not in source.cards() and len(source.cards()) == 9

    removal.restore(session, ADMIN, removal.CARD, card)
    assert source.cards()["Hotel 3"]["fields"]["price"] == 83
    source.run()
    assert source.cards()["Hotel 3"]["fields"]["price"] == 7
    assert source.card_id("Hotel 3") == card


def test_a_card_deleted_after_its_record_had_gone_stays_deleted(source: Source) -> None:
    source.run()
    session, base = source.world.session, source.base
    card, record = source.card_id("Hotel 3"), source.rows.pop(2)
    source.run()
    removal.trash_card(session, ADMIN, base, card)
    source.rows.insert(2, record)
    source.run()
    assert "Hotel 3" not in source.cards()
    # Out of the trash it is again a card whose record came back.
    removal.restore(session, ADMIN, removal.CARD, card)
    source.run()
    assert source.card_id("Hotel 3") == card


def test_what_was_deleted_before_the_base_was_closed_follows_the_source(source: Source) -> None:
    source.run()
    session, base = source.world.session, source.base
    card = source.card_id("Hotel 3")
    publish_cards(session, ADMIN, base, [{"card_id": card, "title": "Mine", "description": "x"}])
    removal.trash_card(session, ADMIN, base, card)
    _close(source)
    source.run()
    removal.restore(session, ADMIN, removal.CARD, card)
    source.run()
    assert source.card_id("Hotel 3") == card and "Mine" not in source.cards()


def test_a_category_can_still_get_another_name(source: Source) -> None:
    source.rows = [hotel(1, kind="Small")]
    source.compare["full_list"] = False
    session, base = source.world.session, source.base
    change_taxonomy(session, ADMIN, base, revision=0, kind="group", name="Kinds", all_types=True)
    groups = describe_base(session, ADMIN, base)["taxonomy"]["groups"]
    group = next(item for item in groups if item["name"] == "Kinds")
    named = {"group_id": group["id"], "kind": "category"}
    change_taxonomy(session, ADMIN, base, revision=1, name="Small", **named)
    source.save["card"] = {**source.save["card"], "categories": "kind"}
    source.run()
    _close(source)
    change_taxonomy(session, ADMIN, base, revision=2, name="Family run", old="Small", **named)
    card = get_card(session, ADMIN, base, source.card_id("Hotel 1"))
    assert card["categories"] == ["Family run"]


def test_what_people_changed_before_comes_back_from_the_source(source: Source) -> None:
    source.run()
    session, base = source.world.session, source.base
    before = _corrected(source, "Hotel 1")
    withdrawn = source.card_id("Hotel 2")
    unpublish(session, ADMIN, base, withdrawn)
    publish_cards(session, ADMIN, base, [MINE])
    # Nothing differs in the source, so without the switch both would stay like that.
    assert source.run()["status"] == "nothing"
    told = workflow_access(session, ADMIN, base)["cards_of_people"]
    assert told == {"corrected": 1, "withdrawn": 1, "own": 1}

    _close(source)
    source.described.clear()
    source.run()

    assert sorted(source.described) == [1, 2]
    card = get_card(session, ADMIN, base, before["card_id"])
    assert (card["fields"], card["description"]) == (before["fields"], before["description"])
    assert source.card_id("Hotel 2") == withdrawn
    # A card that no workflow fills is nobody's to take away.
    assert "Mine" in source.cards()
    assert source.run()["status"] == "nothing"


def test_a_card_kept_by_a_person_goes_with_its_record(source: Source) -> None:
    source.run()
    kept = source.card_id("Hotel 5")
    source.rows.pop(4)
    source.run()
    restore(source.world.session, ADMIN, source.base, kept)
    assert source.run()["status"] == "nothing"
    _close(source)
    assert source.run()["counts"]["unpublished"] == 1
    assert "Hotel 5" not in source.cards()


def test_a_file_with_a_row_that_a_person_corrected_is_read_again(prices: Source) -> None:
    prices.load("march")  # type: ignore[attr-defined]
    listed = {"f": [{"path": "prices.xlsx", "body": "march"}]}
    files = lambda: prices.step("compare", listed, records="state.f", **FILE)["result"]  # noqa: E731
    _corrected(prices, "Hotel 1")
    assert files()["to_write"] == []
    _close(prices)
    assert [item["key"] for item in files()["to_write"]] == ["prices.xlsx"]
    prices.load("march")  # type: ignore[attr-defined]
    assert prices.cards()["Hotel 1"]["fields"]["price"] == 81
    assert files()["to_write"] == []


def test_a_draft_of_the_workflow_is_published_or_discarded_as_it_is(source: Source) -> None:
    source.publishes = False
    saved = source.run()["draft_id"]
    _close(source)
    session, base = source.world.session, source.base
    draft = get_draft(session, ADMIN, base, saved)
    where = {"draft_id": saved, "expected_revision": draft["revision"]}
    first = draft["cards"][0]["card_id"]
    _refused(save_draft, session, ADMIN, base, [{"card_id": first, **MINE}], **where)
    _refused(publish_cards, session, ADMIN, base, [{"card_id": first, **MINE}], **where)
    _refused(remove_from_draft, session, ADMIN, base, saved, [first])
    assert (draft["can_publish_part"], draft["can_remove_cards"]) == (False, False)
    _refused(submit_draft, session, ADMIN, base, saved)
    _refused(return_draft, session, ADMIN, base, saved, comment="Again")

    publish(session, ADMIN, base, saved, draft["revision"])
    assert len(source.cards()) == 10
    source.rows[0] = hotel(1, price_eur=5)
    source.discard(source.run()["draft_id"])
    assert source.cards()["Hotel 1"]["fields"]["price"] == 81


def test_a_waiting_draft_that_a_person_corrected_is_made_again(source: Source) -> None:
    source.publishes = False
    source.rows = source.rows[:2]
    saved = source.run()["draft_id"]
    session, base = source.world.session, source.base
    draft = get_draft(session, ADMIN, base, saved)
    card = next(row for row in draft["cards"] if row["content"]["title"] == "Hotel 1")
    mine = {"card_id": card["card_id"], "title": "Hotel 1", "description": "Mine."}
    save_draft(session, ADMIN, base, [mine], draft_id=saved, expected_revision=1)

    _close(source)
    source.described.clear()
    again = source.run()["draft_id"]
    assert (again != saved, sorted(source.described)) == (True, [1, 2])
    texts = [
        row["content"]["description"] for row in get_draft(session, ADMIN, base, again)["cards"]
    ]
    assert texts == ["A quiet house in Nida."] * 2


def test_a_draft_that_nobody_touched_keeps_its_texts(source: Source) -> None:
    source.publishes = False
    saved = source.run()["draft_id"]
    _close(source)
    source.described.clear()
    assert (source.run()["draft_id"], source.described) == (saved, [])


def test_a_draft_of_a_person_from_before_can_only_be_discarded(source: Source) -> None:
    session, base = source.world.session, source.base
    mine = save_draft(session, ADMIN, base, [MINE])
    _close(source)
    assert get_draft(session, ADMIN, base, mine.draft_id)["card_count"] == 1
    _refused(publish, session, ADMIN, base, mine.draft_id, mine.revision)
    done = discard_draft(session, ADMIN, base, mine.draft_id, expected_revision=mine.revision)
    assert done["status"] == "discarded"


def test_who_decides_and_what_it_needs(source: Source) -> None:
    session, base = source.world.session, source.base
    with pytest.raises(ServiceValidationError):
        _close(source, update=False)
    with pytest.raises(ServiceForbiddenError):
        change_workflow_access(session, token_of(ADMIN), base, read=True, update=True, only=False)
    assert _close(source)["only"] is True
    # Whoever does not mention it leaves it as it is.
    assert _close(source, None)["only"] is True
    with pytest.raises(ServiceValidationError):
        _close(source, None, update=False)
    assert _close(source, False)["only"] is False
    publish_cards(session, ADMIN, base, [MINE])


def test_the_settings_of_a_base_save_it_with_everything_else_or_nothing(source: Source) -> None:
    session, base = source.world.session, source.base
    only = {"read": True, "update": True, "only": True}
    changed = save_settings(session, ADMIN, base, {"name": "Stays", "workflow_access": only})
    assert (changed["name"], changed["workflow_read"], changed["workflow_only"]) == (
        "Stays",
        True,
        True,
    )
    _refused(publish_cards, session, ADMIN, base, [MINE])
    # Other settings leave it alone, also from an assistant.
    assert (
        save_settings(session, token_of(ADMIN), base, {"name": "Places"})["workflow_only"] is True
    )
    opened = {"read": True, "update": True, "only": False}
    with pytest.raises(ServiceForbiddenError):
        save_settings(session, token_of(ADMIN), base, {"name": "Mine", "workflow_access": opened})
    for wrong in (
        {"read": True, "update": False, "only": True},
        {"read": "yes", "update": True},
        {"update": True},
        {**only, "erase": True},
        None,
    ):
        with pytest.raises(ServiceValidationError):
            save_settings(session, ADMIN, base, {"name": "Wrong", "workflow_access": wrong})
    kept = get_base(session, ADMIN, base)
    assert (kept["name"], kept["workflow_only"]) == ("Places", True)


def test_the_base_says_when_it_was_checked_also_when_nothing_changed(source: Source) -> None:
    session, base = source.world.session, source.base
    checked = lambda: get_base(session, ADMIN, base)["filled_at"]  # noqa: E731
    assert checked() is None
    source.world.job["meta"] = {"workflow_test_run": True}
    source.run()
    assert checked() is None
    source.world.job["meta"] = {}
    source.run()
    assert checked()
    with session() as storage:
        storage.update_base(base, {"updated_by": "anna"})
    assert source.run()["status"] == "nothing"
    assert checked()
