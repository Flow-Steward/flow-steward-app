"""Retention of provider events and of every other stored copy of their content.

Same contract as ``retention_repository``: caller-owned cursor, transaction and
schema cache.
"""

from __future__ import annotations

from typing import Any

from core.application.tooling.ops.retention_cleanup_common import system_settings_store
from core.application.tooling.ops.retention_repository import _count, _table_exists

#: Provider events removed per transaction, so a poll never waits long for a lock.
PROVIDER_EVENT_BATCH_SIZE = 500

# Finished: every workflow start is accepted or failed, the last one before the
# cutoff. An event no workflow is bound to has no starts and ages from its arrival.
_FINISHED_PROVIDER_EVENT_WHERE = """
    i.account_id = %s
    AND i.received_at < NOW() - (%s * INTERVAL '1 day')
    AND NOT EXISTS (
        SELECT 1
        FROM provider_event_dispatches AS d
        WHERE d.event_row_id = i.event_row_id
          AND (
              d.status NOT IN ('accepted', 'failed')
              OR d.updated_at >= NOW() - (%s * INTERVAL '1 day')
          )
    )
"""


def _delete_or_count_finished_provider_events(
    cur,
    *,
    cache: dict[str, bool],
    account_id: str,
    days: int,
    dry_run: bool,
    limit: int = PROVIDER_EVENT_BATCH_SIZE,
) -> int:
    """Delete one batch of an account's finished provider events, or count them all.

    The dispatch records go with their event by cascade. ``source_id`` uniqueness
    lives on the deleted row, so each event leaves a payload-free marker in
    ``provider_webhook_deliveries``, in the same transaction. The key is
    ``provider_event_marker_key`` of ``provider_event_delivery``, spelled in SQL
    because the control image does not ship that module; ``record_provider_event``
    reads it and ignores a replay.
    """
    if not _table_exists(cur, cache, "provider_event_inbox"):
        return 0
    params = (system_settings_store.normalize_account_id(account_id), days, days)
    if dry_run:
        return _count(
            cur,
            "SELECT COUNT(*) FROM provider_event_inbox AS i WHERE "
            + _FINISHED_PROVIDER_EVENT_WHERE,
            params,
        )
    cur.execute(
        "SELECT i.event_row_id FROM provider_event_inbox AS i WHERE "
        + _FINISHED_PROVIDER_EVENT_WHERE
        + " ORDER BY i.received_at LIMIT %s FOR UPDATE OF i SKIP LOCKED",
        (*params, limit),
    )
    event_row_ids = [str(row[0]) for row in cur.fetchall()]
    if not event_row_ids:
        return 0
    cur.execute(
        """
        INSERT INTO provider_webhook_deliveries (provider_key, delivery_key, request_id, status)
        SELECT i.provider_key,
               i.project_id::text || '||provider-trigger:' || i.provider_key || ':' || i.source_id,
               i.source_id,
               'accepted'
        FROM provider_event_inbox AS i
        WHERE i.event_row_id = ANY(%s::uuid[])
        ON CONFLICT (provider_key, delivery_key) DO NOTHING
        """,
        (event_row_ids,),
    )
    cur.execute(
        "DELETE FROM provider_event_inbox WHERE event_row_id = ANY(%s::uuid[])",
        (event_row_ids,),
    )
    return int(cur.rowcount or 0)


#: Ledger types that record who did what or why a request was refused. They are
#: audit and security records, so no window here removes them.
AUDIT_LEDGER_EVENT_TYPES = (
    "event.redrive.requested",
    "workflow.ingress.duplicate",
    "workflow.ingress.rejected",
)

# Few rows are pending at a time. Read once per batch: looked up per ledger row,
# either list costs a scan of the project's whole history.
_PENDING_DELIVERIES_CTE = """
    WITH pending_logs AS MATERIALIZED (
        SELECT request_jsonb -> 'event' ->> 'event_id' AS event_id
        FROM notification_delivery_logs
        WHERE status = 'pending'
    ),
    pending_starts AS MATERIALIZED (
        SELECT i.project_id, i.event_type, i.payload
        FROM provider_event_dispatches AS d
        JOIN provider_event_inbox AS i ON i.event_row_id = d.event_row_id
        WHERE d.status = 'pending'
    )
"""

# Provider events and project notifications are the writers that use the
# aggregate type 'project'. A ledger row of theirs is finished when:
# - it and its last delivery are older than the cutoff (occurred_at is the time
#   of recording for these writers; updated_at also moves when a job is deleted);
# - no job is left whose incident and trace pages read it (job_id is set to NULL
#   when the job goes);
# - no delivery, outbox row or workflow start of the event is pending. A delivery
#   is made in the call that records it as 'matched' and nothing resumes one, so an
#   old 'matched' means only that its result could not be recorded;
# - no command audit record points at it.
_FINISHED_LEDGER_EVENT_WHERE = """
    l.account_id = %(account_id)s
    AND l.aggregate_type = 'project'
    AND l.event_type <> ALL(%(audit_types)s)
    AND l.job_id IS NULL
    AND l.created_at < NOW() - (%(days)s * INTERVAL '1 day')
    AND l.occurred_at < NOW() - (%(days)s * INTERVAL '1 day')
    AND COALESCE(l.last_dispatch_at, l.created_at) < NOW() - (%(days)s * INTERVAL '1 day')
    AND NOT EXISTS (
        SELECT 1
        FROM event_dispatches AS d
        WHERE d.event_id = l.event_id
          AND (
              d.status IN ('queued', 'dispatching')
              OR (d.status = 'failed' AND d.next_attempt_at IS NOT NULL)
          )
    )
    AND NOT EXISTS (SELECT 1 FROM pending_logs AS n WHERE n.event_id = l.event_id)
    AND NOT EXISTS (
        SELECT 1
        FROM domain_event_outbox AS o
        WHERE o.event_id = l.event_id AND o.status = 'pending'
    )
    AND NOT EXISTS (
        SELECT 1
        FROM pending_starts AS s
        WHERE s.project_id = l.project_id
          AND s.event_type = l.event_type
          AND l.payload_jsonb @> s.payload
    )
    AND NOT EXISTS (SELECT 1 FROM command_audit_log AS c WHERE c.event_id = l.event_id)
"""

