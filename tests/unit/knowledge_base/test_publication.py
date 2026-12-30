"""Drafts, publication and history (ADR 0086 §6)."""

from __future__ import annotations

import pytest

from core.application.knowledge_base import draft_saving, drafts, publication
from core.application.knowledge_base.bases import create_base, transfer_cards
from core.application.knowledge_base.workflow_access import save_settings
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from tests.unit.knowledge_base.knowledge_world import USERS, World, person

ADMIN, OPERATOR, OTHER, VIEWER = (person(name) for name in ("anna", "oleg", "olga", "vera"))


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def base(world: World) -> str:
    return create_base(world.session, ADMIN, {"name": "Services", "audience": "all_employees"})[
        "id"
    ]


def _card(title: str = "Pets", text: str = "Dogs stay free of charge.", **more) -> dict:
    return {"title": title, "description": text, **more}


def _published(world: World, base: str, **card) -> str:
    done = publication.publish_cards(world.session, ADMIN, base, [_card(**card)])
    return done.cards[0]["card_id"]


def _text(world: World, card_id: str) -> str:
    card = world.storage.t["cards"][card_id]
    return world.storage.revision(card_id, card["published_revision"])["content_jsonb"][
        "description"
    ]


def test_stale_publish_keeps_previous_version(world: World, base: str) -> None:
    card_id = _published(world, base, text="one")
    save = lambda text, **more: draft_saving.save_draft(  # noqa: E731
        world.session, OPERATOR, base, [_card(text=text, card_id=card_id)], **more
    )
    draft = save("two")
    save("two again", draft_id=draft.draft_id, expected_revision=1)
    reviewed = save("three", draft_id=draft.draft_id, expected_revision=2)
    assert reviewed.revision == 3
    with pytest.raises(ServiceConflictError) as refused:
        publication.publish(world.session, ADMIN, base, draft.draft_id, 2)
    assert refused.value.payload["code"] == "knowledge_draft_changed"
    assert _text(world, card_id) == "one"
    publication.publish(world.session, ADMIN, base, draft.draft_id, 3)
    assert _text(world, card_id) == "three"


def test_repeating_a_publication_returns_the_same_result(world: World, base: str) -> None:
    draft = draft_saving.save_draft(world.session, OPERATOR, base, [_card()])
    first = publication.publish(world.session, ADMIN, base, draft.draft_id, 1)
    assert publication.publish(world.session, ADMIN, base, draft.draft_id, 1) == first
    assert world.storage.t["bases"][base]["snapshot_seq"] == 1
    with pytest.raises(ServiceConflictError):
        draft_saving.save_draft(
            world.session, OPERATOR, base, [_card()], draft_id=draft.draft_id, expected_revision=1
        )


def test_older_draft_cannot_undo_newer_publication(world: World, base: str) -> None:
    card_id = _published(world, base, text="one")
    first, second = (
        draft_saving.save_draft(
            world.session, OPERATOR, base, [_card(text=text, card_id=card_id)]
        ).draft_id
        for text in ("first", "second")
    )
    publication.publish(world.session, ADMIN, base, first, 1)
    with pytest.raises(ServiceConflictError) as refused:
        publication.publish(world.session, ADMIN, base, second, 1)
    assert refused.value.payload["conflicts"] == [
        {
            "card_id": card_id,
            "card_key": refused.value.payload["conflicts"][0]["card_key"],
            "title": "Pets",
            "base_revision": 1,
            "published_revision": 2,
            "reason": "newer_publication",
        }
    ]
    assert _text(world, card_id) == "first"
    # After looking at revision 2 the author keeps the text on purpose.
    seen = draft_saving.save_draft(
        world.session,
        OPERATOR,
        base,
        [_card(text="second", card_id=card_id, base_revision=2)],
        draft_id=second,
        expected_revision=1,
    )
    publication.publish(world.session, ADMIN, base, second, seen.revision)
    assert _text(world, card_id) == "second"


