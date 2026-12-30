"""Knowledge bases in workflows (ADR 0086 §3 and §12): what a run may do, and what it gets."""

from __future__ import annotations

from dataclasses import replace

import pytest

from core.application.knowledge_base import publication, relation_kinds, removal
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.run_access import WorkflowRun, add_run_policy, run_scope
from core.application.knowledge_base.run_actions import run_action
from core.application.knowledge_base.run_cards import record_run_cards, runs_of_card
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.types import create_type
from core.application.knowledge_base.workflow_access import (
    change_workflow_access,
    save_settings,
    workflow_access,
)
from core.application.knowledge_base.workflow_readiness import offered_bases, step_issues
from core.application.management.errors import ServiceError, ServiceForbiddenError
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, PROJECT, World, person

ADMIN, OPERATOR, VIEWER = (person(name) for name in ("anna", "oleg", "vera"))
RUN = WorkflowRun("job-1", ACCOUNT, PROJECT, "nightly")
ROWS = [
    {
        "card_key": "P-1",
        "title": "Gate Enamel",
        "description": "For metal.",
        "fields": {"price": 19.5},
    },
    {
        "card_key": "P-2",
        "title": "Floor Oil",
        "description": "For wood.",
        "fields": {"price": 24.0},
    },
]


@pytest.fixture
def world() -> World:
    return World()


def _base(world: World, name: str = "Paints", *, read=False, update=False, **more) -> str:
    values = {"name": name, "audience": "all_employees", **more}
    base_id = create_base(world.session, ADMIN, values)["id"]
    create_type(
        world.session,
        ADMIN,
        base_id,
        {"name": "Paint", "fields": [{"key": "price", "label": "Price", "kind": "number"}]},
    )
    change_workflow_access(world.session, ADMIN, base_id, read=read, update=update)
    return base_id


def _run(world: World, base_ids, action: str, *, run=RUN, key="run:1", **request) -> dict:
    named = [base_ids] if isinstance(base_ids, str) else base_ids
    return run_action(
        world.session,
        run_scope(run, named),
        action,
        request,
        embed=lambda _account, _text: QueryVector(SemanticState.OFF),
        idempotency_key=key,
    )


def _refused(code: str, *args, **kwargs) -> ServiceError:
    with pytest.raises(ServiceError) as refused:
        _run(*args, **kwargs)
    assert refused.value.payload["code"] == code
    return refused.value


def _rows(**more) -> list[dict]:
    return [{**row, "entity_type": "Paint", **more} for row in ROWS]


def _fill(world: World, base_id: str) -> list[str]:
    done = publication.publish_cards(world.session, ADMIN, base_id, _rows())
    return [card["card_id"] for card in done.cards]


# -- the two switches ------------------------------------------------------------------------


def test_allow_is_not_select(world: World) -> None:
    allowed, other = _base(world, read=True), _base(world, "Prices", read=True)
    first, _second = _fill(world, allowed)
    _refused("knowledge_card_not_found", world, [other], "get", card_id=first)
    scope = run_scope(RUN, [other])
    assert allowed not in scope.base_ids
    found = _run(world, [other], "search", query="Gate Enamel")
    assert found["results"] == []


def test_both_switches_start_off(world: World) -> None:
    base_id = create_base(world.session, ADMIN, {"name": "New", "audience": "all_employees"})["id"]
    assert workflow_access(world.session, ADMIN, base_id) == {
        "read": False,
        "update": False,
        "only": False,
        "workflows": [],
        "cards_of_people": {"corrected": 0, "withdrawn": 0, "own": 0},
    }
    _refused("knowledge_workflow_read_off", world, base_id, "list")
    _refused("knowledge_workflow_update_off", world, base_id, "save_draft", cards=_rows())


