"""Admin-oriented job lookup and deletion helpers."""

from __future__ import annotations

from collections.abc import Callable
from uuid import UUID

from core.infrastructure.db import psycopg_runtime as psycopg_runtime
from core.infrastructure.db.job_scope_contract import JOB_PROJECT_IDENTITY_CONDITIONS

#: Durable waits (approval, timer, child, event) are active: the run is not finished.
_ACTIVE_JOB_STATUSES = {
    "pending",
    "resume_pending",
    "in_progress",
    "awaiting_approval",
    "awaiting_timer",
    "awaiting_child",
    "awaiting_event",
}
_JOB_CHILD_TABLES = (
    "platform_events",
    "platform_action_log",
    "platform_agent_messages",
    "job_decision_overrides",
    "job_errors",
    "job_step_replays",
    "job_attachments",
)
_LANGGRAPH_CHECKPOINT_TABLES = (
    "checkpoint_writes",
    "checkpoint_blobs",
    "checkpoints",
)


def _normalize_job_id(job_id: object) -> str | None:
    value = str(job_id or "").strip()
    if not value:
        return None
    try:
        return str(UUID(value))
    except (AttributeError, TypeError, ValueError):
        return None


def get_job(conn, *, job_id: str) -> dict | None:
    normalized_job_id = _normalize_job_id(job_id)
    if normalized_job_id is None:
        return None

    with conn.cursor(cursor_factory=psycopg_runtime.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT
                j.*,
                p.name AS project_name,
                rw.display_name AS selected_workflow_display_name,
                COALESCE(rw.settings ? 'hook_storage', false) AS hook_storage,
                aw.display_name AS hook_author_workflow_display_name
            FROM jobs j
            LEFT JOIN projects p ON p.id = j.project_id
            LEFT JOIN registry_workflows rw ON rw.workflow_id = j.selected_workflow
            LEFT JOIN registry_workflows aw
                ON aw.workflow_id = rw.settings -> 'hook_storage' ->> 'author_workflow_id'
            WHERE j.id = %s
            """,
            (normalized_job_id,),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def get_job_stream_state(conn, *, job_id: str) -> dict | None:
    """Return the status, authorization key and approval version for a stream poll."""
    normalized_job_id = _normalize_job_id(job_id)
    if normalized_job_id is None:
        return None

    with conn.cursor(cursor_factory=psycopg_runtime.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT project_id, account_id, tenant_id, workspace_id, status, current_step_id,
                   COALESCE(NULLIF(BTRIM(selected_workflow), ''),
                            NULLIF(BTRIM(selected_workflow_key), ''),
                            selected_workflow_id::text,
                            NULLIF(BTRIM(meta ->> 'selected_workflow_id'), ''),
                            NULLIF(BTRIM(meta #>> '{invocation,selected_workflow_id}'), ''))
                       AS selected_workflow,
                   meta #>> '{public_progress_v1,marker_id}' AS progress_marker_id,
                   meta ->> 'state_approval_id' AS state_approval_id,
                   meta #>> '{workflow_wait,approval_id}' AS wait_approval_id,
                   CASE WHEN meta #>> '{public_progress_v1,snapshot,status}' = 'awaiting_approval'
                        THEN meta #>> '{public_progress_v1,snapshot,approval,approval_id}'
                   END AS projected_approval_id,
                   meta #>> '{workflow_resume,revision}' AS resume_revision,
                   CASE WHEN jsonb_typeof(meta -> 'approvals') = 'array'
                        THEN jsonb_array_length(meta -> 'approvals') ELSE 0
                   END AS approval_history_size
            FROM jobs WHERE id = %s
            """,
            (normalized_job_id,),
        )
        row = cur.fetchone()
        return dict(row) if row else None