def test_two_new_cards_cannot_take_one_key(world: World, base: str) -> None:
    one, two = (
        draft_saving.save_draft(world.session, OPERATOR, base, [_card(card_key="pets")]).draft_id
        for _ in range(2)
    )
    publication.publish(world.session, ADMIN, base, one, 1)
    with pytest.raises(ServiceConflictError) as refused:
        publication.publish(world.session, ADMIN, base, two, 1)
    assert refused.value.payload["conflicts"][0]["reason"] == "key_taken"


def test_a_draft_does_not_bring_back_an_unpublished_card(world: World, base: str) -> None:
    card_id = _published(world, base)
    draft = draft_saving.save_draft(
        world.session, OPERATOR, base, [_card(text="new", card_id=card_id)]
    )
    publication.unpublish(world.session, ADMIN, base, card_id)
    with pytest.raises(ServiceConflictError):
        publication.publish(world.session, ADMIN, base, draft.draft_id, 1)


def test_saving_adds_cards_and_removing_is_separate(world: World, base: str) -> None:
    draft = draft_saving.save_draft(
        world.session, OPERATOR, base, [_card("A", card_key="a"), _card("B", card_key="b")]
    )
    draft_saving.save_draft(
        world.session,
        OPERATOR,
        base,
        [_card("B2", card_key="b")],
        draft_id=draft.draft_id,
        expected_revision=1,
    )
    view = drafts.get_draft(world.session, OPERATOR, base, draft.draft_id)
    assert [card["content"]["title"] for card in view["cards"]] == ["A", "B2"]
    drafts.remove_from_draft(
        world.session, OPERATOR, base, draft.draft_id, [view["cards"][0]["card_id"]]
    )
    view = drafts.get_draft(world.session, OPERATOR, base, draft.draft_id)
    assert [card["card_key"] for card in view["cards"]] == ["b"]
    assert view["revision"] == 3


def test_a_batch_is_published_whole_or_not_at_all(world: World, base: str) -> None:
    draft = draft_saving.save_draft(
        world.session, OPERATOR, base, [_card(card_key="good"), _card("", card_key="bad")]
    )
    with pytest.raises(ServiceValidationError) as refused:
        publication.publish(world.session, ADMIN, base, draft.draft_id, 1)
    assert [error["path"] for error in refused.value.payload["errors"]] == ["cards[bad].title"]
    assert world.storage.t["cards"] == {}


def _three(world: World, base: str, **more) -> tuple[str, list[str]]:
    cards = [_card(key.upper(), card_key=key) for key in ("a", "b", "c")]
    saved = draft_saving.save_draft(world.session, OPERATOR, base, cards, **more)
    return saved.draft_id, [card["card_id"] for card in saved.cards]


def test_chosen_cards_are_published_and_the_others_keep_waiting(world: World, base: str) -> None:
    draft_id, (first, second, third) = _three(world, base)
    done = publication.publish(world.session, ADMIN, base, draft_id, 1, card_ids=[first, third])
    assert {card["card_id"]: card["change"] for card in done.cards} == {first: "new", third: "new"}
    assert set(world.storage.t["cards"]) == {first, third}

    left = drafts.get_draft(world.session, OPERATOR, base, draft_id)
    assert [card["card_id"] for card in left["cards"]] == [second]
    assert (left["revision"], left["status"]) == (2, "open")
    # The part that was published is nobody's unfinished work, and is still the author's.
    assert [row["id"] for row in drafts.list_drafts(world.session, ADMIN, base)] == [draft_id]
    assert world.storage.revision(first, 1)["author"] == "oleg"
    assert world.storage.revision(first, 1)["published_by"] == "anna"

    publication.publish(world.session, ADMIN, base, draft_id, 2, card_ids=[second])
    assert drafts.list_drafts(world.session, ADMIN, base) == []
    assert set(world.storage.t["cards"]) == {first, second, third}


