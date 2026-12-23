"""An offer calculated from a purchase price that only administrators know (ADR 0086 §4)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest

from core.application.knowledge_base import postgres, semantic
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.publication import publish_cards
from core.application.knowledge_base.restricted_run import open_row
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.types import create_type
from core.application.knowledge_base.workflow_access import change_workflow_access
from core.application.orchestration import http_request_step_runtime as http_step
from core.application.orchestration import knowledge_base_step_runtime as runtime
from core.application.orchestration.template_step_runtime import execute_template_step
from core.infrastructure.db.job_restriction_store import restricted_job_ids
from core.infrastructure.db.platform_stores import PlatformJobStore
from tests.integration._knowledge_world import knowledge_database
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, person

pytestmark = pytest.mark.integration

ADMIN = person("anna")
SUPPLIER = "PRIVATE-SUPPLIER"
OFFER = {
    "format": "text",
    "result_target": "state.price",
    "inputs": [{"name": "cost", "type": "number", "source": "state.cost.fields.cost"}],
    "text": "{{ '109.00 EUR' if cost <= 80 else '119.00 EUR' }}",
}


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture
def base(database, monkeypatch) -> str:
    monkeypatch.setattr(postgres, "postgres_session", lambda _store: database.session)
    off = SimpleNamespace(query=lambda _account, _text: QueryVector(SemanticState.OFF))
    monkeypatch.setattr(semantic, "SemanticIndex", lambda _store: off)

    def get_job(job_id: str) -> dict:
        [(project, meta)] = database.query(
            "SELECT project_id::text, meta FROM jobs WHERE id = %s", (job_id,)
        )
        return {
            "id": job_id,
            "account_id": ACCOUNT,
            "project_id": project,
            "selected_workflow": "quote",
            "meta": meta,
        }

    monkeypatch.setattr(runtime, "_store", lambda: SimpleNamespace(get_job=get_job))
    values = {"name": "Purchase prices", "audience": "administrators"}
    base_id = create_base(database.session, ADMIN, values)["id"]
    fields = [{"key": "cost", "label": "Cost", "kind": "number"}]
    create_type(database.session, ADMIN, base_id, {"name": "Part", "fields": fields})
    cards = [
        {
            "card_key": key,
            "title": f"Part {key}",
            "description": f"From {SUPPLIER}.",
            "entity_type": "Part",
            "fields": {"cost": cost},
        }
        for key, cost in (("A", 73.41), ("B", 70), ("C", 80), ("D", 81))
    ]
    publish_cards(database.session, ADMIN, base_id, cards)
    change_workflow_access(database.session, ADMIN, base_id, read=True, update=False)
    return base_id


@pytest.fixture
def project(database) -> str:
    project_id = str(uuid4())
    name = f"Offers {project_id[:8]}"
    [(workspace,)] = database.query(
        "INSERT INTO workspaces (account_id, workspace_key, display_name) "
        "VALUES (%s, %s, %s) RETURNING id::text",
        (ACCOUNT, name, name),
    )
    database.query(
        "INSERT INTO projects (id, name, account_id, workspace_id) VALUES (%s, %s, %s, %s)",
        (project_id, name, ACCOUNT, workspace),
    )
    return project_id


def _job(database, project: str, meta: dict | None = None) -> str:
    """A run made the way every run is made, so that it takes over the mark of its origin."""
    store = PlatformJobStore(database.dsn)
    try:
        job_id = store.create_job(
            project_id=project, task_id=f"task-{uuid4()}", task_summary="Offer", meta=meta
        )
    finally:
        if store._direct_conn is not None:
            store._direct_conn.close()
    return str(job_id)


def _restricted(database, *jobs: str) -> set[str]:
    with psycopg.connect(database.dsn) as conn:
        return set(restricted_job_ids(conn, jobs))


def _card(base: str, job: str, key: str) -> dict:
    config = {"action": "get", "base_ids": [base], "card_key": key, "result_target": "state.cost"}
    done = runtime.execute_knowledge_base_step(
        config, {"job_id": job}, step_id="cost", step_execution_id=f"cost-{key}"
    )
    assert done["ok"], done
    return done["result"]


@pytest.mark.parametrize(
    ("key", "price"),
    [("A", "109.00 EUR"), ("B", "109.00 EUR"), ("C", "109.00 EUR"), ("D", "119.00 EUR")],
)
def test_the_offer_follows_the_purchase_price(database, base, project, key, price) -> None:
    job = _job(database, project)
    offer = execute_template_step(OFFER, {"cost": _card(base, job, key)})
    assert offer["ok"] and offer["text"] == price
    assert _restricted(database, job) == {job}
    row = {
        "id": job,
        "status": "completed",
        "task_summary": "Offer",
        "meta": {"workflow_outputs": {"outputs": {"price": offer["text"]}}, "journal": offer},
    }
    shown = json.dumps(open_row(row))
    assert price in shown and SUPPLIER not in shown and "cost" not in shown


def test_the_mark_goes_up_to_the_callers_and_down_to_what_is_started(
    database, base, project
) -> None:
    top = _job(database, project)
    middle = _job(database, project, {"parent_job_id": top})
    before, reads = (_job(database, project, {"parent_job_id": middle}) for _ in range(2))
    other = _job(database, project)
    assert _restricted(database, top, middle, before, reads, other) == set()
    _card(base, reads, "A")
    # A run beside it got nothing from it.
    assert _restricted(database, top, middle, before, reads, other) == {top, middle, reads}
    for origin in ("parent_job_id", "invoke_parent_job_id", "rerun_from_job_id"):
        later = _job(database, project, {origin: middle})
        assert _restricted(database, later) == {later}
        unmarked = _job(database, project, {origin: other})
        assert _restricted(database, unmarked) == set()
    assert _restricted(database, _job(database, project, {"parent_job_id": "not an id"})) == set()


def test_a_receiver_outside_gets_what_the_author_sends(
    database, base, project, monkeypatch
) -> None:
    import httpx

    sent = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.content.decode())
        return httpx.Response(200, stream=httpx.ByteStream(b"{}"))

    monkeypatch.setattr(http_step, "_validate_http_request_url", lambda url: url)
    monkeypatch.setattr(
        http_step, "_SSRFGuardedHTTPTransport", lambda *_a, **_k: httpx.MockTransport(answer)
    )
    card = _card(base, _job(database, project), "A")
    done = http_step.execute_http_request_step(
        config={
            "method": "POST",
            "url": "https://supplier.example.test/orders",
            "body_template": {"source": "state.cost.description"},
            "timeout_seconds": 2,
        },
        state={"cost": card},
    )
    assert done["ok"] and SUPPLIER in str(sent)


def test_the_upgrade_adds_the_same_column(database) -> None:
    from tests.integration._knowledge_world import ROOT

    shape = (
        "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
        "WHERE table_name = 'jobs' AND column_name = 'restricted'"
    )
    schema = database.query(shape)
    assert schema
    database.query("ALTER TABLE jobs DROP COLUMN restricted")
    migration = ROOT / "db/migrations/20261223040000_restricted_runs.sql"
    for _ in range(2):
        database.query(migration.read_text(encoding="utf-8"))
    assert database.query(shape) == schema
