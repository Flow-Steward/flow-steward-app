"""Knowledge bases in workflows on real PostgreSQL: a run, its traces, and the upgrade."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from core.application.knowledge_base import publication
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.removal import erase_card
from core.application.knowledge_base.run_access import WorkflowRun, run_scope
from core.application.knowledge_base.run_actions import run_action
from core.application.knowledge_base.run_cards import record_run_cards, runs_of_card
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.types import create_type
from core.application.knowledge_base.workflow_access import change_workflow_access
from tests.integration._knowledge_world import knowledge_database
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, person

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
ADMIN = person("anna")
OFF = lambda _account, _text: QueryVector(SemanticState.OFF)  # noqa: E731
ROWS = [
    {
        "card_key": f"P-{number}",
        "title": f"Paint {number}",
        "description": "For metal.",
        "entity_type": "Paint",
        "fields": {"price": number + 0.05},
    }
    for number in range(1, 6)
]


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture
def base(database):
    values = {"name": "Paints", "audience": "all_employees"}
    base_id = create_base(database.session, ADMIN, values)["id"]
    fields = [{"key": "price", "label": "Price", "kind": "number"}]
    create_type(database.session, ADMIN, base_id, {"name": "Paint", "fields": fields})
    change_workflow_access(database.session, ADMIN, base_id, read=True, update=True)
    yield base_id
    database.query("DELETE FROM knowledge_bases")


@pytest.fixture
def project(database) -> str:
    project_id = str(uuid4())
    name = f"Shop {project_id[:8]}"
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


def _job(database, project: str, parent: str = "") -> str:
    job_id = str(uuid4())
    meta = json.dumps({"parent_job_id": parent} if parent else {})
    database.query(
        "INSERT INTO jobs (id, account_id, project_id, task_id, thread_id, status, meta, "
        "selected_workflow) VALUES (%s, %s, %s, %s, %s, 'in_progress', %s::jsonb, 'nightly')",
        (job_id, ACCOUNT, project, f"task-{job_id}", job_id, meta),
    )
    return job_id


def _run(database, base: str, project: str, job: str, action: str, **request) -> dict:
    run = WorkflowRun(job, ACCOUNT, project, "nightly")
    result = run_action(
        database.session,
        run_scope(run, [base]),
        action,
        request,
        embed=OFF,
        idempotency_key=f"run:{job}:{action}",
    )
    record_run_cards(database.session, run, action, action, base, result)
    return result


def test_a_run_from_rows_to_published_cards(database, base, project) -> None:
    job = _job(database, project)
    saved = _run(database, base, project, job, "save_draft", cards=ROWS)
    assert (
        _run(database, base, project, job, "save_draft", cards=ROWS)["draft_id"]
        == (saved["draft_id"])
    )
    done = _run(database, base, project, job, "publish", draft=saved)
    assert done["counts"] == {"new": 5, "changed": 0, "unchanged": 0}
    listed = _run(database, base, project, job, "list", sort="title")
    assert [card["fields"]["price"] for card in listed["cards"]] == [1.05, 2.05, 3.05, 4.05, 5.05]
    found = _run(database, base, project, job, "search", query="Paint 3", limit=1)
    assert found["results"][0]["card_key"] == "P-3"
    authors = database.query(
        "SELECT DISTINCT arrived_via FROM knowledge_card_revisions WHERE base_id = %s", (base,)
    )
    assert authors == [("workflow",)]


def test_the_runs_of_a_card(database, base, project) -> None:
    card = publication.publish_cards(database.session, ADMIN, base, ROWS[:1]).cards[0]["card_id"]
    parent = _job(database, project)
    child = _job(database, project, parent)
    _run(database, base, project, child, "get", card_id=card)
    _run(database, base, project, child, "get", card_id=card)
    runs = runs_of_card(database.session, ADMIN, base, card)["runs"]
    assert [(row["job_id"], row["action"], row["revision"]) for row in runs] == [(child, "get", 1)]
    # The run that called it read the same knowledge through it.
    marked = {str(row[0]) for row in database.query("SELECT job_id FROM knowledge_runs")}
    assert {parent, child} <= marked
    erase_card(database.session, ADMIN, base, card)
    assert database.query("SELECT 1 FROM knowledge_run_cards WHERE card_id = %s", (card,)) == []


def test_the_workflows_that_chose_a_base(database, base, project) -> None:
    step = json.dumps({"knowledge_base": {"action": "search", "base_ids": [base]}})
    with psycopg.connect(database.dsn) as conn:
        conn.execute(
            "INSERT INTO registry_workflows (workflow_key, display_name, account_id) "
            "VALUES ('nightly', 'Nightly report', %s)",
            (ACCOUNT,),
        )
        conn.execute(
            "INSERT INTO registry_workflow_steps (owner_workflow_id, step_id, step_kind, override) "
            "VALUES ('nightly', 'ask', 'knowledge_base', %s::jsonb)",
            (step,),
        )
    try:
        done = change_workflow_access(database.session, ADMIN, base, read=False, update=True)
        assert done["workflows"] == [
            {"workflow_id": "nightly", "name": "Nightly report", "reads": True, "updates": False}
        ]
    finally:
        database.query("DELETE FROM registry_workflows WHERE workflow_id = 'nightly'")
    # The step went with its workflow, and with it the choice.
    assert database.query("SELECT 1 FROM registry_workflow_steps") == []


def test_the_upgrade_makes_the_same_tables(database) -> None:
    tables = "('knowledge_run_cards', 'knowledge_runs')"
    shape = (
        "SELECT table_name, column_name, data_type, is_nullable, column_default "
        f"FROM information_schema.columns WHERE table_name IN {tables}"
    )
    checks = (
        "SELECT c.relname, k.conname, pg_get_constraintdef(k.oid) FROM pg_constraint k "
        f"JOIN pg_class c ON c.oid = k.conrelid WHERE c.relname IN {tables} "
        "OR k.conname = 'registry_workflow_steps_step_kind_check'"
    )
    indexes = f"SELECT indexdef FROM pg_indexes WHERE tablename IN {tables}"

    def state() -> list:
        return [sorted(database.query(query), key=repr) for query in (shape, checks, indexes)]

    schema = state()
    database.query("DROP TABLE knowledge_run_cards, knowledge_runs")
    migration = ROOT / "db/migrations/20261222190000_knowledge_in_workflows.sql"
    for _ in range(2):
        with psycopg.connect(database.dsn) as conn:
            conn.execute(migration.read_text(encoding="utf-8"))
    assert state() == schema