def test_chosen_cards_of_another_version_are_refused(world: World, base: str) -> None:
    draft_id, (first, _second, _third) = _three(world, base)
    draft_saving.save_draft(
        world.session,
        OPERATOR,
        base,
        [_card("D", card_key="d")],
        draft_id=draft_id,
        expected_revision=1,
    )
    with pytest.raises(ServiceConflictError) as refused:
        publication.publish(world.session, ADMIN, base, draft_id, 1, card_ids=[first])
    assert refused.value.payload["code"] == "knowledge_draft_changed"
    stranger = "00000000-0000-4000-8000-000000000001"
    with pytest.raises(ServiceValidationError):
        publication.publish(world.session, ADMIN, base, draft_id, 2, card_ids=[first, stranger])
    with pytest.raises(ServiceForbiddenError):
        publication.publish(world.session, OPERATOR, base, draft_id, 2, card_ids=[first])
    assert world.storage.t["cards"] == {}


def test_a_chosen_card_does_not_link_to_one_left_behind(world: World, base: str) -> None:
    draft_id, (first, second, _third) = _three(world, base)
    linked = _card("A", card_key="a", relations=[{"kind": "related", "card_id": second}])
    draft_saving.save_draft(
        world.session, OPERATOR, base, [linked], draft_id=draft_id, expected_revision=1
    )
    with pytest.raises(ServiceValidationError) as refused:
        publication.publish(world.session, ADMIN, base, draft_id, 2, card_ids=[first])
    assert [error["code"] for error in refused.value.payload["errors"]] == ["not_published"]
    # Nothing moved: the draft is as it was.
    left = drafts.get_draft(world.session, ADMIN, base, draft_id)
    assert (left["revision"], left["card_count"]) == (2, 3)
    publication.publish(world.session, ADMIN, base, draft_id, 2, card_ids=[first, second])
    assert set(world.storage.t["cards"]) == {first, second}


def test_links_to_a_card_taken_out_go_with_it(world: World, base: str) -> None:
    public = _published(world, base, card_key="public")
    draft_id, (first, second, third) = _three(world, base)
    links = [{"kind": "related", "card_id": card} for card in (second, third, public)]
    also = _card("Newer", card_key="public", card_id=public)
    draft_saving.save_draft(
        world.session,
        OPERATOR,
        base,
        [_card("A", card_key="a", relations=links), also],
        draft_id=draft_id,
        expected_revision=1,
    )
    drafts.remove_from_draft(world.session, OPERATOR, base, draft_id, [second, public])
    publication.publish(world.session, ADMIN, base, draft_id, 3)
    content = world.storage.revision(first, 1)["content_jsonb"]
    # The one that is published stays linked: only its change was taken out of the draft.
    assert [link["card_id"] for link in content["relations"]] == [third, public]


def test_a_draft_is_discarded_with_its_last_card(world: World, base: str) -> None:
    draft_id, (first, second, third) = _three(world, base)
    remove = lambda cards: drafts.remove_from_draft(  # noqa: E731
        world.session, OPERATOR, base, draft_id, cards
    )
    assert remove([first, second])["status"] == "open"
    assert remove([third])["status"] == "discarded"
    assert drafts.list_drafts(world.session, OPERATOR, base) == []


def test_a_failure_in_the_middle_leaves_nothing_behind(world: World, base: str) -> None:
    draft = draft_saving.save_draft(world.session, OPERATOR, base, [_card(), _card("Other")])
    world.storage.fail_on = "audit"
    with pytest.raises(RuntimeError):
        publication.publish(world.session, ADMIN, base, draft.draft_id, 1)
    world.storage.fail_on = None
    assert world.storage.t["cards"] == {}
    assert world.storage.t["bases"][base]["snapshot_seq"] == 0
    assert len(publication.publish(world.session, ADMIN, base, draft.draft_id, 1).cards) == 2


def test_only_an_administrator_publishes(world: World, base: str) -> None:
    save_settings(world.session, ADMIN, base, {"owner_user_id": USERS["oleg"][0]})
    draft = draft_saving.save_draft(world.session, OPERATOR, base, [_card()])
    for attempt in (
        lambda: publication.publish(world.session, OPERATOR, base, draft.draft_id, 1),
        lambda: publication.publish_cards(world.session, OPERATOR, base, [_card()]),
        lambda: draft_saving.save_draft(world.session, VIEWER, base, [_card()]),
    ):
        with pytest.raises(ServiceForbiddenError):
            attempt()
    assert world.storage.t["cards"] == {}


