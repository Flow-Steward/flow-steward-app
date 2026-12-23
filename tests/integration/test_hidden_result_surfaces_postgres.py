"""ADR 0075: a result field an administrator hid never reaches an operator or a viewer.

The run of ``test_restricted_run_surfaces_postgres`` returns a hidden value and holds it in
every place where runs keep data. People below admin ask every GET route with the ids of the
run, in the browser and with a token of their own, and look for it with filters and searches.
"""

from __future__ import annotations

import json
import secrets
from copy import deepcopy
from datetime import UTC, datetime
from threading import Timer
from uuid import uuid4

import pytest
from psycopg.types.json import Jsonb

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.auth.password import session_token_hash
from core.infrastructure.db.hidden_result_store import hidden_result_fields
from tests._db_env import resolve_test_db_dsn
from tests.integration import test_restricted_run_surfaces_postgres as runs
from tests.integration._inbound_oauth_world import CSRF, ORIGIN
from tests.integration.test_restricted_run_surfaces_postgres import (  # noqa: F401
    require_audit_database,
    world,
)

pytestmark = pytest.mark.integration

SECRET, SHOWN, STARTED = runs.SUPPLIER, runs.PRICE, "Quote for a garden bench"
HIDDEN_FILE, SHOWN_FILE, BOTH_FILE = "art_hidden", "art_shown", "art_both"
PEOPLE = ("operator", "viewer", "operator token", "viewer token")

FIELDS = [
    {"name": name, "label": name.title(), "type": "string", "editable": True, "required": True}
    for name in ("price", "margin")
]
REVIEW = {"fields": FIELDS, "values": {"price": SHOWN, "margin": SECRET}}
RESULT = {
    "outputs": {"price": SHOWN, "margin": SECRET},
    "artifacts": {
        # The way a run declares a file, and the way older data names one.
        "offer": f"artifact:{SHOWN_FILE}",
        "calculation": {"artifact_id": HIDDEN_FILE, "filename": f"{SECRET}.pdf"},
        "photo": {"artifact_id": BOTH_FILE},
        "source": f"artifact:{BOTH_FILE}",
    },
    "interface": {"report_output": "margin"},
}


def _operator_settings(*hidden: str) -> dict:
    columns = [{"id": name, "source": "output", "path": name} for name in ("price", "margin")] + [
        {"id": "note", "source": "input", "path": "note"}
    ]
    return {
        "operator": {
            "result": {"fields": {name: {"hidden": True} for name in hidden}},
            "list": {
                "columns": columns,
                "filters": [{**row, "type": "search"} for row in columns],
            },
        }
    }


#: Tables that keep more about a run than the other test fills.
_ALSO = (
    "event_dispatches",
    "domain_event_ledger",
    "notification_delivery_logs",
    "job_reaction_events",
)


def _seed_what_was_sent(world, run: dict[str, str]) -> None:  # noqa: F811
    """What was sent about the run or by its steps before somebody hid the field."""
    owner = {"project_id": run["project_id"], "job_id": run["job_id"]}
    data, event = {"message": SECRET}, run["event_id"]
    with world.sql.__self__.conn.cursor() as cur:
        runs._insert(
            cur,
            "notification_delivery_logs",
            **owner,
            event_type="job.completed",
            status="failed",
            request_jsonb=data,
            response_jsonb=data,
            error_text=SECRET,
        )
        runs._insert(
            cur,
            "domain_event_ledger",
            **owner,
            event_id=event,
            event_type="job.completed",
            occurred_at=datetime.now(UTC),
            account_id=DEFAULT_ACCOUNT_ID,
            summary=SECRET,
            payload_jsonb=data,
            envelope_jsonb=data,
        )
        runs._insert(
            cur,
            "event_dispatches",
            **owner,
            dispatch_id=f"dsp-{uuid4()}",
            event_id=event,
            account_id=DEFAULT_ACCOUNT_ID,
            target_type="webhook",
            target_id="target",
            reason_detail=SECRET,
            metadata_jsonb=data,
        )
        runs._insert(
            cur,
            "job_reaction_events",
            job_id=run["job_id"],
            event_type="job.completed",
            payload_jsonb=data,
        )
    world.sql("SELECT 1")