def test_update_does_not_allow_read(world: World) -> None:
    base_id = _base(world, update=True)
    _fill(world, base_id)
    for action, request in (
        ("search", {"query": "metal"}),
        ("list", {}),
        ("get", {"card_key": "P-1"}),
    ):
        _refused("knowledge_workflow_read_off", world, base_id, action, **request)
    changed = {"card_key": "P-1", "title": "New name", "description": "For doors."}
    saved = _run(world, base_id, "save_draft", cards=[changed])
    published = _run(world, base_id, "publish", draft=saved)
    # Nothing of what is published comes back: only identifiers and what changed.
    for result in (saved, published):
        assert "For metal" not in str(result) and "Gate Enamel" not in str(result)
        assert result["counts"] == {"new": 0, "changed": 1, "unchanged": 0}
        assert all(
            set(card) <= {"card_id", "card_key", "change", "revision"} for card in result["cards"]
        )


def test_switched_off_during_a_pause(world: World) -> None:
    base_id = _base(world, read=True, update=True)
    _fill(world, base_id)
    saved = _run(world, base_id, "save_draft", cards=[{**_rows()[0], "title": "Later"}])
    change_workflow_access(world.session, ADMIN, base_id, read=False, update=False)
    _refused("knowledge_workflow_update_off", world, base_id, "publish", draft=saved)
    _refused("knowledge_workflow_read_off", world, base_id, "list")


def test_a_base_closed_after_it_was_chosen(world: World) -> None:
    base_id = _base(world, read=True, update=True)
    _fill(world, base_id)
    save_settings(world.session, ADMIN, base_id, {"audience": "operators"})
    # Only a step marks its run; a run that goes on without the mark reads nothing.
    _refused("knowledge_base_closed_meanwhile", world, base_id, "list")
    _refused("knowledge_base_closed_meanwhile", world, base_id, "save_draft", cards=_rows())
    removal.archive_base(world.session, ADMIN, base_id, archived=True)
    _refused("knowledge_base_archived", world, base_id, "list")


def test_a_base_of_a_publisher_takes_no_updates(world: World) -> None:
    base_id = _base(world, read=True, update=True)
    world.storage.t["bases"][base_id]["read_only"] = True
    _refused("knowledge_base_read_only", world, base_id, "save_draft", cards=_rows())
    assert _run(world, base_id, "list")["total"] == 0


def test_only_an_administrator_in_the_browser_changes_the_switches(world: World) -> None:
    base_id = _base(world)
    token = ADMIN.model_copy(
        update={"auth_source": "pat", "token_scopes": frozenset({"admin:all"})}
    )
    with pytest.raises(ServiceForbiddenError):
        change_workflow_access(world.session, token, base_id, read=True, update=True)
    for scope in (OPERATOR, VIEWER, run_scope(RUN, [base_id])):
        with pytest.raises(ServiceForbiddenError):
            change_workflow_access(world.session, scope, base_id, read=True, update=True)
    assert workflow_access(world.session, ADMIN, base_id)["read"] is False


def test_an_ordinary_change_of_settings_leaves_the_switches(world: World) -> None:
    base_id = _base(world, read=True)
    save_settings(world.session, ADMIN, base_id, {"name": "Colours", "workflow_update": True})
    access = workflow_access(world.session, ADMIN, base_id)
    assert (access["read"], access["update"]) == (True, False)


def test_the_page_names_the_workflows_that_chose_the_base(world: World) -> None:
    base_id = _base(world, read=True)
    world.storage.t["uses"] = [("nightly", "search", base_id), ("nightly", "publish", base_id)]
    done = change_workflow_access(world.session, ADMIN, base_id, read=False, update=False)
    assert done["workflows"] == [
        {"workflow_id": "nightly", "name": "Nightly report", "reads": True, "updates": True}
    ]


def test_a_policy_only_narrows(world: World) -> None:
    base_id = _base(world, read=True)
    seen = []

    def policy(run, base, use):
        seen.append((run.invoked_by, run.project_id, run.workflow_id, base, use))
        return use != "read"

    remove = add_run_policy(policy)
    try:
        run = replace(RUN, invoked_by=("parent",))
        _refused("knowledge_run_refused", world, base_id, "list", run=run)
        # It is not asked where the switch already refused, and cannot allow it.
        _refused("knowledge_workflow_update_off", world, base_id, "save_draft", cards=_rows())
    finally:
        remove()
    assert seen == [(("parent",), PROJECT, "nightly", base_id, "read")]
    assert _run(world, base_id, "list")["total"] == 0