def test_a_draft_is_seen_by_its_author_and_administrators(world: World, base: str) -> None:
    draft = draft_saving.save_draft(world.session, OPERATOR, base, [_card()])
    for reader in (OPERATOR, ADMIN):
        assert drafts.get_draft(world.session, reader, base, draft.draft_id)["cards"]
    with pytest.raises(ServiceNotFoundError):
        drafts.get_draft(world.session, OTHER, base, draft.draft_id)
    assert drafts.list_drafts(world.session, OTHER) == []
    assert [item["id"] for item in drafts.list_drafts(world.session, OPERATOR)] == [draft.draft_id]
    # On the page of the base an administrator learns of it too. A colleague does not.
    for reader, seen in ((ADMIN, [draft.draft_id]), (OPERATOR, [draft.draft_id]), (OTHER, [])):
        assert [item["id"] for item in drafts.list_drafts(world.session, reader, base)] == seen
    assert drafts.list_drafts(world.session, ADMIN) == []


def test_review_queue_return_and_resend(world: World, base: str) -> None:
    draft = draft_saving.save_draft(world.session, OPERATOR, base, [_card()])
    assert drafts.review_queue(world.session, ADMIN) == []
    drafts.submit_draft(world.session, OPERATOR, base, draft.draft_id, expected_revision=1)
    assert [item["first_title"] for item in drafts.review_queue(world.session, ADMIN)] == ["Pets"]
    with pytest.raises(ServiceForbiddenError):
        drafts.return_draft(world.session, OPERATOR, base, draft.draft_id, comment="no")
    drafts.return_draft(world.session, ADMIN, base, draft.draft_id, comment="Name the price")
    assert drafts.review_queue(world.session, ADMIN) == []
    assert drafts.list_drafts(world.session, OPERATOR)[0]["comment"] == "Name the price"
    changed = draft_saving.save_draft(
        world.session,
        OPERATOR,
        base,
        [_card(card_key="p")],
        draft_id=draft.draft_id,
        expected_revision=draft.revision,
    )
    assert changed.status == "open"


def test_an_administrators_assistant_draft_waits_for_the_person(world: World, base: str) -> None:
    draft_saving.save_draft(world.session, ADMIN, base, [_card()], via="mcp")
    assert len(drafts.review_queue(world.session, ADMIN)) == 1


def test_a_draft_saved_with_a_token_is_marked_as_an_assistants(world: World, base: str) -> None:
    token = OPERATOR.model_copy(
        update={
            "auth_source": "pat",
            "token_scopes": frozenset({"knowledge.read", "knowledge.draft"}),
        }
    )
    for scope, via in ((token, "mcp"), (OPERATOR, "interface")):
        saved = draft_saving.save_draft(world.session, scope, base, [_card()])
        draft = drafts.get_draft(world.session, OPERATOR, base, saved.draft_id)
        assert draft["arrived_via"] == via


def test_a_repeated_save_creates_no_second_draft(world: World, base: str) -> None:
    one, two = (
        draft_saving.save_draft(world.session, OPERATOR, base, [_card()], idempotency_key="k")
        for _ in range(2)
    )
    assert (two.draft_id, two.revision, two.repeated) == (one.draft_id, 1, True)
    other = draft_saving.save_draft(world.session, OTHER, base, [_card()], idempotency_key="k")
    assert other.draft_id != one.draft_id


def test_an_unchanged_card_gets_no_new_revision(world: World, base: str) -> None:
    card_id = _published(world, base)
    again = publication.publish_cards(world.session, ADMIN, base, [_card(card_id=card_id)])
    assert again.cards == ({"card_id": card_id, "revision": 1, "change": "unchanged"},)


