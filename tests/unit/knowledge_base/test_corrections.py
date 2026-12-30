"""A correction changes what was sent and nothing else, and a removal removes only what the
person saw (ADR 0086 §6)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from core.application.knowledge_base import (
    draft_saving,
    drafts,
    feedback,
    imports,
    publication,
    removal,
)
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.queries import get_card
from core.application.knowledge_base.types import create_type, update_type
from core.application.management.errors import ServiceConflictError, ServiceValidationError
from tests.unit.knowledge_base.knowledge_world import World, erase_card, person

ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
ASSISTANT = OPERATOR.model_copy(
    update={"auth_source": "pat", "token_scopes": frozenset({"knowledge.read", "knowledge.draft"})}
)
SKILL = (
    Path(__file__).resolve().parents[3]
    / "docs/agent-skills/flow-steward-operator/skills/flow-steward-load-knowledge/SKILL.md"
)
CODE = {"label": "Code", "key": "code", "kind": "text", "import_key": True}
PRICE = {"label": "Price", "key": "price", "kind": "number"}
SHELF = {"label": "Shelf", "key": "shelf", "kind": "text"}
#: Every part of a card that a person can fill in, and what it is when it is empty.
PARTS = {
    "title": "",
    "description": "",
    "entity_type": "",
    "categories": [],
    "tags": [],
    "sources": [],
    "relations": [],
    "review_by": "",
    "valid_from": "",
    "valid_to": "",
}


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def base(world: World) -> str:
    raw = {"name": "Goods", "language": "en", "audience": "all_employees"}
    base_id = create_base(world.session, ADMIN, raw)["id"]
    create_type(world.session, ADMIN, base_id, {"name": "Product", "fields": [CODE, PRICE]})
    return base_id


@pytest.fixture
def card_id(world: World, base: str) -> str:
    """A published card with every part filled in."""
    cards = [
        {"card_key": "maker", "title": "Nordex", "description": "Makes drills."},
        {
            "card_key": "p-00071",
            "title": "Core drill 52 mm",
            "description": "For concrete.",
            "entity_type": "Product",
            "fields": {"code": "00071", "price": 48.5},
            "categories": ["Tools / Drills"],
            "tags": ["wet drilling"],
            "sources": [{"title": "Price list", "url": "https://example.com/prices"}],
            "relations": [{"kind": "related", "card_key": "maker"}],
            "review_by": "2030-01-01",
            "valid_from": "2026-01-01",
            "valid_to": "2031-01-01",
        },
    ]
    done = publication.publish_cards(world.session, ADMIN, base, cards)
    return done.cards[1]["card_id"]


def _published(world: World, base: str, card_id: str) -> dict:
    card = get_card(world.session, ADMIN, base, card_id)
    links = [(link["relation"], link["title"]) for link in card["relations"]]
    return {**{part: card[part] for part in PARTS}, "fields": card["fields"], "relations": links}


def _publish(world: World, base: str, draft_id: str) -> None:
    draft = drafts.get_draft(world.session, ADMIN, base, draft_id)
    publication.publish(world.session, ADMIN, base, draft_id, draft["revision"])


def _correct(world: World, base: str, card_id: str, how: str, **parts) -> None:
    """The same correction as an assistant sends it, and as a prepared file has it."""
    if how == "assistant":
        card = {"card_id": card_id, "base_revision": 1, **parts}
        answer = draft_saving.save_draft(world.session, ASSISTANT, base, [card]).draft_id
    else:
        file = imports.read_file(json.dumps({"card_id": card_id, **parts}).encode())
        loaded = imports.prepare_batch(world.session, OPERATOR, base, file, draft_id=None)
        assert loaded["errors"] == []
        answer = loaded["draft_id"]
    _publish(world, base, answer)


@pytest.mark.parametrize("how", ["assistant", "file"])
def test_a_price_changes_and_nothing_else(world, base, card_id, how) -> None:
    before = _published(world, base, card_id)
    assert all(before.values())
    _correct(world, base, card_id, how, fields={"price": 51})
    after = _published(world, base, card_id)
    assert after == {**before, "fields": {"code": "00071", "price": 51}}


@pytest.mark.parametrize("how", ["assistant", "file"])
@pytest.mark.parametrize("empty", ["", [], None], ids=["text", "list", "null"])
@pytest.mark.parametrize("part", ["categories", "tags", "sources", "relations", "valid_to"])
def test_a_part_that_is_sent_empty_is_emptied(world, base, card_id, how, empty, part) -> None:
    if empty == ("" if isinstance(PARTS[part], list) else []):
        pytest.skip("a text is not an empty list, nor a list an empty text")
    before = _published(world, base, card_id)
    _correct(world, base, card_id, how, **{part: empty})
    assert _published(world, base, card_id) == {**before, part: PARTS[part]}


def test_a_second_save_changes_the_draft_and_not_the_published_card(world, base, card_id) -> None:
    first = draft_saving.save_draft(
        world.session, ASSISTANT, base, [{"card_id": card_id, "base_revision": 1, "tags": ["new"]}]
    )
    draft_saving.save_draft(
        world.session,
        ASSISTANT,
        base,
        [{"card_id": card_id, "base_revision": 1, "title": "Core drill"}],
        draft_id=first.draft_id,
        expected_revision=first.revision,
    )
    before = _published(world, base, card_id)
    _publish(world, base, first.draft_id)
    changed = {**before, "tags": ["new"], "title": "Core drill"}
    assert _published(world, base, card_id) == changed


def test_a_new_card_still_needs_its_text(world, base) -> None:
    draft = draft_saving.save_draft(world.session, OPERATOR, base, [{"title": "Drill"}])
    with pytest.raises(ServiceValidationError):
        _publish(world, base, draft.draft_id)


def test_the_recipe_to_fill_in_a_new_field_changes_that_field_only(world, base, card_id) -> None:
    """The example of the skill itself, sent the way an assistant sends it."""
    recipe = SKILL.read_text(encoding="utf-8").split("## Fill in from the originals")[1]
    (example,) = re.findall(r"```json\n(.+?)```", recipe.split("\n## ")[0], re.S)
    sent = {**json.loads(example), "card_id": card_id, "base_revision": 1}
    [kind] = world.storage.types(base)
    update_type(
        world.session,
        ADMIN,
        base,
        str(kind["id"]),
        {"name": "Product", "fields": [CODE, PRICE, SHELF], "revision": kind["revision"]},
    )
    before = _published(world, base, card_id)
    draft = draft_saving.save_draft(world.session, ASSISTANT, base, [sent])
    _publish(world, base, draft.draft_id)
    after = _published(world, base, card_id)
    assert after == {**before, "fields": {**before["fields"], **sent["fields"]}}
    assert after != before


def test_a_draft_someone_added_to_is_not_discarded(world, base, card_id) -> None:
    """Between opening the question and confirming it the author saved once more."""
    seen = draft_saving.save_draft(
        world.session, OPERATOR, base, [{"card_id": card_id, "title": "First"}]
    )
    draft_saving.save_draft(
        world.session,
        OPERATOR,
        base,
        [{"card_id": card_id, "title": "An hour of work"}],
        draft_id=seen.draft_id,
        expected_revision=seen.revision,
    )
    with pytest.raises(ServiceConflictError) as refused:
        drafts.discard_draft(
            world.session, ADMIN, base, seen.draft_id, expected_revision=seen.revision
        )
    assert refused.value.payload["code"] == "knowledge_draft_changed"
    assert refused.value.payload["revision"] == 2
    assert "An hour of work" in world.text_everywhere()
    drafts.discard_draft(world.session, ADMIN, base, seen.draft_id, expected_revision=2)
    assert "An hour of work" not in world.text_everywhere()


def test_a_card_someone_corrected_is_not_deleted(world, base, card_id) -> None:
    card = {"card_id": card_id, "title": "Corrected meanwhile"}
    publication.publish_cards(world.session, ADMIN, base, [card])
    with pytest.raises(ServiceConflictError) as refused:
        removal.trash_card(world.session, ADMIN, base, card_id, expected_revision=1)
    assert refused.value.payload["code"] == "knowledge_card_changed"
    assert _published(world, base, card_id)["title"] == "Corrected meanwhile"
    erase_card(world.session, ADMIN, base, card_id, expected_revision=2)
    assert "Corrected meanwhile" not in world.text_everywhere()


def test_a_report_that_came_later_stays(world, base, card_id) -> None:
    feedback.report_card(world.session, VIEWER, base, card_id, "The price is old")
    [seen] = world.storage.t["reports"]
    feedback.report_card(world.session, VIEWER, base, card_id, "The size is wrong too")
    feedback.resolve_reports(world.session, ADMIN, base, card_id, [seen["id"]])
    assert [row["message"] for row in world.storage.t["reports"]] == ["The size is wrong too"]
