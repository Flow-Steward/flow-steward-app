"""Restricted runs (ADR 0086 §4): when a run is marked, and what everybody else still sees."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from core.application.knowledge_base import postgres, semantic
from core.application.knowledge_base.access import Action, authorize
from core.application.knowledge_base.bases import base_access, create_base
from core.application.knowledge_base.publication import publish_cards
from core.application.knowledge_base.restricted_run import (
    FAILED_MESSAGE,
    OPEN_QUERIES,
    OpenStore,
    RestrictedRunError,
    enter_bases,
    file_is_open,
    for_viewer,
    guard_run_queries,
    open_decision,
    open_event_payload,
    open_records,
    open_row,
    open_run_meta,
    sees_whole_runs,
)
from core.application.knowledge_base.run_access import WorkflowRun, add_run_policy, run_scope
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.types import create_type
from core.application.knowledge_base.workflow_access import change_workflow_access, save_settings
from core.application.management.errors import ServiceForbiddenError
from core.application.management.query_services import JobQueryService
from core.application.management.scope import ScopeContext
from core.application.orchestration import knowledge_base_step_runtime as runtime
from core.infrastructure.db import platform_stores
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, PROJECT, World, person

ADMIN, OPERATOR, VIEWER = person("anna"), person("oleg"), person("vera")
COST, SUPPLIER = "73.41", "PRIVATE-SUPPLIER"
RUN = WorkflowRun("job-1", ACCOUNT, PROJECT, "quote")


class Store:
    """Knows which runs are marked."""

    def __init__(self, *restricted: str) -> None:
        self.restricted = set(restricted)

    def restricted_job_ids(self, job_ids):
        return frozenset(str(item) for item in job_ids) & self.restricted


@pytest.fixture
def world(monkeypatch) -> World:
    world = World()
    job = {
        "id": "job-1",
        "account_id": ACCOUNT,
        "project_id": PROJECT,
        "selected_workflow": "quote",
        "meta": {},
    }
    monkeypatch.setattr(runtime, "_store", lambda: SimpleNamespace(get_job=lambda _id: job))
    monkeypatch.setattr(postgres, "postgres_session", lambda _store: world.session)
    off = SimpleNamespace(query=lambda _account, _text: QueryVector(SemanticState.OFF))
    monkeypatch.setattr(semantic, "SemanticIndex", lambda _store: off)
    return world


def _base(world: World, audience: str) -> str:
    base_id = create_base(world.session, ADMIN, {"name": "Costs", "audience": audience})["id"]
    fields = [{"key": "cost", "label": "Cost", "kind": "number"}]
    create_type(world.session, ADMIN, base_id, {"name": "Part", "fields": fields})
    card = {
        "card_key": "A-1",
        "title": "Bracket",
        "description": SUPPLIER,
        "entity_type": "Part",
        "fields": {"cost": float(COST)},
    }
    publish_cards(world.session, ADMIN, base_id, [card])
    change_workflow_access(world.session, ADMIN, base_id, read=True, update=True)
    return base_id


def _get(*bases: str) -> dict:
    config = {"action": "get", "base_ids": list(bases), "card_key": "A-1"}
    return runtime.execute_knowledge_base_step(
        {**config, "result_target": "state.card"},
        {"job_id": "job-1"},
        step_id="cost",
        step_execution_id="e1",
    )


def _marks(world: World) -> list[str]:
    return world.storage.t["restricted_runs"]


# -- the mark ------------------------------------------------------------------------------
@pytest.mark.parametrize("audience", ["operators", "administrators"])
def test_a_run_is_marked_before_it_reads_a_base_not_open_to_all(world, audience, monkeypatch):
    base = _base(world, audience)
    seen = []
    monkeypatch.setattr(runtime, "run_action", lambda *_a, **_k: seen.append(list(_marks(world))))
    _get(base)
    assert seen == [["job-1"]]


def test_a_closed_card_reaches_the_steps_of_the_run(world) -> None:
    done = _get(_base(world, "administrators"))
    assert done["ok"] and done["result"]["fields"]["cost"] == float(COST)


def test_a_run_with_open_bases_only_is_not_marked(world) -> None:
    assert _get(_base(world, "all_employees"))["ok"]
    assert _marks(world) == []


def test_a_base_that_workflows_may_not_use_marks_nothing(world) -> None:
    base = _base(world, "operators")
    change_workflow_access(world.session, ADMIN, base, read=False, update=False)
    assert _get(base)["errors"][0]["code"] == "knowledge_workflow_read_off"
    assert _marks(world) == []


def test_a_base_closed_after_the_mark_was_decided_is_not_read(world) -> None:
    base = _base(world, "all_employees")
    run = enter_bases(world.session, RUN, [base])
    save_settings(world.session, ADMIN, base, {"audience": "operators"})
    with (
        world.session() as storage,
        pytest.raises(ServiceForbiddenError, match="closed while the step was running"),
    ):
        authorize(run_scope(run, [base]), base_access(storage.base(ACCOUNT, base)), Action.READ)


def test_what_is_taken_back_during_a_pause_stays_taken_back(world) -> None:
    """A run that goes on, is tried again or runs beside another one asks every time."""
    base = _base(world, "operators")
    assert _get(base)["ok"]
    change_workflow_access(world.session, ADMIN, base, read=False, update=True)
    assert _get(base)["errors"][0]["code"] == "knowledge_workflow_read_off"
    change_workflow_access(world.session, ADMIN, base, read=True, update=True)
    remove = add_run_policy(lambda run, _base, _use: not run.restricted)
    try:
        assert _get(base)["errors"][0]["code"] == "knowledge_run_refused"
    finally:
        remove()
    assert _get(base)["ok"]


# -- who sees what -------------------------------------------------------------------------
def test_only_an_administrator_sees_a_run_in_full() -> None:
    assert sees_whole_runs(ADMIN)
    assert not sees_whole_runs(OPERATOR) and not sees_whole_runs(VIEWER)
    # An operator reads the base itself, and still not the run.
    assert not sees_whole_runs(None)
    assert not sees_whole_runs(ScopeContext(account_id=ACCOUNT))
    assert not sees_whole_runs(run_scope(RUN, []))
    token = ADMIN.model_copy(update={"auth_source": "pat", "scopes": ["jobs.read"]})
    assert not sees_whole_runs(token)


def test_every_store_knows_the_mark() -> None:
    """A store without the question would show everything."""
    names = [name for name in dir(platform_stores) if name.startswith("Platform")]
    stores = [getattr(platform_stores, name) for name in names if name.endswith("Store")]
    assert len(stores) > 4
    assert [store.__name__ for store in stores if not hasattr(store, "restricted_job_ids")] == []
    assert [store.__name__ for store in stores if not hasattr(store, "hidden_result_fields")] == []


ROW = {
    "id": "job-1",
    "status": "failed",
    "task_summary": f"cost {COST}",
    "selected_workflow_display_name": "Quote",
    "error": SUPPLIER,
    "last_error": SUPPLIER,
    "current_agent": SUPPLIER,
    "a_column_of_tomorrow": SUPPLIER,
    "meta": {
        "inputs": {"note": SUPPLIER},
        "workflow_outputs": {"outputs": {"price": "109.00 EUR"}},
        "approvals": [{"comment": SUPPLIER}],
        "a_key_of_tomorrow": SUPPLIER,
    },
}


def test_operator_gets_quote_without_cost() -> None:
    shown = open_row(ROW)
    assert shown["status"] == "failed" and shown["error"] == FAILED_MESSAGE
    assert shown["task_summary"] == "Quote"
    assert shown["meta"]["workflow_outputs"]["outputs"] == {"price": "109.00 EUR"}
    assert COST not in json.dumps(shown) and SUPPLIER not in json.dumps(shown)


def test_events_tell_automations_only_that_something_happened() -> None:
    payload = {"status": "failed", "error": SUPPLIER, "outputs": {"cost": COST}, "step_id": "s"}
    store = Store("job-1")
    assert open_event_payload(store, "job-1", payload) == {
        "status": "failed",
        "step_id": "s",
        "error": FAILED_MESSAGE,
    }
    assert open_event_payload(store, "job-2", payload) == payload
    rows = [{"id": "1", "job_id": "job-1", "title": SUPPLIER, "event_type": "x"}]
    assert open_records(store, OPERATOR, rows) == [
        {"id": "1", "job_id": "job-1", "event_type": "x"}
    ]
    assert open_records(store, ADMIN, rows) == rows


def test_a_decision_keeps_its_review_fields() -> None:
    decision = {"approved": True, "comment": SUPPLIER, "values": {"price": 109}, "new": SUPPLIER}
    assert open_decision(decision) == {"approved": True, "values": {"price": 109}}


def test_an_outside_worker_gets_its_own_part() -> None:
    row = {"id": "job-1", "meta": {"external_agent": {"agent": "a"}, "inputs": SUPPLIER}}
    assert open_run_meta(Store("job-1"), row, "external_agent") == {
        "external_agent": {"agent": "a"}
    }
    assert open_run_meta(Store(), row, "external_agent") == row["meta"]


def test_only_a_declared_file_is_open() -> None:
    row = {"meta": {"workflow_outputs": {"artifacts": {"offer": {"artifact_id": "f-1"}}}}}
    assert file_is_open(row, None, "f-1")
    assert not file_is_open(row, None, "f-2")
    # A run declares a file it returns as a handle.
    handle = {"id": "job-1", "meta": {"workflow_outputs": {"artifacts": {"offer": "artifact:f-3"}}}}
    assert file_is_open(handle, None, "f-3")
    assert not file_is_open(handle, None, "f-2")


# -- the queries of one run ----------------------------------------------------------------
def test_a_query_that_nobody_declared_open_refuses() -> None:
    marked: set[str] = set()
    store = Store()
    store.restricted = marked

    @guard_run_queries
    class Queries:
        def _get_logger(self):
            return store

        def get_job_definition(self, job_id, *, scope=None):
            _store, row = for_viewer(store, dict(ROW, id=job_id), scope)
            return row

        def added_tomorrow(self, job_id, *, scope=None):
            # It goes on reading while the run is marked.
            marked.add(job_id)
            return SUPPLIER

        async def also_tomorrow(self, job_id, *, scope=None):
            return SUPPLIER

        def of_a_project(self, project_id, *, scope=None):
            return SUPPLIER

    queries = Queries()
    assert queries.get_job_definition("job-1", scope=OPERATOR)["error"] == SUPPLIER
    with pytest.raises(RestrictedRunError):
        queries.added_tomorrow("job-1", scope=OPERATOR)
    with pytest.raises(RestrictedRunError):
        asyncio.run(queries.also_tomorrow("job-1", scope=OPERATOR))
    assert queries.get_job_definition("job-1", scope=OPERATOR)["error"] == FAILED_MESSAGE
    assert queries.added_tomorrow("job-1", scope=ADMIN) == SUPPLIER
    assert queries.of_a_project("p", scope=OPERATOR) == SUPPLIER


def test_the_open_queries_exist() -> None:
    assert {name for name in OPEN_QUERIES if not hasattr(JobQueryService, name)} == set()


def test_the_store_of_a_restricted_run_refuses_what_it_does_not_name() -> None:
    store = SimpleNamespace(
        get_job=lambda _id: dict(ROW),
        get_project=lambda _id: {"id": PROJECT},
        get_logs=lambda _id: [SUPPLIER],
    )
    opened = OpenStore(store)
    assert opened.get_project("p") == {"id": PROJECT}
    assert opened.get_job("job-1")["error"] == FAILED_MESSAGE
    with pytest.raises(RestrictedRunError):
        opened.get_logs("job-1")
