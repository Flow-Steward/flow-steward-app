"""Received and emitted events leave no outbox row, because no worker claims them.

Runs the worker's own event service and the extension event entrypoint on the
canonical PostgreSQL schema. The rule runs while the event is received, and the
event itself is kept in ``job_reaction_events`` or ``domain_event_ledger``.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from core.application.auth.config import DEFAULT_ACCOUNT_ID, DEFAULT_TENANT_ID
from core.application.management.command_models import ReactionEventIngestInput
from core.application.management.scope import ScopeContext
from core.entrypoints.cli import worker_event_ingress
from core.infrastructure.db.platform_stores import PlatformInboundPollingStore
from core.infrastructure.extension_runtime.extension_runtime import emit_extension_event

pytestmark = pytest.mark.integration


@pytest.fixture
def store(disposable_db) -> Iterator[PlatformInboundPollingStore]:
    with PlatformInboundPollingStore.dedicated(disposable_db.dsn) as opened:
        yield opened


def _rows(store: Any, query: str, params: tuple[Any, ...]) -> list[tuple[Any, ...]]:
    with store.conn.cursor() as cur:
        cur.execute(query, params)
        return [tuple(row) for row in cur.fetchall()]


def _seed_project(store: Any) -> str:
    project_id = str(uuid4())
    with store.conn.cursor() as cur:
        cur.execute(
            "INSERT INTO projects (id, name, account_id) VALUES (%s, %s, %s)",
            (project_id, f"received-events-{project_id[:8]}", DEFAULT_ACCOUNT_ID),
        )
    return project_id


def _seed_waiting_job(store: Any, *, project_id: str, workflow_id: str) -> str:
    job_id = str(uuid4())
    with store.conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO jobs (
                id, account_id, tenant_id, project_id, task_id, thread_id, task_summary,
                status, meta
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'awaiting_approval',
                      jsonb_build_object('selected_workflow_id', %s::text))
            """,
            (
                job_id,
                DEFAULT_ACCOUNT_ID,
                DEFAULT_TENANT_ID,
                project_id,
                f"task-{job_id[:8]}",
                f"thread-{job_id}",
                "Wait for a comment",
                workflow_id,
            ),
        )
    return job_id


def test_received_job_event_runs_its_rule_and_stores_no_outbox_row(store, monkeypatch) -> None:
    workflow_id = f"wf-received-{uuid4().hex[:8]}"
    project_id = _seed_project(store)
    job_id = _seed_waiting_job(store, project_id=project_id, workflow_id=workflow_id)
    with store.conn.cursor() as cur:
        cur.execute(
            "INSERT INTO registry_workflows (workflow_key, display_name, account_id) "
            "VALUES (%s, 'Received events fixture', %s)",
            (workflow_id, DEFAULT_ACCOUNT_ID),
        )
        cur.execute(
            "INSERT INTO workflow_reactions "
            "(workflow_id, reaction_key, event_type, action_jsonb, account_id) "
            "VALUES (%s, 'comment_approves', 'external.comment.received', "
            '\'{"type": "approve_job"}\'::jsonb, %s)',
            (workflow_id, DEFAULT_ACCOUNT_ID),
        )
    monkeypatch.setattr(worker_event_ingress, "workflow_exists", lambda value: value == workflow_id)
    resumed: list[dict[str, Any]] = []

    class ApprovalService:
        def resume_task(self, **kwargs: Any) -> SimpleNamespace:
            resumed.append(kwargs)
            return SimpleNamespace(status="in_progress")

    service = worker_event_ingress._event_command_service_factory(
        bl=store, approval_command_service_factory=ApprovalService
    )()

    result = service.ingest_reaction_event(
        ReactionEventIngestInput(
            event_type="external.comment.received",
            job_id=job_id,
            source="sample_tasks",
            source_id="comment-1",
            event_key="comment.created",
            dedupe_key=f"{job_id}-comment-1",
            payload={"text": "looks good", "approval_id": "approval-1"},
        ),
        scope=ScopeContext(
            account_id=DEFAULT_ACCOUNT_ID, project_id=project_id, principal_type="system_actor"
        ),
    ).dump()

    assert [item["reaction_key"] for item in result["reactions"]] == ["comment_approves"]
    assert [call["thread_id"] for call in resumed] == [f"thread-{job_id}"]
    assert _rows(
        store,
        "SELECT event_type, payload_jsonb->>'text', processed FROM job_reaction_events "
        "WHERE job_id = %s",
        (job_id,),
    ) == [("external.comment.received", "looks good", True)]
    assert (
        _rows(store, "SELECT event_type FROM domain_event_outbox WHERE job_id = %s", (job_id,))
        == []
    )


def test_emitted_extension_event_is_in_the_ledger_and_not_in_the_outbox(store) -> None:
    project_id = _seed_project(store)

    result = emit_extension_event(
        {
            "runtime": {"contract_version": "extension_host_v2"},
            "extension_key": "fixture.items",
            "supported_events": ["fixture.item.created"],
        },
        event_type="fixture.item.created",
        correlation_id="item-1",
        summary="Item created",
        payload={"item_id": "item-1"},
        scope=ScopeContext(account_id=DEFAULT_ACCOUNT_ID, project_id=project_id),
        runtime_context={"logger": store},
    )

    assert result["status"] == "accepted"
    assert _rows(
        store,
        "SELECT event_id, event_type, payload_jsonb->>'item_id' FROM domain_event_ledger "
        "WHERE project_id = %s",
        (project_id,),
    ) == [(result["event"]["event_id"], "fixture.item.created", "item-1")]
    assert (
        _rows(
            store, "SELECT event_type FROM domain_event_outbox WHERE project_id = %s", (project_id,)
        )
        == []
    )
