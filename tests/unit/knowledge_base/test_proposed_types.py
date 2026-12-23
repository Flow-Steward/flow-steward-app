"""An assistant proposes a type of card with its draft, and an administrator decides."""

from __future__ import annotations

import json

import pytest

from core.application.knowledge_base import imports, publication
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.draft_saving import save_draft
from core.application.knowledge_base.drafts import get_draft
from core.application.knowledge_base.proposal_review import decide_type
from core.application.knowledge_base.queries import describe_base, get_card
from core.application.knowledge_base.types import create_type
from core.application.management.errors import (
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from tests.unit.knowledge_base.knowledge_world import World, person

ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
TOUR = {
    "name": "Tour",
    "fields": [
        {"label": "Price", "kind": "number", "required": True, "filter": True},
        {"label": "Season", "kind": "choice", "options": ["Summer", "Winter"]},
    ],
}
WALK = {
    "title": "Walk",
    "description": "Two kilometres",
    "card_key": "walk",
    "entity_type": "tour",
    "fields": {"price": 30, "season": "Summer"},
}


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def base(world) -> str:
    raw = {"name": "Tours", "language": "en", "audience": "all_employees"}
    return create_base(world.session, ADMIN, raw)["id"]


def propose(world, base, *cards, types=(TOUR,), **more):
    return save_draft(
        world.session, OPERATOR, base, cards or (WALK,), proposals={"types": list(types)}, **more
    )


def decide(world, base, draft, who=ADMIN, **more):
    [proposal] = get_draft(world.session, ADMIN, base, draft.draft_id)["proposals"]["types"]
    return decide_type(world.session, who, base, draft.draft_id, proposal["type_id"], **more)


def described(world, base):
    return describe_base(world.session, VIEWER, base)["types"]


def errors(refused) -> list[tuple[str, str]]:
    return [(item["path"], item["code"]) for item in refused.value.payload["errors"]]


def test_a_proposed_type_waits_for_an_administrator(world, base) -> None:
    draft = propose(world, base)
    [proposal] = draft.proposals["types"]
    assert (proposal["name"], proposal["card_count"]) == ("Tour", 1)
    assert [(field["key"], field["required"], field["filter"]) for field in proposal["fields"]] == [
        ("price", True, True),
        ("season", False, True),
    ]
    # Nobody else can use it, and its card shows its values but is not published.
    assert described(world, base) == []
    with pytest.raises(ServiceValidationError) as refused:
        save_draft(world.session, OPERATOR, base, [{**WALK, "card_key": "other"}])
    assert ("cards[0].entity_type", "not_found") in errors(refused)
    [card] = get_draft(world.session, ADMIN, base, draft.draft_id)["cards"]
    assert card["content"]["entity_type"] == "Tour"
    assert card["content"]["fields"] == {"price": 30, "season": "Summer"}
    assert [error["code"] for error in card["errors"]] == ["not_confirmed"]
    with pytest.raises(ServiceValidationError) as refused:
        publication.publish(world.session, ADMIN, base, draft.draft_id, draft.revision)
    assert errors(refused) == [("cards[walk].entity_type", "not_confirmed")]
    with pytest.raises(ServiceForbiddenError):
        decide(world, base, draft, who=OPERATOR)


def test_a_confirmed_type_keeps_the_cards_of_its_draft(world, base) -> None:
    draft = propose(world, base)
    decided = decide(world, base, draft)
    assert decided["revision"] == draft.revision
    [added] = described(world, base)
    assert added["id"] == draft.proposals["types"][0]["type_id"]
    with pytest.raises(ServiceNotFoundError):
        decide_type(world.session, ADMIN, base, draft.draft_id, added["id"])
    done = publication.publish(world.session, ADMIN, base, draft.draft_id, draft.revision)
    card = get_card(world.session, VIEWER, base, done.cards[0]["card_id"])
    assert (card["entity_type"], card["fields"]["price"]) == ("Tour", 30)


def test_an_existing_type_can_replace_the_proposed_one(world, base) -> None:
    fields = [{"label": "Cost", "key": "cost", "kind": "number"}, {"label": "SEASON", "key": "s"}]
    fields[1]["kind"] = "text"
    known = create_type(world.session, ADMIN, base, {"name": "Trip", "fields": fields})
    draft = propose(world, base)
    with pytest.raises(ServiceValidationError) as refused:
        decide(world, base, draft, replace_with="Cruise")
    assert errors(refused) == [("replace_with", "not_found")]
    decided = decide(world, base, draft, replace_with=known["id"])
    # What was reviewed before is not what is there now.
    assert decided["revision"] == draft.revision + 1
    view = get_draft(world.session, ADMIN, base, draft.draft_id)
    [card] = view["cards"]
    assert (card["content"]["entity_type"], card["content"]["fields"]) == ("Trip", {"s": "Summer"})
    assert (card["errors"], view["proposals"]["types"]) == ([], [])
    publication.publish(world.session, ADMIN, base, draft.draft_id, decided["revision"])
    assert [item["name"] for item in described(world, base)] == ["Trip"]


def test_a_type_whose_values_do_not_fit_changes_nothing(world, base) -> None:
    fields = [{"label": "Season", "key": "season", "kind": "number"}]
    create_type(world.session, ADMIN, base, {"name": "Trip", "fields": fields})
    draft = propose(world, base)
    with pytest.raises(ServiceValidationError) as refused:
        decide(world, base, draft, replace_with="Trip")
    assert errors(refused) == [("cards[walk].fields.season", "invalid")]
    [card] = get_draft(world.session, ADMIN, base, draft.draft_id)["cards"]
    assert card["content"]["entity_type"] == "Tour"


def test_a_better_text_is_the_same_proposal(world, base) -> None:
    draft = propose(world, base)
    more = {**WALK, "card_key": "climb", "fields": {"price": 50, "guide": "Ona"}}
    better = {**TOUR, "fields": [*TOUR["fields"], {"label": "Guide", "kind": "text"}]}
    unused = {"name": "Never used", "fields": TOUR["fields"]}
    again = propose(
        world, base, more, types=(better, unused), draft_id=draft.draft_id, expected_revision=1
    )
    [proposal] = again.proposals["types"]
    assert proposal["type_id"] == draft.proposals["types"][0]["type_id"]
    assert (len(proposal["fields"]), proposal["card_count"]) == (3, 2)


@pytest.mark.parametrize(
    ("raw", "path", "code"),
    [
        ({"name": "Tour"}, "types[0].fields", "required"),
        ({**TOUR, "name": "trip"}, "types[0].name", "duplicate"),
        ({**TOUR, "colour": "red"}, "types[0].colour", "unknown_field"),
        ({**TOUR, "fields": [{"label": "A", "kind": "sum"}]}, "types[0].fields[0].kind", "invalid"),
    ],
)
def test_a_wrong_proposal_is_refused(world, base, raw, path, code) -> None:
    create_type(world.session, ADMIN, base, {"name": "Trip", "fields": TOUR["fields"]})
    with pytest.raises(ServiceValidationError) as refused:
        propose(world, base, {"title": "Walk"}, types=(raw,))
    assert errors(refused) == [(f"proposals.{path}", code)]


def test_a_file_proposes_its_type(world, base) -> None:
    def load(*lines, draft_id=None):
        first = {"type": "Tour", "key": ["code"], "proposals": {"types": [coded]}}
        body = "\n".join(json.dumps(item) for item in ({"file": first}, *lines))
        file = imports.read_file(body.encode())
        seen = world.storage.t["drafts"][draft_id]["revision"] if draft_id else None
        return imports.prepare_batch(
            world.session, OPERATOR, base, file, draft_id=draft_id, expected_revision=seen
        )

    code = {"label": "Code", "key": "code", "kind": "text", "required": True}
    coded = {**TOUR, "fields": [code, *TOUR["fields"]]}
    wrong = {"title": "Walk", "description": "x", "fields": {"code": "007", "price": "dear"}}
    # Only a line with an error uses the type: it stays proposed until the line is right.
    made = load(wrong)
    assert (made["cards"]["new"], made["error_count"]) == (0, 1)
    right = {**wrong, "line": 2, "fields": {"code": "007", "price": 30}}
    fixed = load(right, draft_id=made["draft_id"])
    assert (fixed["cards"]["new"], fixed["error_count"]) == (1, 0)
    [proposal] = fixed["proposals"]["types"]
    decide_type(world.session, ADMIN, base, made["draft_id"], proposal["type_id"])
    publication.publish(world.session, ADMIN, base, made["draft_id"], fixed["revision"])
    [row] = world.storage.published(base)
    assert (row["card_key"], row["fields_jsonb"]["price"]) == ("007", 30)
