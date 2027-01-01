"""The outbox cleanup removes only pending rows no worker will ever claim."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from core.application.jobs.workflow_knowledge_sync_requests import (
    WORKFLOW_KNOWLEDGE_SYNC_REQUESTED_EVENT_TYPE,
)
from core.application.tooling.db import migration_runner
from core.infrastructure.db.platform_logger_jobs_mixin import TERMINAL_MEMORY_CURATION_EVENT_TYPE

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "db/migrations/20261231120000_delete_unread_domain_event_outbox_rows.sql"


def test_outbox_cleanup_keeps_claimed_types_and_finished_rows(disposable_db_conn):
    conn = disposable_db_conn
    migration = MIGRATION.read_text(encoding="utf-8")
    assert migration_runner.parse_transactional(migration)
    assert migration_runner.find_explicit_transaction_control(migration) == []
    marker = f"outbox-cleanup-{uuid4()}"

    def remaining() -> set[tuple[str, str]]:
        return set(
            conn.execute(
                "SELECT event_type, status FROM public.domain_event_outbox WHERE aggregate_id = %s",
                (marker,),
            ).fetchall()
        )

    kept = {
        (TERMINAL_MEMORY_CURATION_EVENT_TYPE, "pending"),
        (WORKFLOW_KNOWLEDGE_SYNC_REQUESTED_EVENT_TYPE, "pending"),
        ("external.comment.received", "published"),
        ("external.comment.received", "failed"),
    }
    unread = {
        ("external.comment.received", "pending"),
        ("notification.interaction_received", "pending"),
        ("fixture.item.created", "pending"),
    }
    with conn.transaction(force_rollback=True):
        for event_type, status in kept | unread:
            conn.execute(
                "INSERT INTO public.domain_event_outbox (event_type, status, aggregate_id) "
                "VALUES (%s, %s, %s)",
                (event_type, status, marker),
            )
        assert remaining() == kept | unread

        conn.execute(migration)
        assert remaining() == kept

        conn.execute(migration)
        assert remaining() == kept