@pytest.fixture
def hidden(world):  # noqa: F811
    """The ordinary run of that world, with a result of which a part is hidden."""
    run = world.plain
    for table in runs._NOT_CASCADED:
        world.sql(f"DELETE FROM {table} WHERE job_id = %s", (world.closed["job_id"],))
    world.sql("DELETE FROM report_runs WHERE id = %s", (world.closed["report_id"],))
    world.sql("DELETE FROM jobs WHERE id = %s", (world.closed["job_id"],))
    approval = {
        "approval_id": run["approval_id"],
        "question": SECRET,
        "content_preview": SECRET,
        "approved": True,
        "actor": "anna",
        "timestamp": "2026-12-23T09:00:00Z",
        "typed_review": True,
        "review": REVIEW,
        "review_changes": [
            {"field": "margin", "before": "1", "after": SECRET},
            {"field": "price", "before": "1", "after": SHOWN},
        ],
    }
    world.sql(
        """UPDATE jobs SET task_summary = %s, status = 'completed', error = NULL,
                  last_error = NULL, meta = (meta - 'task_envelope') || %s WHERE id = %s""",
        (
            STARTED,
            Jsonb(
                {
                    "run_title": STARTED,
                    "inputs": {"note": STARTED},
                    "filter_values": {"note": STARTED},
                    "approvals": [approval],
                    "workflow_outputs": RESULT,
                }
            ),
            run["job_id"],
        ),
    )
    _hide(world, "margin", "calculation", "photo")
    _give_tokens(world)
    _seed_what_was_sent(world, run)
    yield world
    for table in _ALSO:
        world.sql(f"DELETE FROM {table} WHERE job_id = %s", (run["job_id"],))


def _give_tokens(world) -> None:  # noqa: F811
    """A personal token for everybody, as an assistant has one."""
    world.tokens = {}
    for who in ("admin", "operator", "viewer"):
        world.tokens[who] = f"fixture-{secrets.token_urlsafe(24)}"
        world.sql(
            "INSERT INTO personal_access_tokens "
            "(user_id, account_id, label, scopes_jsonb, token_hash) "
            "SELECT s.user_id, s.account_id, 'hidden', '[\"read:*\"]', %s FROM auth_sessions s "
            "WHERE s.session_token_hash = %s",
            (
                session_token_hash(world.tokens[who]),
                session_token_hash(world.browser(who).cookies["fs_session"]),
            ),
        )


def _hide(world, *names: str) -> None:  # noqa: F811
    world.sql(
        "UPDATE registry_workflows SET settings = %s WHERE workflow_key = %s",
        (Jsonb(_operator_settings(*names)), runs.WORKFLOW),
    )


def _client(world, who: str):  # noqa: F811
    role, _, token = who.partition(" ")
    if not token:
        return world.browser(role)
    from fastapi.testclient import TestClient

    client = TestClient(world.app, base_url=ORIGIN, raise_server_exceptions=False)
    client.headers["Authorization"] = f"Bearer {world.tokens[role]}"
    return client


def _walk(world, who: str, run: dict[str, str]) -> dict[str, tuple[int, bool, bool]]:  # noqa: F811
    """By route: its status, and whether it tells the hidden and the permitted value."""
    client = _client(world, who)
    addresses, unknown = runs._addresses(world.app, run)
    assert unknown == [] and len(addresses) > 150
    walked = {}
    for path, address in addresses:
        for query in ("", f"?job_id={run['job_id']}&project_id={run['project_id']}"):
            answer = client.get(address + query, timeout=60)
            walked[f"{path}{query and '?job_id'}"] = (
                answer.status_code,
                SECRET in answer.text or HIDDEN_FILE in answer.text,
                SHOWN in answer.text,
            )
    return walked


def _told(world, who: str, run: dict[str, str]) -> list[str]:  # noqa: F811
    walked = _walk(world, who, run)
    return [f"{path} {status}" for path, (status, told, _shown) in walked.items() if told]