# The delivery log has no foreign key to the ledger, only the event id inside the
# request. An entry goes after its event, so it is kept for as long as the event.
_FINISHED_NOTIFICATION_LOG_WHERE = """
    n.project_id IN (SELECT p.id FROM projects AS p WHERE p.account_id = %(account_id)s)
    AND n.created_at < NOW() - (%(days)s * INTERVAL '1 day')
    AND n.status <> 'pending'
    AND n.job_id IS NULL
    AND NOT EXISTS (
        SELECT 1
        FROM domain_event_ledger AS l
        WHERE l.event_id = n.request_jsonb -> 'event' ->> 'event_id'
    )
"""

# The calls that log the event itself without a job. Entries of a job go with the
# job. An emptied request marks an entry as done.
_INVOCATION_CONTENT_WHERE = """
    e.account_id = %(account_id)s
    AND e.invocation_type IN (
        'notification_provider_deliver',
        'notification_provider_ingress',
        'task_provider_normalize'
    )
    AND e.job_id IS NULL
    AND e.created_at < NOW() - (%(days)s * INTERVAL '1 day')
    AND e.request_jsonb <> '{}'::jsonb
"""


def _event_history_params(account_id: str, days: int, limit: int) -> dict[str, Any]:
    return {
        "account_id": system_settings_store.normalize_account_id(account_id),
        "days": days,
        "limit": limit,
        "audit_types": list(AUDIT_LEDGER_EVENT_TYPES),
    }


def _delete_or_count_finished_ledger_events(
    cur,
    *,
    cache: dict[str, bool],
    account_id: str,
    days: int,
    dry_run: bool,
    limit: int = PROVIDER_EVENT_BATCH_SIZE,
) -> int:
    """Delete one batch of an account's finished ledger events, or count them all.

    Dispatches and delivery attempts go by cascade. Nothing deduplicates on these
    rows: a repeated provider event stops at ``record_provider_event``, a repeated
    delivery at ``external_effects``.
    """
    if not _table_exists(cur, cache, "domain_event_ledger"):
        return 0
    params = _event_history_params(account_id, days, limit)
    if dry_run:
        return _count(
            cur,
            _PENDING_DELIVERIES_CTE
            + "SELECT COUNT(*) FROM domain_event_ledger AS l WHERE "
            + _FINISHED_LEDGER_EVENT_WHERE,
            params,
        )
    cur.execute(
        _PENDING_DELIVERIES_CTE + "DELETE FROM domain_event_ledger WHERE id = ANY(ARRAY("
        "SELECT l.id FROM domain_event_ledger AS l WHERE "
        + _FINISHED_LEDGER_EVENT_WHERE
        + " LIMIT %(limit)s FOR UPDATE OF l SKIP LOCKED))",
        params,
    )
    return int(cur.rowcount or 0)


def _delete_or_count_finished_notification_logs(
    cur,
    *,
    cache: dict[str, bool],
    account_id: str,
    days: int,
    dry_run: bool,
    limit: int = PROVIDER_EVENT_BATCH_SIZE,
) -> int:
    """Delete one batch of delivery-log entries whose event is gone, or count them.

    A dry run leaves the events in place, so it counts only entries that already
    have none.
    """
    if not _table_exists(cur, cache, "notification_delivery_logs"):
        return 0
    params = _event_history_params(account_id, days, limit)
    if dry_run:
        return _count(
            cur,
            "SELECT COUNT(*) FROM notification_delivery_logs AS n WHERE "
            + _FINISHED_NOTIFICATION_LOG_WHERE,
            params,
        )
    cur.execute(
        "DELETE FROM notification_delivery_logs WHERE id = ANY(ARRAY("
        "SELECT n.id FROM notification_delivery_logs AS n WHERE "
        + _FINISHED_NOTIFICATION_LOG_WHERE
        + " LIMIT %(limit)s FOR UPDATE OF n SKIP LOCKED))",
        params,
    )
    return int(cur.rowcount or 0)


def _clear_or_count_invocation_contents(
    cur,
    *,
    cache: dict[str, bool],
    account_id: str,
    days: int,
    dry_run: bool,
    limit: int = PROVIDER_EVENT_BATCH_SIZE,
) -> int:
    """Empty the event content of one batch of extension-call entries, or count them.

    The log is also the audit trail of extension calls, so the entry stays: which
    extension was called, when, by whom, for which event id and with what status.
    """
    if not _table_exists(cur, cache, "extension_invocation_logs"):
        return 0
    params = _event_history_params(account_id, days, limit)
    if dry_run:
        return _count(
            cur,
            "SELECT COUNT(*) FROM extension_invocation_logs AS e WHERE "
            + _INVOCATION_CONTENT_WHERE,
            params,
        )
    cur.execute(
        "UPDATE extension_invocation_logs SET request_jsonb = '{}'::jsonb, "
        "response_jsonb = '{}'::jsonb, error_text = NULL WHERE id = ANY(ARRAY("
        "SELECT e.id FROM extension_invocation_logs AS e WHERE "
        + _INVOCATION_CONTENT_WHERE
        + " LIMIT %(limit)s FOR UPDATE OF e SKIP LOCKED))",
        params,
    )
    return int(cur.rowcount or 0)
