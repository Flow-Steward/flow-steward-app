"""ADR 0086 §4: every read of the real application, asked about a restricted run.

The run holds a cost and a supplier in every place where runs keep data. An operator and a
viewer ask every GET route that can be asked with the ids of the run, and the websocket.
Neither value may appear in any answer. A route that is added later is asked too.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from psycopg.types.json import Jsonb

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.jobs.public_progress_repository import PublicProgressRepository
from core.application.jobs.public_progress_service import PublicProgressService
from core.entrypoints.mcp.server_api_client import MCP_TOOL_ROUTES
from core.infrastructure.db import psycopg_runtime
from tests._db_env import resolve_test_db_dsn
from tests.integration._inbound_oauth_world import CSRF, ORIGIN, build_world, oauth_environment

pytestmark = pytest.mark.integration

COST, SUPPLIER, PRICE = "73.41", "PRIVATE-SUPPLIER", "109.00 EUR"
SECRET = f"cost {COST} from {SUPPLIER}"
WORKFLOW = "restricted-quote"

#: An endless stream (its rows and its states are checked in the unit tests), and the
#: diagnostics of the installation, which look at the machine and not at a run.
_NOT_ASKED = {"/api/events/stream", "/api/monitoring/stream", "/health/ready"}

#: Tables whose rows of a run are not deleted with it.
_NOT_CASCADED = ("platform_action_log", "platform_events", "security_events")


@pytest.fixture(autouse=True)
def require_audit_database(pg_conn):
    assert pg_conn.info.dbname == "flow_steward_audit"


def _insert(cur, table: str, **values) -> None:
    columns = ", ".join(values)
    marks = ", ".join(["%s"] * len(values))
    cells = [
        Jsonb(value) if isinstance(value, (dict, list)) else value for value in values.values()
    ]
    cur.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", cells)


def _seed(cur, project: str, *, restricted: bool) -> dict[str, str]:
    ids = {
        name: str(uuid4())
        for name in (
            "job_id",
            "log_id",
            "message_id",
            "event_id",
            "step_execution_id",
            "report_id",
            "attachment_id",
        )
    }
    job = ids["job_id"]
    approval = {
        "approval_id": str(uuid4()),
        "question": SECRET,
        "content_preview": SECRET,
        "comment": SECRET,
        "approved": True,
        "actor": "anna",
        "timestamp": "2026-12-23T09:00:00Z",
    }
    meta = {
        "run_title": SECRET,
        "task_envelope": {"inputs": {"note": SECRET}},
        "inputs": {"note": SECRET},
        "final_report": SECRET,
        "approvals": [approval],
        "runtime_journal": [{"event": "note", "reason": SECRET, "detail": {"note": SECRET}}],
        "workflow_outputs": {"outputs": {"price": PRICE}, "artifacts": {}},
    }
    _insert(
        cur,
        "jobs",
        id=job,
        project_id=project,
        account_id=DEFAULT_ACCOUNT_ID,
        task_id=f"task-{job}",
        thread_id=job,
        task_summary=SECRET,
        status="failed",
        final_report=SECRET,
        error=SECRET,
        last_error=SECRET,
        last_response_excerpt=SECRET,
        # The ID of an agent of the account, never a value of the run.
        current_agent="quote-writer",
        selected_workflow=WORKFLOW,
        meta=meta,
        restricted=restricted,
    )
    cur.execute("UPDATE jobs SET finished_at = now(), queued_at = now() WHERE id = %s", (job,))
    _insert(
        cur,
        "platform_action_log",
        id=ids["log_id"],
        project_id=project,
        job_id=job,
        agent="fixture",
        action_type="note",
        status="ok",
        payload={"note": SECRET},
        tokens_total=3,
        model_used="fixture-model",
    )
    stamps = dict.fromkeys(("started_at", "completed_at", "published_at"), "2026-12-23T09:00:00Z")
    envelope = {
        "schema_version": "agent_message_v1",
        "from_agent": "fixture",
        "to_agent": "orchestrator",
        "step_id": "quote",
        "step_execution_id": ids["step_execution_id"],
        "skill": "fixture",
        "status": "pass",
        "correlation_id": f"quote-{job}",
        "summary": SECRET,
        "artifacts": {"note": SECRET},
        "errors": [],
        "timestamps": stamps,
    }
    _insert(
        cur,
        "platform_agent_messages",
        id=ids["message_id"],
        job_id=job,
        correlation_id=f"quote-{job}",
        from_agent="fixture",
        to_agent="orchestrator",
        step_id="quote",
        skill="fixture",
        status="pass",
        summary=SECRET,
        envelope=envelope,
    )
    _insert(
        cur,
        "platform_events",
        id=ids["event_id"],
        job_id=job,
        phase="fixture",
        agent="fixture",
        event_type="note",
        title=SECRET,
        detail={"note": SECRET},
    )
    _insert(
        cur,
        "job_attachments",
        id=ids["attachment_id"],
        job_id=job,
        filename=f"{SUPPLIER}.txt",
        mime_type="text/plain",
        size_bytes=len(SECRET),
        content=SECRET.encode(),
    )
    _insert(
        cur,
        "job_errors",
        job_id=job,
        source="system",
        category="contract",
        retryable=False,
        error_message=SECRET,
        context_jsonb={"note": SECRET},
    )
    _insert(
        cur,
        "job_decision_overrides",
        job_id=job,
        domain="gate_outcome",
        original_value={"note": SECRET},
        override_value={"note": SECRET},
        reason=SECRET,
        created_by="anna",
    )
    _insert(
        cur,
        "security_events",
        account_id=DEFAULT_ACCOUNT_ID,
        project_id=project,
        job_id=job,
        surface="agent_output",
        scanner="pii",
        severity="low",
        action="allow",
        redacted_preview=SECRET,
    )
    _insert(
        cur,
        "report_runs",
        id=ids["report_id"],
        account_id=DEFAULT_ACCOUNT_ID,
        project_id=project,
        report_type="job",
        params_jsonb={"job_id": job},
        summary_text=SECRET,
        payload_jsonb={"note": SECRET},
    )
    return {**ids, "project_id": project, "approval_id": approval["approval_id"]}


@pytest.fixture
def world(pg_conn, default_account, monkeypatch):
    from fastapi.testclient import TestClient

    from core.entrypoints.api.app_factory import create_app
    from core.infrastructure.db import platform_stores

    oauth_environment(monkeypatch)
    people = build_world(pg_conn, resolve_test_db_dsn())
    app = create_app()
    app.state.local_auth_enabled_override = lambda: True
    app.state.external_auth_enabled_override = lambda: False
    factories = app.state.runtime_container.service_factories
    factories["identity_store"] = lambda: people.store
    stores = []
    for name, kind in (
        ("project_store", "PlatformProjectStore"),
        ("job_store", "PlatformJobStore"),
        ("event_store", "PlatformEventStore"),
        ("observability_store", "PlatformObservabilityStore"),
    ):
        store = getattr(platform_stores, kind)(people.dsn)
        stores.append(store)
        factories[name] = lambda selected=store: selected
    project = people.projects[0]
    with pg_conn.cursor() as cur:
        _insert(
            cur,
            "registry_workflows",
            workflow_key=WORKFLOW,
            display_name="Quote",
            account_id=DEFAULT_ACCOUNT_ID,
        )
        closed = _seed(cur, project, restricted=True)
        plain = _seed(cur, project, restricted=False)
    pg_conn.commit()

    def browser(who: str) -> TestClient:
        client = TestClient(app, base_url=ORIGIN, raise_server_exceptions=False)
        client.cookies.set("fs_session", people.users[who]["session"])
        client.cookies.set("fs_csrf", CSRF)
        return client

    try:
        yield SimpleNamespace(app=app, browser=browser, closed=closed, plain=plain, sql=people.sql)
    finally:
        pg_conn.rollback()
        jobs = [closed["job_id"], plain["job_id"]]
        with pg_conn.cursor() as cur:
            for table in _NOT_CASCADED:
                cur.execute(f"DELETE FROM {table} WHERE job_id = ANY(%s::uuid[])", (jobs,))
            cur.execute("DELETE FROM report_runs WHERE project_id = %s", (project,))
            cur.execute("DELETE FROM jobs WHERE id = ANY(%s::uuid[])", (jobs,))
            cur.execute("DELETE FROM registry_workflows WHERE workflow_key = %s", (WORKFLOW,))
        pg_conn.commit()
        people.cleanup()
        for store in stores:
            if getattr(store, "_direct_conn", None) is not None:
                store._direct_conn.close()


def _progress(*runs: dict[str, str]) -> None:
    """The public state of a run, as the runtime stores it with every step."""
    connection = psycopg_runtime.connect(resolve_test_db_dsn())
    progress = PublicProgressService(PublicProgressRepository(connection))
    for run in runs:
        progress.record_transition(
            job_id=run["job_id"],
            project_id=run["project_id"],
            workflow_id=WORKFLOW,
            job_status="failed",
            occurred_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
            step={
                "step_id": "quote",
                "step_execution_id": run["step_execution_id"],
                "occurrence": 1,
                # From the workflow, not from the run.
                "display_name": "Write the quote",
                "step_kind": "agent",
                "status": "failed",
            },
            error={"code": "x", "message": SECRET, "category": "contract", "retryable": False},
        )
    connection.commit()
    connection.close()


def _leaks(text: str) -> bool:
    return COST in text or SUPPLIER in text


def _addresses(app, ids: dict[str, str]) -> tuple[list[tuple[str, str]], list[str]]:
    """Every GET route with the ids of the run in its place, and the routes of one run whose
    other parameter nobody has named here yet."""
    known = {
        **ids,
        "workflow_id": WORKFLOW,
        "step_id": "quote",
        "thread_id": ids["job_id"],
        "artifact_id": "art_of_no_declared_result",
    }
    asked, unknown = [], []
    for route in app.routes:
        path = getattr(route, "path", "")
        if "GET" not in (getattr(route, "methods", None) or ()) or path in _NOT_ASKED:
            continue
        names = re.findall(r"\{(\w+)(?::\w+)?\}", path)
        if all(name in known for name in names):
            asked.append((path, re.sub(r"\{(\w+)(?::\w+)?\}", lambda match: known[match[1]], path)))
        elif "job_id" in names:
            unknown.append(path)
    return asked, unknown


def _answers(client, addresses: list[tuple[str, str]]) -> dict[str, tuple[int, bool]]:
    """By route of one run or of what belongs to it: its status, and whether it says that the
    run is restricted."""
    answers = {}
    for path, address in addresses:
        if re.search(
            r"\{(job|log|message|event|step_execution|report|attachment|approval)_id", path
        ):
            answer = client.get(address, timeout=60)
            answers[path] = (answer.status_code, "run_restricted" in answer.text)
    return answers


def test_a_route_of_a_restricted_run_answers_or_says_why_not(world) -> None:
    """Otherwise a route that is broken, or finds nothing, would pass for one that hides."""
    _progress(world.plain, world.closed)
    plain, _ = _addresses(world.app, world.plain)
    closed, unknown = _addresses(world.app, world.closed)
    assert unknown == [], "say in this test what the other parameter of these routes is"
    client = world.browser("operator")
    ordinary, restricted = _answers(client, plain), _answers(client, closed)
    assert sum(status == 200 for status, _said in ordinary.values()) > 15, ordinary
    broken = {path: found for path, found in ordinary.items() if found[0] >= 500 or found[1]}
    assert broken == {}, [client.get(dict(plain)[path]).text for path in broken]
    wrong = {
        path: (ordinary[path][0], found[0])
        for path, found in restricted.items()
        if found[0] != ordinary[path][0] and found != (403, True)
    }
    assert wrong == {}
    file = "/api/jobs/{job_id}/artifacts/{artifact_id}"
    assert (ordinary[file][0], restricted[file]) == (404, (403, True))


def test_every_tool_of_an_assistant_reads_a_run_from_a_route_that_is_asked_here(world) -> None:
    asked = {path for path, _address in _addresses(world.app, world.closed)[0]}
    reading = {
        route.path
        for route in MCP_TOOL_ROUTES.values()
        if route.method == "GET" and "job_id" in route.path
    }
    assert len(reading) > 10 and reading <= asked
    # The one tool that reads a run with a POST.
    body = {"report_type": "job_summary", "params": {"job_id": world.closed["job_id"]}}
    for who, expected in (("admin", 200), ("operator", 403), ("viewer", 403)):
        answer = world.browser(who).post(
            "/api/reports/generate", json=body, headers={"X-CSRF-Token": CSRF, "origin": ORIGIN}
        )
        assert answer.status_code == expected, (who, answer.text)
        assert who == "admin" or not _leaks(answer.text)


def test_no_route_tells_an_operator_or_a_viewer_what_a_restricted_run_worked_with(world) -> None:
    _progress(world.closed)
    # The other run holds the same words and everybody may read it.
    for table in _NOT_CASCADED:
        world.sql(f"DELETE FROM {table} WHERE job_id = %s", (world.plain["job_id"],))
    world.sql("DELETE FROM jobs WHERE id = %s", (world.plain["job_id"],))
    world.sql("DELETE FROM report_runs WHERE id = %s", (world.plain["report_id"],))
    addresses, unknown = _addresses(world.app, world.closed)
    assert unknown == [], "say in this test what the other parameter of these routes is"
    assert len(addresses) > 150
    for who in ("operator", "viewer"):
        client = world.browser(who)
        told = []
        for path, address in addresses:
            for query in (
                "",
                f"?job_id={world.closed['job_id']}&project_id={world.closed['project_id']}",
            ):
                answer = client.get(address + query, timeout=60)
                if _leaks(answer.text):
                    told.append(f"{path}{query and '?job_id'} {answer.status_code}")
        assert told == [], who
        words = f"?q={SUPPLIER}&search={SUPPLIER}&query={SUPPLIER}"
        for address in ("/api/jobs", "/api/v2/jobs", "/api/search", "/api/events"):
            answer = client.get(address + words)
            # Nor that the words are there.
            assert world.closed["job_id"] not in answer.text, address


def test_the_result_the_status_and_a_neutral_failure_stay(world) -> None:
    client, job = world.browser("operator"), world.closed["job_id"]
    answer = client.get(f"/api/jobs/{job}")
    assert answer.status_code == 200, answer.text
    status = answer.json()
    assert status["job"]["restricted"] is True and status["job"]["status"] == "failed"
    assert "An administrator can see the reason" in json.dumps(status)
    listed = client.get(f"/api/jobs?project_id={world.closed['project_id']}")
    assert job in listed.text
    refused = client.get(f"/api/jobs/{job}/report")
    assert refused.status_code == 403 and "run_restricted" in refused.text
    world.sql("UPDATE jobs SET status = 'completed', error = NULL WHERE id = %s", (job,))
    assert PRICE in client.get(f"/api/jobs/{job}").text
    bundle = client.get(f"/api/jobs/{job}/result")
    assert bundle.status_code == 200 and bundle.json()["restricted_by"] == "knowledge_base"
    assert PRICE in bundle.text and not _leaks(bundle.text)
    compact = client.get(f"/api/jobs/{job}/result?view=model_compact")
    assert compact.json()["restricted_by"] == "knowledge_base"
    assert PRICE in compact.text and not _leaks(compact.text)
    # A paused card asks only whether something moved.
    moved = client.get(f"/api/v2/jobs/{job}/refresh-state")
    assert moved.status_code == 200 and moved.json()["data"]["status"] == "completed"


def test_an_administrator_and_ordinary_runs_are_as_before(world) -> None:
    closed, plain = world.closed["job_id"], world.plain["job_id"]
    for who, job in (("admin", closed), ("operator", plain)):
        client = world.browser(who)
        assert client.get(f"/api/jobs/{job}").json()["job"]["restricted"] is False
        for address in ("", "/report", "/errors", "/messages"):
            answer = client.get(f"/api/jobs/{job}{address}")
            assert answer.status_code == 200 and _leaks(answer.text), (who, address)


def test_the_live_updates_say_only_how_it_goes(world) -> None:
    def frames(who: str, job: str) -> list[dict]:
        got: list[dict] = []
        with world.browser(who).websocket_connect(
            f"/ws/jobs/{job}", headers={"origin": ORIGIN}
        ) as socket:
            while not got or got[-1]["type"] != "done":
                got.append(socket.receive_json())
        return got

    # A run that ends while somebody watches it sends everything it has.
    for name in ("closed", "plain"):
        world.sql(
            "UPDATE jobs SET status = 'in_progress', finished_at = NULL WHERE id = %s",
            (getattr(world, name)["job_id"],),
        )
    from threading import Timer

    def finish() -> None:
        import psycopg

        with psycopg.connect(resolve_test_db_dsn(), autocommit=True) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'failed' WHERE id = ANY(%s::uuid[])",
                ([world.closed["job_id"], world.plain["job_id"]],),
            )

    Timer(1.0, finish).start()
    seen = frames("operator", world.closed["job_id"])
    assert {frame["type"] for frame in seen} <= {"status", "done"}
    assert not _leaks(json.dumps(seen))
    world.sql("UPDATE jobs SET status = 'in_progress' WHERE id = %s", (world.plain["job_id"],))
    Timer(1.0, finish).start()
    assert _leaks(json.dumps(frames("operator", world.plain["job_id"])))