@pytest.mark.parametrize("who", PEOPLE)
def test_no_route_tells_a_hidden_field(hidden, who: str) -> None:
    runs._progress(hidden.plain)
    walked = _walk(hidden, who, hidden.plain)
    told = [path for path, (_status, secret, _shown) in walked.items() if secret]
    assert not told, "\n".join(told)
    # A route that answers and leaves out more than the hidden field would pass for one that
    # hides: what an administrator reads there of the other field is there as well.
    everything = _walk(hidden, "admin", hidden.plain)
    shown = {path for path, (status, _secret, seen) in everything.items() if status == 200 and seen}
    answered = {path for path in shown if walked[path][0] == 200}
    assert len(answered) > 3, answered
    lost = {path for path in answered if not walked[path][2]}
    assert not lost, "\n".join(sorted(lost))


def test_the_same_routes_tell_it_to_an_administrator_and_when_it_is_not_hidden(hidden) -> None:
    runs._progress(hidden.plain)
    for who in ("admin", "admin token"):
        assert len(_told(hidden, who, hidden.plain)) > 10, who
    _hide(hidden)
    assert len(_told(hidden, "operator", hidden.plain)) > 10


@pytest.mark.parametrize("who", PEOPLE)
def test_the_rest_of_the_result_and_what_the_run_was_started_with_stay(hidden, who: str) -> None:
    client, job = _client(hidden, who), hidden.plain["job_id"]
    status = client.get(f"/api/jobs/{job}")
    assert status.status_code == 200, status.text
    assert SHOWN in status.text and STARTED in status.text
    assert status.json()["job"]["restricted_by"] == "hidden_fields"
    review = client.get(f"/api/v2/jobs/{job}/review")
    assert review.status_code == 200, review.text
    data = review.json()
    data = data.get("data", data)
    assert data["job_values"]["outputs"]["price"] == SHOWN
    assert data["job_values"]["inputs"] == {"note": STARTED}
    assert data["decision"]["values"] == {"price": SHOWN}
    assert [change["field"] for change in data["decision"]["changes"]] == ["price"]
    # What an assistant reads (job_result): the same without the steps.
    bundle = client.get(f"/api/jobs/{job}/result?view=model").json()
    assert bundle["restricted_by"] == "hidden_fields"
    assert bundle["workflow_result"]["outputs"]["price"] == SHOWN
    assert "margin" not in bundle["workflow_result"]["outputs"]
    assert [bundle["raw"][part] for part in ("messages", "logs", "events")] == [[], [], []]
    refused = client.get(f"/api/jobs/{job}/messages")
    assert refused.status_code == 403 and "An administrator hid a part" in refused.text


def test_a_file_is_open_when_a_visible_field_names_it(hidden) -> None:
    runs._progress(hidden.plain)
    job = hidden.plain["job_id"]
    for who in PEOPLE:
        client = _client(hidden, who)
        found = {
            file: client.get(f"/api/jobs/{job}/artifacts/{file}").status_code
            for file in (HIDDEN_FILE, SHOWN_FILE, BOTH_FILE)
        }

        # Nothing is stored behind these ids: who may ask is told that it is missing.
        assert found[HIDDEN_FILE] == 403, (who, found)
        assert 403 not in (found[SHOWN_FILE], found[BOTH_FILE]), (who, found)


