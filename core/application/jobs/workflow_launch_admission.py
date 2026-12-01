"""Account-scoped admission of new workflow launches."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from core.application.management.errors import ServiceError, ServiceUnavailableError

AccountLaunchLimit = Callable[[str, str], int | None]

_LAUNCH_SOURCES = (
    "manual",
    "manual_ui",
    "job_restart",
    "manual_retry_step",
    "mcp_workflow",
    "webhook",
    "provider",
    "schedule",
    "command_dispatch",
    "workflow_test_run",
    "step_test_run",
)
_PENDING_RUNS = "pending_runs"
_LAUNCHES_PER_MINUTE = "launches_per_minute"


class WorkflowLaunchLimitedError(ServiceError):
    status_code = 429

    def __init__(self, code: str, message: str, *, retry_after: int | None = None) -> None:
        payload = {"error": message, "code": code}
        if retry_after is not None:
            payload["retry_after"] = retry_after
        super().__init__(message, payload=payload)


def account_launch_limits(service: Any, *, required_source: str = "") -> AccountLaunchLimit | None:
    """Resolve limits from the entitlement service belonging to this process."""
    required_source = str(required_source or "").strip()
    if not required_source and not getattr(service, "source_owner", None):
        return None

    def limit(account_id: str, key: str) -> int | None:
        if required_source and getattr(service, "source_owner", None) != required_source:
            raise ServiceUnavailableError("Workflow launch limits are temporarily unavailable")
        read_limit = getattr(service, "limit", None)
        return read_limit(account_id, key) if callable(read_limit) else None

    return limit


def _queue_full() -> WorkflowLaunchLimitedError:
    return WorkflowLaunchLimitedError(
        "tenant_queue_full", "Workflow queue is full. Retry when a space becomes available."
    )


def _launch_rate_exceeded(retry_after: int | None) -> WorkflowLaunchLimitedError:
    return WorkflowLaunchLimitedError(
        "tenant_launch_rate_limited",
        "Workflow launch rate limit reached. Retry later.",
        retry_after=retry_after,
    )


def check_launch_admission(
    conn: Any,
    *,
    project_id: Any,
    task_source: str,
    account_launch_limit: AccountLaunchLimit | None,
) -> str | None:
    """Reserve admission under the caller's job creation transaction."""
    if account_launch_limit is None or task_source not in _LAUNCH_SOURCES:
        return None

    with conn.cursor() as cur:
        cur.execute("SELECT account_id FROM projects WHERE id = %s", (project_id,))
        row = cur.fetchone()
        if not row or not row[0]:
            raise ServiceUnavailableError("The workflow project account is unavailable")
        account_id = str(row[0])
        # Use a different key space from execution and lock through the actual
        # job/outbox commit. Counts are read in new READ COMMITTED statements.
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended('workflow_launch:' || %s, 0))",
            (account_id,),
        )
        pending = account_launch_limit(account_id, _PENDING_RUNS)
        launch_rate = account_launch_limit(account_id, _LAUNCHES_PER_MINUTE)
        if pending == 0:
            raise _queue_full()
        if launch_rate == 0:
            raise _launch_rate_exceeded(None)
        if pending is not None:
            cur.execute(
                """
                SELECT count(*)
                  FROM (
                    SELECT 1
                      FROM jobs
                      JOIN job_dispatch_outbox AS outbox ON outbox.job_id = jobs.id
                     WHERE jobs.account_id = %s
                       AND (
                            jobs.task_source = ANY(%s)
                            OR jobs.meta ? 'rerun_from_job_id'
                            OR jobs.meta->'last_retry_step_request'->>'manual' = 'true'
                       )
                       AND jobs.status IN ('pending', 'queued')
                       AND NULLIF(jobs.worker_id, '') IS NULL
                       AND jobs.deleted_at IS NULL
                     LIMIT %s
                  ) AS waiting
                """,
                (account_id, list(_LAUNCH_SOURCES), pending),
            )
            if cur.fetchone()[0] >= pending:
                raise _queue_full()
        if launch_rate is not None:
            cur.execute(
                """
                SELECT GREATEST(1, CEIL(EXTRACT(EPOCH FROM
                    accepted_at + INTERVAL '1 minute' - statement_timestamp())))::integer
                  FROM workflow_launch_admissions
                 WHERE account_id = %s
                   AND accepted_at > statement_timestamp() - INTERVAL '1 minute'
                 ORDER BY accepted_at DESC
                 LIMIT 1 OFFSET %s
                """,
                (account_id, launch_rate - 1),
            )
            retry = cur.fetchone()
            if retry:
                raise _launch_rate_exceeded(retry[0])
    return account_id if pending is not None or launch_rate is not None else None


def record_launch_admission(conn: Any, *, account_id: str, job_id: Any) -> None:
    """Keep the recent admission window independent of job and outbox retention."""
    with conn.cursor() as cur:
        cur.execute(
            """
            DELETE FROM workflow_launch_admissions
             WHERE account_id = %s
               AND accepted_at <= statement_timestamp() - INTERVAL '1 minute'
            """,
            (account_id,),
        )
        cur.execute(
            """
            INSERT INTO workflow_launch_admissions (account_id, job_id, accepted_at)
            VALUES (%s, %s, statement_timestamp())
            """,
            (account_id, job_id),
        )