def test_another_account_and_an_unknown_base(world: World) -> None:
    base_id = _base(world, read=True)
    stranger = replace(RUN, account_id="00000000-0000-0000-0000-0000000000ff")
    _refused("knowledge_base_not_found", world, base_id, "list", run=stranger)
    _refused("knowledge_base_not_found", world, "not-an-id", "list")


# -- reading ---------------------------------------------------------------------------------


def test_reading_actions(world: World) -> None:
    base_id = _base(world, read=True)
    first, _second = _fill(world, base_id)
    found = _run(world, base_id, "search", query="Gate Enamel", limit=1)
    assert [card["card_id"] for card in found["results"]] == [first]
    card = _run(world, base_id, "get", card_key="P-1")
    assert (card["card_id"], card["fields"]["price"]) == (first, 19.5)
    assert _run(world, base_id, "get", card_id=first)["title"] == "Gate Enamel"
    _refused("knowledge_card_not_found", world, base_id, "get", card_key="P-9")
    _refused("knowledge_step_invalid", world, base_id, "get")
    some = _run(world, base_id, "list", limit=1, sort="title")
    assert (some["total"], some["complete"], len(some["cards"])) == (2, False, 1)
    every = _run(world, base_id, "list", filters={"entity_type": "Paint"})
    assert (every["complete"], len(every["cards"])) == (True, 2)
    _refused("knowledge_step_invalid", world, base_id, "delete")


def test_links_name_no_card_of_a_base_outside_the_step(world: World) -> None:
    paints, suppliers = _base(world, read=True), _base(world, "Suppliers", read=True)
    kind = relation_kinds.create_kind(
        world.session, ADMIN, {"name": "supplied by", "meaning": "Who delivers it"}
    )["kind"]
    supplier = publication.publish_cards(
        world.session, ADMIN, suppliers, [{"title": "Marlwick", "description": "Coatings."}]
    ).cards[0]["card_id"]
    linked = {**_rows()[0], "relations": [{"kind": kind, "card_id": supplier}]}
    publication.publish_cards(world.session, ADMIN, paints, [linked])
    alone = _run(world, paints, "get", card_key="P-1")
    assert alone["relations"] == [] and "Marlwick" not in str(alone)
    found = _run(world, [paints, suppliers], "search", query="Gate Enamel")
    links = [link["title"] for card in found["results"] for link in card["relations"]]
    assert "Marlwick" in links


# -- updating --------------------------------------------------------------------------------


def test_save_draft_then_publish(world: World) -> None:
    base_id = _base(world, read=True, update=True)
    saved = _run(world, base_id, "save_draft", cards=_rows())
    assert (saved["revision"], saved["counts"]["new"]) == (1, 2)
    # Tried again after an interruption, the step finds its draft.
    again = _run(world, base_id, "save_draft", cards=_rows())
    assert again == saved
    done = _run(world, base_id, "publish", draft=saved)
    assert _run(world, base_id, "publish", draft=saved)["cards"] == done["cards"]
    prices = {c["card_key"]: c["fields"]["price"] for c in _run(world, base_id, "list")["cards"]}
    assert prices == {"P-1": 19.5, "P-2": 24.0}
    history = world.storage.t["bases"][base_id]["snapshot_seq"]
    same = _run(world, base_id, "save_draft", key="run:2", cards=_rows())
    assert same["counts"] == {"new": 0, "changed": 0, "unchanged": 2}
    assert _run(world, base_id, "publish", draft=same)["counts"]["unchanged"] == 2
    assert world.storage.t["bases"][base_id]["snapshot_seq"] >= history


def test_a_workflow_publishes_only_its_own_draft(world: World) -> None:
    base_id = _base(world, update=True)
    saved = _run(world, base_id, "save_draft", cards=_rows())
    other = replace(RUN, workflow_id="another")
    _refused("knowledge_draft_not_found", world, base_id, "publish", run=other, draft=saved)
    stale = {**saved, "revision": 7}
    _refused("knowledge_draft_changed", world, base_id, "publish", draft=stale)
    _refused("knowledge_step_invalid", world, base_id, "publish", draft="draft-1")