def test_a_list_neither_shows_nor_answers_for_a_hidden_field(hidden, monkeypatch) -> None:
    from core.application.projects import operator_sections
    from core.application.registry.workflow_operator_form_model import OperatorContract

    row = {"workflow_id": runs.WORKFLOW, "account_id": DEFAULT_ACCOUNT_ID}
    monkeypatch.setattr(
        operator_sections,
        "load_operator_workflow",
        lambda workflow_id: operator_sections.OperatorWorkflow(
            workflow_id=workflow_id,
            row=row,
            raw_settings=_operator_settings("margin")["operator"],
            contract=OperatorContract(workflow_id=workflow_id, name="Quote"),
        ),
    )
    query = {
        "project_id": hidden.plain["project_id"],
        "workflow_id": runs.WORKFLOW,
        "operator_view": "true",
    }

    def ask(who: str, **filters):
        params = {**query, "filters": json.dumps(filters)}
        return _client(hidden, who).get("/api/v2/jobs", params=params)

    for who in PEOPLE:
        listed = ask(who, price="109", note="bench")
        assert listed.status_code == 200 and hidden.plain["job_id"] in listed.text, listed.text
        assert SHOWN in listed.text and SECRET not in listed.text
        refused = ask(who, margin="PRIVATE")
        assert refused.status_code == 422 and "is not a filter of this list" in refused.text
        # The word is in the steps of the run: a search must not say so.
        for address in ("/api/jobs", "/api/v2/jobs", "/api/search"):
            words = f"?q={SECRET}&search={SECRET}&query={SECRET}"
            assert hidden.plain["job_id"] not in _client(hidden, who).get(address + words).text
        assert hidden.plain["job_id"] in _client(hidden, who).get("/api/jobs?search=bench").text
    assert hidden.plain["job_id"] in ask("admin", margin="PRIVATE").text


def _related(world, *, workflow: str, meta: dict, link: str) -> str:  # noqa: F811
    job = str(uuid4())
    world.sql(
        """INSERT INTO jobs (id, project_id, account_id, task_id, thread_id, task_summary, status,
                             selected_workflow, meta)
           VALUES (%s, %s, %s, %s, %s, %s, 'completed', %s, %s)""",
        (
            job,
            world.plain["project_id"],
            DEFAULT_ACCOUNT_ID,
            f"task-{job}",
            job,
            f"{link} of {SECRET}" if link == "child" else STARTED,
            workflow,
            Jsonb(meta),
        ),
    )
    return job


def test_runs_that_invoked_it_or_work_for_it_are_closed_as_well(hidden) -> None:
    run, client = hidden.plain["job_id"], hidden.browser("operator")
    child = _related(
        hidden,
        workflow="another-workflow",
        meta={
            "invoke_parent_job_id": run,
            "inputs": {"margin": SECRET},
            "workflow_outputs": {"outputs": {"total": SECRET}, "artifacts": {}},
        },
        link="child",
    )
    parent = _related(
        hidden,
        workflow="a-third-workflow",
        meta={
            "invoke_children": {run: {}},
            "workflow_outputs": {"outputs": {"offer": SHOWN}, "artifacts": {}},
        },
        link="parent",
    )
    hidden.sql(
        "UPDATE jobs SET meta = meta || %s WHERE id = %s",
        (Jsonb({"invoke_children": {child: {}}, "invoke_parent_job_id": parent}), run),
    )
    try:
        found = hidden_result_fields(hidden_connection(hidden), [run, child, parent])
        names = frozenset({"margin", "calculation", "photo"})
        assert found == {
            run: (names, False),
            child: (names, True),
            parent: (frozenset(), False),
        }
        told = client.get(f"/api/jobs/{child}")
        assert told.status_code == 200 and SECRET not in told.text
        above = client.get(f"/api/jobs/{parent}")
        assert SHOWN in above.text and STARTED in above.text
        for job in (child, parent):
            assert client.get(f"/api/jobs/{job}/messages").status_code == 403
            assert hidden.browser("admin").get(f"/api/jobs/{job}/messages").status_code == 200
        listed = client.get(f"/api/jobs?search={SECRET}")
        assert child not in listed.text and SECRET not in listed.text
        assert child in hidden.browser("admin").get(f"/api/jobs?search={SECRET}").text
    finally:
        hidden.sql("DELETE FROM jobs WHERE id = ANY(%s::uuid[])", ([child, parent],))


def hidden_connection(world):  # noqa: F811
    return world.app.state.runtime_container.service_factories["job_store"]().conn