def test_unpublish_and_restore(world: World, base: str) -> None:
    card_id = _published(world, base, text="one")
    publication.publish_cards(world.session, ADMIN, base, [_card(text="two", card_id=card_id)])
    publication.unpublish(world.session, ADMIN, base, card_id)
    assert world.storage.t["cards"][card_id]["published_revision"] is None
    assert card_id not in world.storage.t["passages"]
    back = publication.restore(world.session, ADMIN, base, card_id)
    assert (back["revision"], _text(world, card_id)) == (3, "two")
    assert publication.restore(world.session, ADMIN, base, card_id, 1)["revision"] == 4
    assert _text(world, card_id) == "one"


def test_cards_of_one_draft_link_to_each_other(world: World, base: str) -> None:
    publication.publish_cards(
        world.session,
        ADMIN,
        base,
        [
            _card("Pets", card_key="pets", relations=[{"kind": "applies_to", "card_key": "rooms"}]),
            _card("Rooms", card_key="rooms"),
        ],
    )
    (relation,) = world.storage.t["relations"]
    assert (relation["kind"], relation["author"]) == ("applies_to", "anna")


def test_a_link_needs_a_published_card_of_the_same_account(world: World, base: str) -> None:
    with pytest.raises(ServiceValidationError) as refused:
        draft_saving.save_draft(
            world.session,
            OPERATOR,
            base,
            [_card(relations=[{"kind": "related", "card_key": "nothing"}])],
        )
    assert refused.value.payload["errors"][0]["path"] == "cards[0].relations[0].card_id"
    target = _published(world, base, title="Rooms")
    draft = draft_saving.save_draft(
        world.session,
        OPERATOR,
        base,
        [_card(relations=[{"kind": "related", "card_id": target}])],
    )
    publication.unpublish(world.session, ADMIN, base, target)
    with pytest.raises(ServiceValidationError) as refused:
        publication.publish(world.session, ADMIN, base, draft.draft_id, 1)
    assert refused.value.payload["errors"][0]["code"] == "not_published"


def test_a_link_to_a_closed_card_is_neither_shown_nor_lost(world: World, base: str) -> None:
    closed = create_base(world.session, ADMIN, {"name": "Purchase prices"})["id"]
    secret = _published(world, closed, title="Cost of a room")
    card_id = _published(world, base, relations=[{"kind": "related", "card_id": secret}])
    # An operator cannot link to it, and learns nothing by trying.
    with pytest.raises(ServiceValidationError) as refused:
        draft_saving.save_draft(
            world.session,
            OPERATOR,
            base,
            [_card(relations=[{"kind": "related", "card_id": secret}])],
        )
    assert "Cost" not in str(refused.value.payload)
    draft = draft_saving.save_draft(
        world.session, OPERATOR, base, [_card(text="new", card_id=card_id, relations=[])]
    )
    view = drafts.get_draft(world.session, OPERATOR, base, draft.draft_id)
    assert view["cards"][0]["content"]["relations"] == []
    assert view["cards"][0]["published"]["relations"] == []
    publication.publish(world.session, ADMIN, base, draft.draft_id, 1)
    assert [r["target"] for r in world.storage.t["relations"]] == [secret]


def test_all_cards_of_one_person_move_to_another(world: World, base: str) -> None:
    card_id = _published(world, base)
    moved = transfer_cards(
        world.session, ADMIN, base, from_user_id=USERS["anna"][0], to_user_id=USERS["oleg"][0]
    )
    assert moved == 1
    assert world.storage.t["cards"][card_id]["owner_user_id"] == USERS["oleg"][0]


def test_a_draft_that_names_nobody_keeps_who_looks_after_the_card(world: World, base: str) -> None:
    card_id = _published(world, base)
    anna = USERS["anna"][0]
    draft = draft_saving.save_draft(
        world.session, OPERATOR, base, [_card(text="new", card_id=card_id)]
    )
    [card] = drafts.get_draft(world.session, OPERATOR, base, draft.draft_id)["cards"]
    assert card["owner_user_id"] == anna
    publication.publish(world.session, ADMIN, base, draft.draft_id, 1)
    assert world.storage.t["cards"][card_id]["owner_user_id"] == anna
