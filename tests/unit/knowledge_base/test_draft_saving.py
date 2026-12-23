"""Saving again, saving late, and what a draft may show (ADR 0086 §2, §6)."""

from __future__ import annotations

import pytest

from core.application.knowledge_base import draft_saving, drafts, publication, removal
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.chunking import MAX_HEADING, card_passages
from core.application.knowledge_base.queries import card_history, get_card
from core.application.management.errors import ServiceConflictError, ServiceValidationError
from tests.unit.knowledge_base.knowledge_world import World, person

ADMIN, OPERATOR = person("anna"), person("oleg")
ASSISTANT = OPERATOR.model_copy(
    update={"auth_source": "pat", "token_scopes": frozenset({"knowledge.read", "knowledge.draft"})}
)


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def base(world: World) -> str:
    return _base(world, "Services", "all_employees")


def _base(world: World, name: str, audience: str) -> str:
    return create_base(world.session, ADMIN, {"name": name, "audience": audience})["id"]


def _card(title: str = "Pets", text: str = "Dogs stay free of charge.", **more) -> dict:
    return {"title": title, "description": text, **more}


def _publish(world: World, base: str, **card) -> str:
    done = publication.publish_cards(world.session, ADMIN, base, [_card(**card)])
    return done.cards[0]["card_id"]


def _refused(world: World, base: str, scope, card: dict, **more) -> list[dict]:
    with pytest.raises(ServiceValidationError) as refused:
        draft_saving.save_draft(world.session, scope, base, [card], **more)
    return refused.value.payload["errors"]


def test_a_withdrawn_card_is_not_named_to_an_operator(world: World, base: str) -> None:
    target = _publish(world, base, title="Secret offer", card_key="offer")
    card_id = _publish(world, base, relations=[{"kind": "related", "card_id": target}])
    draft = draft_saving.save_draft(
        world.session, OPERATOR, base, [_card(card_id=card_id, text="new")]
    )
    shown = lambda who: repr(  # noqa: E731
        (
            card_history(world.session, who, base, card_id),
            drafts.get_draft(world.session, who, base, draft.draft_id),
        )
    )
    assert "Secret offer" in shown(OPERATOR)
    publication.unpublish(world.session, ADMIN, base, target)
    assert "Secret offer" not in shown(OPERATOR)
    assert "Secret offer" in shown(ADMIN)
    for link in ({"card_id": target}, {"card_key": "offer"}):
        (error,) = _refused(world, base, OPERATOR, _card(relations=[{"kind": "related", **link}]))
        assert error["code"] == "not_found"


def test_a_card_of_an_archived_base_is_not_named_to_an_operator(world: World, base: str) -> None:
    archived = _base(world, "Old", "all_employees")
    target = _publish(world, archived, title="Secret offer")
    card_id = _publish(world, base, relations=[{"kind": "related", "card_id": target}])
    removal.archive_base(world.session, ADMIN, archived)
    assert "Secret offer" not in repr(card_history(world.session, OPERATOR, base, card_id))


def test_published_text_beside_a_draft_is_a_recorded_read(world: World) -> None:
    closed = _base(world, "Prices", "operators")
    card_id = _publish(world, closed)
    draft = draft_saving.save_draft(world.session, OPERATOR, closed, [_card(card_id=card_id)])
    world.storage.t["audits"].clear()
    drafts.get_draft(world.session, OPERATOR, closed, draft.draft_id)
    (read,) = world.storage.t["audits"]
    assert (read["command"], read["how"], read["card_ids"]) == ("read", "draft", [card_id])


def test_a_title_from_another_closed_base_is_a_recorded_read(world: World, base: str) -> None:
    closed = _base(world, "Prices", "operators")
    target = _publish(world, closed, title="Margin")
    card_id = _publish(world, base, relations=[{"kind": "related", "card_id": target}])
    world.storage.t["audits"].clear()
    card = get_card(world.session, OPERATOR, base, card_id)
    assert [link["title"] for link in card["relations"]] == ["Margin"]
    (read,) = world.storage.t["audits"]
    assert (read["base_id"], read["how"], read["card_ids"]) == (closed, "link", [target])