def test_an_extension_s_or_a_deleted_workflow_keeps_the_settings_of_the_run(hidden) -> None:
    run, conn = hidden.plain["job_id"], hidden_connection(hidden)
    snapshot = str(uuid4())
    hidden.sql(
        """INSERT INTO workflow_definition_snapshots
             (id, account_id, workflow_registry_id, workflow_id, revision, digest,
              schema_version, definition_jsonb)
           SELECT %s, account_id, id, workflow_key, 1, repeat('a', 64), 1, %s
             FROM registry_workflows WHERE workflow_key = %s""",
        (snapshot, Jsonb({"settings": _operator_settings("price")}), runs.WORKFLOW),
    )
    hidden.sql(
        "UPDATE jobs SET workflow_definition_snapshot_id = %s WHERE id = %s", (snapshot, run)
    )
    try:
        names = frozenset({"margin", "calculation", "photo"})
        assert hidden_result_fields(conn, [run]) == {run: (names, False)}
        hidden.sql(
            "UPDATE jobs SET selected_workflow = 'gone', selected_workflow_key = NULL WHERE id = %s",
            (run,),
        )
        assert hidden_result_fields(conn, [run]) == {run: (frozenset({"price"}), False)}
    finally:
        hidden.sql("UPDATE jobs SET workflow_definition_snapshot_id = NULL WHERE id = %s", (run,))
        hidden.sql("DELETE FROM workflow_definition_snapshots WHERE id = %s", (snapshot,))


def test_the_live_updates_of_a_run_do_not_tell_it(hidden) -> None:
    job = hidden.plain["job_id"]

    def finish() -> None:
        import psycopg

        with psycopg.connect(resolve_test_db_dsn(), autocommit=True) as conn:
            conn.execute("UPDATE jobs SET status = 'completed' WHERE id = %s", (job,))

    def frames(who: str) -> str:
        hidden.sql("UPDATE jobs SET status = 'in_progress' WHERE id = %s", (job,))
        Timer(1.0, finish).start()
        got: list[dict] = []
        with hidden.browser(who).websocket_connect(
            f"/ws/jobs/{job}", headers={"origin": ORIGIN}
        ) as socket:
            while not got or got[-1]["type"] != "done":
                got.append(socket.receive_json())
        return json.dumps(got)

    assert SECRET not in frames("operator")
    assert SECRET in frames("admin")


@pytest.mark.parametrize("kind", ["job_summary", "job_usage_breakdown"])
def test_a_report_made_from_a_run_does_not_tell_it(hidden, kind: str) -> None:
    body = {"report_type": kind, "params": {"job_id": hidden.plain["job_id"]}}
    for who, expected in (("admin", 200), ("operator", 403), ("viewer", 403)):
        answer = hidden.browser(who).post(
            "/api/reports/generate", json=body, headers={"X-CSRF-Token": CSRF, "origin": ORIGIN}
        )
        assert answer.status_code == expected, (who, answer.text)
        assert who == "admin" or SECRET not in answer.text


def test_a_step_is_neither_replayed_nor_overridden_unseen(hidden) -> None:
    client, job = hidden.browser("operator"), hidden.plain["job_id"]
    answer = client.post(
        f"/api/jobs/{job}/decision-overrides",
        json={"domain": "gate_outcome", "override_value": {"note": "x"}, "reason": "x"},
        headers={"X-CSRF-Token": CSRF, "origin": ORIGIN},
    )
    assert answer.status_code == 403 and SECRET not in answer.text, answer.text


def test_the_time_of_a_run_is_no_reason_to_miss_it(hidden) -> None:
    """The settings count as they are now, also for a run of last year."""
    job = hidden.plain["job_id"]
    hidden.sql(
        "UPDATE jobs SET queued_at = %s, finished_at = %s WHERE id = %s",
        (datetime(2025, 1, 1, tzinfo=UTC), datetime(2025, 1, 2, tzinfo=UTC), job),
    )
    _hide(hidden)
    client = hidden.browser("operator")
    assert SECRET in client.get(f"/api/jobs/{job}").text
    _hide(hidden, "margin")
    assert SECRET not in client.get(f"/api/jobs/{job}").text


