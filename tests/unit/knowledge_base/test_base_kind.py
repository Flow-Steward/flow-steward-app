"""What a base holds, what it belongs to, and cards about a workflow (ADR 0086 §1)."""

from __future__ import annotations

import pytest

from core.application.knowledge_base import draft_saving, publication
from core.application.knowledge_base.bases import create_base, get_base, list_bases, update_base
from core.application.knowledge_base.queries import cards_about_workflow, get_card
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.management.errors import (
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from tests.unit.knowledge_base.knowledge_world import (
    PROJECT,
    WORKSPACE,
    World,
    person,
    token_of,
)

ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
OFF = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731
IN_PROJECT = {"belongs_to": "project", "project_id": PROJECT}


@pytest.fixture
def world() -> World:
    return World()


def _base(world: World, name: str, **raw) -> str:
    raw = {"name": name, "audience": "all_employees", **raw}
    return create_base(world.session, ADMIN, raw)["id"]


def _publish(world: World, base: str, **card) -> str:
    card = {"title": "Why nightly", "description": "Orders close at midnight", **card}
    return publication.publish_cards(world.session, ADMIN, base, [card]).cards[0]["card_id"]


def test_general_knowledge_of_the_company_is_the_default(world: World) -> None:
    view = get_base(world.session, VIEWER, _base(world, "Rules"))
    assert (view["kind"], view["belongs_to"]) == ("general", "company")
    assert (view["place_id"], view["place_name"]) == (None, "")


def test_neither_choice_changes_who_reads(world: World) -> None:
    for kind in ("general", "system", "catalogue"):
        base = _base(world, kind, kind=kind, **IN_PROJECT)
        assert get_base(world.session, VIEWER, base)["kind"] == kind
        update_base(world.session, ADMIN, base, {"audience": "administrators"})
        with pytest.raises(ServiceNotFoundError):
            get_base(world.session, VIEWER, base)


def test_only_a_person_in_the_browser_opens_a_closed_base(world: World) -> None:
    raw = {"name": "Prices we pay", "audience": "administrators"}
    base = create_base(world.session, ADMIN, raw)["id"]
    token = token_of(ADMIN)
    for audience in ("operators", "all_employees"):
        with pytest.raises(ServiceForbiddenError) as refused:
            update_base(world.session, token, base, {"audience": audience})
        assert refused.value.payload["code"] == "knowledge_audience_browser_only"
    assert update_base(world.session, token, base, {"name": "Costs"})["name"] == "Costs"
    assert update_base(world.session, ADMIN, base, {"audience": "operators"})
    # Closing it further opens nothing.
    closed = update_base(world.session, token, base, {"audience": "administrators"})
    assert closed["audience"] == "administrators"


def test_an_employee_searches_every_base(world: World) -> None:
    for name, place in (("Rules", {}), ("Shop", IN_PROJECT)):
        _publish(world, _base(world, name, kind="catalogue", **place), title=name)
    found = search(world.session, VIEWER, "midnight", embed=OFF)["results"]
    assert {hit["title"] for hit in found} == {"Rules", "Shop"}


def test_a_project_starts_with_its_own_its_workspace_and_the_company(world: World) -> None:
    other = "20000000-0000-0000-0000-0000000000ff"
    world.storage.t["places"]["project"].append(
        {"id": other, "name": "Other", "workspace_id": None}
    )
    _base(world, "Company")
    _base(world, "Support", belongs_to="workspace", workspace_id=WORKSPACE)
    _base(world, "CRM", kind="system", **IN_PROJECT)
    _base(world, "Website", kind="system", **IN_PROJECT)
    _base(world, "Elsewhere", belongs_to="project", project_id=other)
    names = lambda **raw: {b["name"] for b in list_bases(world.session, VIEWER, **raw)}  # noqa: E731
    assert names(project_id=PROJECT) == {"Company", "Support", "CRM", "Website"}
    assert names(project_id=other) == {"Company", "Elsewhere"}
    assert len(names()) == 5
    with pytest.raises(ServiceValidationError):
        names(project_id="nothing")


@pytest.mark.parametrize(
    ("raw", "path"),
    [
        ({"kind": "wiki"}, "kind"),
        ({"belongs_to": "department"}, "belongs_to"),
        ({"belongs_to": "project"}, "project_id"),
        ({"belongs_to": "workspace", "workspace_id": PROJECT}, "workspace_id"),
    ],
)
def test_a_wrong_choice_is_named(world: World, raw, path) -> None:
    with pytest.raises(ServiceValidationError) as refused:
        _base(world, "Base", **raw)
    assert [error["path"] for error in refused.value.payload["errors"]] == [path]


def test_a_deleted_project_leaves_the_base_and_asks_for_a_new_place(world: World) -> None:
    base = _base(world, "CRM", **IN_PROJECT)
    card_id = _publish(world, base)
    world.storage.t["places"]["project"].clear()
    view = get_base(world.session, ADMIN, base)
    assert (view["belongs_to"], view["place_id"]) == ("project", None)
    assert view["warnings"] == ["place_missing"]
    assert get_card(world.session, VIEWER, base, card_id)["title"] == "Why nightly"
    # Another setting can be changed before the new place is chosen.
    assert update_base(world.session, ADMIN, base, {"name": "Old CRM"})["belongs_to"] == "project"
    moved = update_base(world.session, ADMIN, base, {"belongs_to": "company"})
    assert moved["warnings"] == []


def test_a_card_about_a_workflow_is_found_by_it_and_outlives_it(world: World) -> None:
    base = _base(world, "Shop", **IN_PROJECT)
    closed = _base(world, "Secrets", audience="administrators")
    card_id = _publish(world, base, workflows=["nightly"])
    _publish(world, base, title="Unrelated")
    _publish(world, closed, title="Margin", workflows=["nightly"])
    about = cards_about_workflow(world.session, VIEWER, "nightly")["cards"]
    assert [(card["card_id"], card["base_id"]) for card in about] == [(card_id, base)]
    [link] = get_card(world.session, VIEWER, base, card_id)["workflows"]
    assert link == {"workflow_id": "nightly", "name": "Nightly report", "missing": False}

    del world.storage.t["workflows"]["nightly"]
    [link] = get_card(world.session, VIEWER, base, card_id)["workflows"]
    assert (link["name"], link["missing"]) == ("", True)
    # The marked link is kept by the next edit; a new link needs an existing workflow.
    _publish(world, base, card_id=card_id, description="Changed", workflows=["nightly"])
    assert get_card(world.session, VIEWER, base, card_id)["workflows"][0]["missing"]
    with pytest.raises(ServiceValidationError) as refused:
        draft_saving.save_draft(
            world.session, OPERATOR, base, [{"title": "X", "workflows": ["nightly"]}]
        )
    assert refused.value.payload["errors"][0]["path"] == "cards[0].workflows[0]"
