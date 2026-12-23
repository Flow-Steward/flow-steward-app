"""Reusable helpers for active job monitoring queries."""

from __future__ import annotations

from core.infrastructure.db import psycopg_runtime as psycopg_runtime


def get_active_jobs(*, conn) -> list[dict]:
    with conn.cursor(cursor_factory=psycopg_runtime.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT
                j.id,
                j.project_id,
                p.name AS project_name,
                j.task_id,
                -- This list is for whoever looks after the server: a restricted run
                -- shows its workflow and its state, and no text (ADR 0086 §4).
                CASE WHEN j.restricted THEN j.selected_workflow ELSE j.task_summary END
                    AS task_summary,
                CASE WHEN NOT j.restricted THEN j.meta ->> 'run_title' END AS run_title,
                j.status,
                j.started_at,
                j.queued_at,
                j.worker_id,
                j.selected_workflow,
                j.current_step_id,
                j.current_group_id,
                j.current_agent,
                j.heartbeat_at,
                CASE WHEN NOT j.restricted THEN j.last_error END AS last_error,
                CASE WHEN NOT j.restricted THEN j.last_response_excerpt END
                    AS last_response_excerpt
            FROM jobs j
            JOIN projects p ON p.id = j.project_id
            WHERE j.status IN (
                'pending', 'resume_pending', 'in_progress',
                'awaiting_approval', 'awaiting_timer', 'awaiting_child', 'awaiting_event'
            )
            ORDER BY
                j.heartbeat_at DESC NULLS LAST,
                j.started_at DESC
            """
        )
        return cur.fetchall()


def get_executing_jobs(*, conn) -> list[dict]:
    """The runs a step of which is running now. The commands of a new release ask this of the
    database of the release before it, so it reads only columns that every release has."""
    with conn.cursor(cursor_factory=psycopg_runtime.extras.RealDictCursor) as cur:
        cur.execute("SELECT id, status FROM jobs WHERE status = 'in_progress'")
        return cur.fetchall()