def test_an_operator_decides_a_review_and_the_hidden_value_stays(hidden) -> None:
    """The gate, a refused edit, the decision and the answer to a second one."""
    from types import SimpleNamespace

    from core.application.management.command_models import ApprovalDecisionInput
    from core.application.management.command_services_approval import ApprovalCommandService
    from core.application.management.errors import ServiceConflictError, ServiceError
    from core.application.management.query_services_approval import ApprovalQueryService
    from core.application.management.scope import ScopeContext
    from core.infrastructure.db.worker import WorkflowResumeRepositoryAdapter

    job = hidden.plain["job_id"]
    store = hidden.app.state.runtime_container.service_factories["job_store"]()
    hidden.sql(
        "UPDATE jobs SET status = 'awaiting_approval', meta = meta - 'approvals' - "
        "'workflow_outputs' WHERE id = %s",
        (job,),
    )
    gate = SimpleNamespace(
        id="gate",
        value={
            "gate_kind": "approval",
            "message": "Is the price right?",
            "content": {"summary": SECRET},
            "allowed_actions": ["approve", "reject", "override"],
            "review": {
                "fields": FIELDS,
                "editable": ["price", "margin"],
                "values": {"price": SHOWN, "margin": SECRET},
            },
        },
    )

    def snapshot(_thread_id):
        # Read from the storage each time.
        return SimpleNamespace(tasks=[SimpleNamespace(interrupts=[deepcopy(gate)])], values={})

    queries = ApprovalQueryService(
        get_logger=lambda: store,
        get_thread_state_snapshot=snapshot,
        approval_fallback_payload=lambda _: {},
    )
    commands = ApprovalCommandService(
        resume_shutdown_in_progress=lambda: False,
        get_checkpointer=lambda: object(),
        get_logger=lambda: store,
        enqueue_workflow_resume=lambda **_message: None,
        workflow_resume_repository_factory=WorkflowResumeRepositoryAdapter,
        get_thread_state_snapshot=snapshot,
    )

    def scope(who: str) -> ScopeContext:
        return ScopeContext(account_id=DEFAULT_ACCOUNT_ID, actor_id=who, principal_type=who)

    seen = queries.get_current_gate(job, scope=scope("operator"))
    assert SECRET not in json.dumps(seen.dump(), default=str)
    assert seen.review["hidden_fields"] is True and seen.review["values"] == {"price": SHOWN}
    assert seen.payload["message"] == "Is the price right?"
    whole = queries.get_current_gate(job, scope=scope("admin"))
    assert SECRET in json.dumps(whole.dump(), default=str)

    def decide(who: str = "operator", **more):
        return commands.resume_task(
            thread_id=job,
            scope=scope(who),
            decision=ApprovalDecisionInput(approval_id="gate", **{"approved": True, **more}),
        )

    for code, refused in (
        ("approval_review_field_hidden", {"values": {"margin": ""}}),
        ("run_restricted", {"action": "override", "override_content": "x"}),
    ):
        with pytest.raises(ServiceError) as error:
            decide(**refused)
        assert error.value.payload["code"] == code
        assert SECRET not in json.dumps(error.value.payload)
    decide(values={"price": "99.00 EUR"})
    meta = hidden.sql("SELECT meta FROM jobs WHERE id = %s", (job,))[0][0]
    accepted = {"price": "99.00 EUR", "margin": SECRET}
    assert meta["workflow_resume"]["resume_value"]["review_values"] == accepted
    assert meta["approvals"][0]["review"]["values"] == accepted
    # Somebody decided in the meantime: the answer tells what, without the hidden field.
    hidden.sql("UPDATE jobs SET status = 'awaiting_approval' WHERE id = %s", (job,))
    for who, told in (("operator", False), ("admin", True)):
        with pytest.raises(ServiceConflictError) as error:
            decide(who)
        body = json.dumps(error.value.payload, default=str)
        assert "99.00 EUR" in body and (SECRET in body) is told, body


def test_what_a_step_returned_in_a_test_is_kept_from_an_operator(hidden) -> None:
    address = f"/api/workflows/{runs.WORKFLOW}/kept-test-outputs"
    assert hidden.browser("operator").get(address).status_code == 403
    assert hidden.browser("admin").get(address).status_code == 200
    _hide(hidden)
    assert hidden.browser("operator").get(address).status_code == 200