def test_the_same_request_later_is_a_new_draft(world: World, base: str) -> None:
    save = lambda: draft_saving.save_draft(  # noqa: E731
        world.session, OPERATOR, base, [_card(card_key="pets")], idempotency_key="k"
    )
    first, again = save(), save()
    assert (again.draft_id, again.repeated) == (first.draft_id, True)
    assert again.cards[0]["card_id"] == first.cards[0]["card_id"]
    # Changed since: what is asked for now is not in it any more.
    draft_saving.save_draft(
        world.session,
        OPERATOR,
        base,
        [_card(card_key="pets", text="other")],
        draft_id=first.draft_id,
        expected_revision=1,
    )
    second = save()
    assert second.draft_id != first.draft_id and not second.repeated
    drafts.discard_draft(
        world.session, OPERATOR, base, second.draft_id, expected_revision=second.revision
    )
    third = save()
    assert third.draft_id not in (first.draft_id, second.draft_id) and third.cards


def test_publishing_twice_after_a_lost_answer_makes_one_card(world: World, base: str) -> None:
    card = _card(card_key="card-1", base_revision=0)
    first = publication.publish_cards(world.session, ADMIN, base, [card])
    again = publication.publish_cards(world.session, ADMIN, base, [card])
    assert again.cards == ({**first.cards[0], "change": "unchanged"},)
    assert len(world.storage.t["cards"]) == 1
    # Another text under the same key is not taken for a repeat.
    with pytest.raises(ServiceConflictError):
        publication.publish_cards(
            world.session, ADMIN, base, [_card(card_key="card-1", base_revision=0, text="new")]
        )


def test_a_draft_is_changed_only_by_whoever_has_seen_its_latest_state(
    world: World, base: str
) -> None:
    draft = draft_saving.save_draft(world.session, OPERATOR, base, [_card(card_key="pets")])
    (error,) = _refused(
        world, base, OPERATOR, _card(card_key="pets", text="x"), draft_id=draft.draft_id
    )
    assert error["path"] == "expected_revision"


def test_an_assistant_names_the_revision_it_corrects(world: World, base: str) -> None:
    card_id = _publish(world, base)
    (error,) = _refused(world, base, ASSISTANT, _card(card_id=card_id, text="new"))
    assert (error["path"], error["code"]) == ("cards[0].base_revision", "required")
    _publish(world, base, card_id=card_id, text="corrected meanwhile", base_revision=1)
    draft = draft_saving.save_draft(
        world.session, ASSISTANT, base, [_card(card_id=card_id, text="new", base_revision=1)]
    )
    with pytest.raises(ServiceConflictError) as refused:
        publication.publish(world.session, ADMIN, base, draft.draft_id, 1)
    assert refused.value.payload["code"] == "knowledge_card_conflict"


def test_a_draft_an_assistant_wrote_in_stays_marked(world: World, base: str) -> None:
    draft = draft_saving.save_draft(world.session, OPERATOR, base, [_card(card_key="pets")])
    via = lambda: drafts.get_draft(  # noqa: E731
        world.session, OPERATOR, base, draft.draft_id
    )["arrived_via"]
    assert via() == "interface"
    for revision, scope in ((1, ASSISTANT), (2, OPERATOR)):
        draft_saving.save_draft(
            world.session,
            scope,
            base,
            [_card(card_key="pets", text=str(revision))],
            draft_id=draft.draft_id,
            expected_revision=revision,
        )
        assert via() == "mcp"


def test_an_endless_heading_is_cut_like_text() -> None:
    long = "# " + "word " * 4000
    passages = card_passages({"title": "T", "description": f"{long}\n\nText"}, "k")
    assert max(len(row["heading"]) for row in passages) <= MAX_HEADING
    assert max(len(row["body"]) for row in passages) <= 1500