def get_job_stream_runtime(conn, *, job_id: str) -> dict | None:
    """Return only the inputs used by the runtime and approval frame builders."""
    normalized_job_id = _normalize_job_id(job_id)
    if normalized_job_id is None:
        return None

    with conn.cursor(cursor_factory=psycopg_runtime.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT id, project_id, status, thread_id, error, last_error, last_response_excerpt,
                   task_summary, heartbeat_at, selected_workflow, current_step_id, current_group_id,
                   current_agent, worker_id, queue_name,
                   jsonb_build_object(
                       'workflow_wait', meta -> 'workflow_wait',
                       'queue_delivery', meta -> 'queue_delivery',
                       'project_policy_snapshot', meta -> 'project_policy_snapshot',
                       'retryable_interrupted_step', meta -> 'retryable_interrupted_step',
                       'test_mode', meta -> 'test_mode',
                       'selected_workflow_id', meta -> 'selected_workflow_id',
                       'invocation', jsonb_build_object(
                           'selected_workflow_id', meta #> '{invocation,selected_workflow_id}'
                       ),
                       'workflow_selection_source', meta -> 'workflow_selection_source',
                       'workflow_selection_reason', meta -> 'workflow_selection_reason'
                   ) AS meta
            FROM jobs WHERE id = %s
            """,
            (normalized_job_id,),
        )
        row = cur.fetchone()
        return dict(row) if row else None


def get_job_stream_approval_history(conn, *, job_id: str) -> list:
    """Read approval entries when the history size observed by the stream changes."""
    normalized_job_id = _normalize_job_id(job_id)
    if normalized_job_id is None:
        return []

    with conn.cursor() as cur:
        cur.execute("SELECT meta -> 'approvals' FROM jobs WHERE id = %s", (normalized_job_id,))
        row = cur.fetchone()
        return row[0] if row and isinstance(row[0], list) else []


def delete_job(
    conn,
    *,
    table_exists: Callable[[str], bool],
    get_job_func: Callable[[str], dict | None],
    job_id: str,
    allow_active: bool = False,
) -> bool:
    job = get_job_func(job_id)
    if not job:
        return False

    status = str(job.get("status") or "")
    if not allow_active and status in _ACTIVE_JOB_STATUSES:
        raise ValueError(f"Cannot delete active job #{job_id} (status={status})")

    with conn.cursor() as cur:
        thread_id = str(job.get("thread_id") or "").strip()
        if thread_id:
            for table in _LANGGRAPH_CHECKPOINT_TABLES:
                if table_exists(table):
                    cur.execute(
                        f"DELETE FROM {table} WHERE thread_id = %s",
                        (thread_id,),
                    )
        for table in _JOB_CHILD_TABLES:
            if table_exists(table):
                cur.execute(f"DELETE FROM {table} WHERE job_id = %s", (job_id,))
        cur.execute("DELETE FROM jobs WHERE id = %s", (job_id,))
        return bool(cur.rowcount)


_APPROVAL_JOB_COLUMNS = """
    j.id,
    LEFT(COALESCE(j.task_summary, ''), 512) AS task_summary,
    j.meta ->> 'run_title' AS run_title,
    j.project_id,
    j.tenant_id,
    j.workspace_id,
    j.account_id,
    p.name AS project_name,
    j.selected_workflow,
    j.started_at,
    j.thread_id
"""
_APPROVALS_FROM = """
    FROM jobs j JOIN projects p ON p.id = j.project_id
    WHERE j.status = 'awaiting_approval'
"""


def get_awaiting_approval_jobs(
    conn,
    *,
    account_id: str | None = None,
    sql_project_account_id_eq: str,
    sql_and: str,
) -> list[dict]:
    conditions = list(JOB_PROJECT_IDENTITY_CONDITIONS)
    params: list[str] = []

    normalized_account = str(account_id or "").strip()
    if normalized_account:
        conditions.append(sql_project_account_id_eq)
        params.append(normalized_account)

    where_sql = sql_and.join(conditions)
    with conn.cursor(cursor_factory=psycopg_runtime.extras.RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT {_APPROVAL_JOB_COLUMNS}
             {_APPROVALS_FROM} AND {where_sql}
             ORDER BY COALESCE(j.started_at, j.queued_at) DESC NULLS LAST, j.id DESC
            """,
            tuple(params),
        )
        return [dict(row) for row in cur.fetchall()]


def count_awaiting_approval_jobs(conn, *, scope_conditions: list[str], scope_params: list) -> int:
    where_sql = " AND ".join(scope_conditions)
    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) {_APPROVALS_FROM} AND {where_sql}", tuple(scope_params))
        return int(cur.fetchone()[0])


def page_awaiting_approval_jobs(
    conn, *, scope_conditions: list[str], scope_params: list, limit: int, offset: int
) -> tuple[list[dict], int]:
    """Count and page in one MVCC snapshot, even for an empty or out-of-range page."""
    where_sql = " AND ".join(scope_conditions)
    with conn.cursor(cursor_factory=psycopg_runtime.extras.RealDictCursor) as cur:
        cur.execute(
            f"""
            WITH scoped AS NOT MATERIALIZED (
                SELECT j.id, COALESCE(j.started_at, j.queued_at) AS sort_at
                {_APPROVALS_FROM} AND {where_sql}
            ), page_ids AS (
                SELECT id, sort_at FROM scoped
                ORDER BY sort_at DESC NULLS LAST, id DESC
                LIMIT %s OFFSET %s
            ), totals AS (SELECT COUNT(*) AS total FROM scoped)
            SELECT totals.total, {_APPROVAL_JOB_COLUMNS}
            FROM totals
            LEFT JOIN page_ids ON TRUE
            LEFT JOIN jobs j ON j.id = page_ids.id
            LEFT JOIN projects p ON p.id = j.project_id
            ORDER BY page_ids.sort_at DESC NULLS LAST, page_ids.id DESC
            """,
            (*scope_params, limit, min(offset, 2**63 - 1)),
        )
        rows = [dict(row) for row in cur.fetchall()]
    total = int(rows[0]["total"])
    jobs = []
    for row in rows:
        if row["id"] is not None:
            row.pop("total")
            jobs.append(row)
    return jobs, total


def get_pending_jobs(conn, *, project_id: str) -> list[dict]:
    with conn.cursor(cursor_factory=psycopg_runtime.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT id, task_id, task_summary, task_source, queued_at, queue_name, status, meta
              FROM jobs
             WHERE project_id = %s AND status IN ('pending', 'resume_pending')
             ORDER BY queued_at ASC NULLS LAST, id ASC
            """,
            (project_id,),
        )
        return [dict(row) for row in cur.fetchall()]