def test_a_wrong_row_is_named(world: World) -> None:
    base_id = _base(world, update=True)
    rows = _rows()
    rows[1] = {**rows[1], "fields": {"price": "a lot"}}
    refused = _refused("knowledge_card_invalid", world, base_id, "save_draft", cards=rows)
    assert "cards[1]" in str(refused.payload["errors"])
    assert world.storage.t["drafts"] == {}


def test_a_test_run_shows_the_change_and_writes_nothing(world: World) -> None:
    base_id = _base(world, read=True, update=True)
    _fill(world, base_id)
    before = world.text_everywhere()
    run = replace(RUN, test_run=True)
    changed = [{**_rows()[0], "title": "Gate Enamel Plus"}, {**_rows()[1], "card_key": "P-3"}]
    saved = _run(world, base_id, "save_draft", run=run, cards=changed)
    assert saved["test_run"] and saved["counts"] == {"new": 1, "changed": 1, "unchanged": 0}
    done = _run(world, base_id, "publish", run=run, draft=saved)
    assert done["test_run"] and done["counts"] == saved["counts"]
    assert world.text_everywhere() == before
    # Reading works in a Test Run as it does later.
    assert _run(world, base_id, "list", run=run)["total"] == 2


# -- traces of a run ---------------------------------------------------------------------------


def test_a_run_is_found_by_the_card_it_used(world: World) -> None:
    base_id = _base(world, read=True)
    first, second = _fill(world, base_id)
    found = _run(world, base_id, "get", card_id=first)
    record_run_cards(world.session, RUN, "ask", "get", base_id, found)
    shown = runs_of_card(world.session, ADMIN, base_id, first)
    assert [(row["job_id"], row["step_id"], row["revision"]) for row in shown["runs"]] == [
        ("job-1", "ask", 1)
    ]
    assert runs_of_card(world.session, ADMIN, base_id, second)["runs"] == []
    assert world.storage.t["reading_runs"] == ["job-1"]
    assert "For metal" not in str(world.storage.t["run_cards"])
    with pytest.raises(ServiceForbiddenError):
        runs_of_card(world.session, OPERATOR, base_id, first)


# -- before the run ----------------------------------------------------------------------------


def test_draft_reports_missing_permission(world: World) -> None:
    read_only = _base(world, read=True)
    config = {"action": "save_draft", "base_ids": [read_only]}
    issue = step_issues(world.storage, ACCOUNT, config, "steps.save")[0]
    assert issue["code"] == "workflow.step_knowledge_base_not_allowed"
    assert issue["setup_url"] == f"/knowledge/{read_only}"
    assert "Paints" not in str(issue)
    assert step_issues(world.storage, ACCOUNT, {**config, "action": "search"}, "s") == []
    assert step_issues(world.storage, ACCOUNT, {"action": "search", "base_ids": []}, "s")


def test_a_step_is_offered_only_what_it_may_use(world: World) -> None:
    reads, updates = _base(world, "Read", read=True), _base(world, "Update", update=True)
    _base(world, "Neither")
    closed = _base(world, "Closed", read=True)
    save_settings(world.session, ADMIN, closed, {"audience": "administrators"})
    # Whoever may not read a base does not learn that it exists.
    offered = {item["id"]: item["actions"] for item in offered_bases(world.storage, OPERATOR)}
    assert offered == {
        reads: ["search", "get", "list"],
        updates: ["compare", "save_draft", "publish", "save_links"],
    }
    marked = {item["id"] for item in offered_bases(world.storage, ADMIN) if item["restricted_runs"]}
    assert marked == {closed}
    config = {"action": "search", "base_ids": [closed]}
    assert step_issues(world.storage, ACCOUNT, config, "s") == []
    limited = OPERATOR.model_copy(
        update={"auth_source": "pat", "token_scopes": frozenset({"workflows:write"})}
    )
    assert offered_bases(world.storage, limited) == []
