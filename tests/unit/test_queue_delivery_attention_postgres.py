"""PostgreSQL contracts for the queue delivery attention page."""

from __future__ import annotations

import json
import re
import uuid
from types import SimpleNamespace
from typing import Any

from psycopg.types.json import Jsonb

from core.application.jobs.queue_delivery_queries import load_queue_delivery_attention_jobs
from tests.unit.test_job_list_page_first_postgres import _plan_nodes, _RecordingConnection


def _logger(conn):
    return SimpleNamespace(
        conn=conn,
        _column_exists=lambda table, column: (
            table == "jobs" and column in {"deleted_at", "acknowledged_at"}
        ),
    )


def test_attention_page_preserves_priority_order_project_scope_and_payload(audit_db) -> None:
    _store, conn, _workflow_id, project_id = audit_db
    with conn.transaction(force_rollback=True):
        conn.execute("SET LOCAL TIME ZONE 'UTC'")
        trashed_project_id = conn.execute(
            "INSERT INTO projects (name, deleted_at) VALUES ('Archived sample', now()) RETURNING id"
        ).fetchone()[0]
        dead_letter = {
            "state": "dead_lettered",
            "dead_lettered_at": "2026-07-04T10:00:00+00:00",
            "last_failure_code": "project_not_found",
            "last_failure_message": "Sample delivery failure",
            "attempt_count": 3,
            "retry_count": 2,
            "policy": {"retry_max_attempts": 2},
        }
        delivered = {"state": "delivery_succeeded", "delivery_succeeded": True}
        newest_dead, tied_dead, other_dead, fallback_dead, *remaining = sorted(
            uuid.uuid4() for _ in range(13)
        )
        (
            dated_failure,
            finished_failure,
            started_failure,
            acknowledged,
            deleted,
            failed_dead,
            not_delivered,
            no_status,
            missing_delivery,
        ) = remaining

        def insert(job_id, status, delivery, *, project=project_id, days=(0, 0), **flags):
            started_day, finished_day = days
            conn.execute(
                """
                INSERT INTO jobs (id, project_id, task_id, status, meta,
                                  started_at, finished_at, queued_at, last_error,
                                  acknowledged_at, deleted_at)
                VALUES (%s, %s, %s, %s, %s,
                        DATE '2026-07-01' + %s,
                        DATE '2026-07-01' + NULLIF(%s, 0),
                        DATE '2026-07-31', 'Sample execution failure',
                        CASE WHEN %s THEN now() END, CASE WHEN %s THEN now() END)
                """,
                (
                    job_id,
                    project,
                    str(job_id),
                    status,
                    None if delivery is None else Jsonb({"queue_delivery": delivery}),
                    started_day,
                    finished_day,
                    flags.get("acknowledged", False),
                    flags.get("deleted", False),
                ),
            )

        insert(tied_dead, "triage_needed", dead_letter, days=(8, 9))
        insert(newest_dead, "TRIAGE_NEEDED", dead_letter, days=(0, 1))
        insert(
            other_dead,
            "triage_needed",
            {**dead_letter, "dead_lettered_at": "2026-07-03T10:00:00+00:00"},
            project=trashed_project_id,
        )
        insert(fallback_dead, "triage_needed", {"state": "dead_lettered"}, days=(0, 1))
        insert(
            dated_failure,
            "FAILED",
            {**delivered, "dead_lettered_at": "2026-07-09T10:00:00+00:00"},
            days=(0, 1),
        )
        insert(
            finished_failure,
            "max_iterations",
            {"delivery_succeeded": "true", "state": None},
            days=(0, 6),
        )
        insert(started_failure, "retryable_interrupted_step", delivered, days=(5, 0))
        insert(acknowledged, "triage_needed", dead_letter, acknowledged=True)
        insert(deleted, "triage_needed", dead_letter, deleted=True)
        insert(failed_dead, "failed", {**delivered, "state": "dead_lettered"})
        insert(not_delivered, "failed", {"delivery_succeeded": False})
        insert(no_status, "completed", delivered)
        insert(missing_delivery, "failed", None)

        logger = _logger(conn)
        rows = load_queue_delivery_attention_jobs(logger, limit=25)
        assert [row["job_id"] for row in rows] == [
            str(job_id)
            for job_id in (
                newest_dead,
                tied_dead,
                other_dead,
                fallback_dead,
                dated_failure,
                finished_failure,
                started_failure,
            )
        ]
        first, _tied, archived, _fallback, failed, *_ = rows
        assert first["status"] == "triage_needed"
        assert first["attention_kind"] == "dead_lettered"
        assert first["project_state"] == "active"
        assert first["retry_count"] == 2
        assert first["retry_max_attempts"] == 2
        assert first["failure_code"] == "project_not_found"
        assert first["failure_message"] == "Sample delivery failure"
        assert first["dead_lettered_at"] == "2026-07-04T10:00:00+00:00"
        assert archived["project_name"] == "Archived sample"
        assert archived["project_state"] == "trashed"
        assert archived["project_deleted_at"]
        assert failed["attention_kind"] == "execution_failed_after_delivery"
        assert failed["failure_message"] == "Sample execution failure"

        scoped = load_queue_delivery_attention_jobs(logger, project_id=str(project_id), limit=3)
        assert scoped == [rows[0], rows[1], rows[3]]


def test_attention_plan_reads_metadata_only_for_the_limited_page(audit_db) -> None:
    _store, conn, _workflow_id, project_id = audit_db
    candidate_count = 96
    page_size = 5
    with conn.transaction(force_rollback=True):
        conn.execute(
            """
            WITH payload AS MATERIALIZED (
                SELECT string_agg(md5(value::text), '' ORDER BY value) AS data
                FROM generate_series(1, 2048) AS series(value)
            )
            INSERT INTO jobs (project_id, task_id, status, finished_at, meta)
            SELECT %s, seq::text,
                   CASE WHEN seq %% 2 = 0 THEN 'triage_needed' ELSE 'failed' END,
                   TIMESTAMPTZ '2026-07-01 10:00:00+00' + seq * INTERVAL '1 minute',
                   jsonb_build_object(
                       'workflow_resume', payload.data,
                       'queue_delivery', jsonb_build_object(
                           'state', CASE WHEN seq %% 2 = 0
                                         THEN 'dead_lettered' ELSE 'delivery_succeeded' END,
                           'delivery_succeeded', true,
                           'dead_lettered_at', CASE WHEN seq %% 2 = 0
                                         THEN TIMESTAMPTZ '2026-07-02 10:00:00+00'
                                              + seq * INTERVAL '1 minute' END
                       )
                   )
            FROM generate_series(1, %s) AS jobs(seq)
            CROSS JOIN payload
            """,
            (project_id, candidate_count),
        )
        conn.execute("ANALYZE jobs")
        count, largest_value = conn.execute(
            "SELECT count(*), max(pg_column_size(meta)) FROM jobs WHERE project_id = %s",
            (project_id,),
        ).fetchone()
        assert count == candidate_count
        assert largest_value > 32_768
        recording = _RecordingConnection(conn)
        rows = load_queue_delivery_attention_jobs(_logger(recording), limit=page_size)
        assert [row["task_id"] for row in rows] == ["96", "94", "92", "90", "88"]
        [(query, params)] = recording.statements

        # EXPLAIN runs the captured production query with the original bindings.
        # Report actual work on this disposable fixture without a timing threshold.
        (explained,) = conn.execute(
            f"EXPLAIN (ANALYZE, BUFFERS, VERBOSE, FORMAT JSON) {query.as_string(conn)}", params
        ).fetchone()

    explanation = (explained if isinstance(explained, list) else json.loads(explained))[0]
    plan = explanation["Plan"]
    nodes = list(_plan_nodes(plan))
    limits = [node for node in nodes if node["Node Type"] == "Limit"]
    assert any(node["Actual Rows"] == page_size for node in limits), explanation

    def metadata_work(node: dict[str, Any]) -> list[tuple[str, str]]:
        work = []
        for field in ("Filter", "Index Cond", "Recheck Cond", "Join Filter", "Sort Key", "Output"):
            expression = str(node.get(field, ""))
            # A bare meta pointer can pass through a scan without reading TOAST.
            # Sorting candidates must also avoid carrying that full row value.
            pattern = (
                r"\bmeta\b\s*(?:->|#>)"
                if field == "Output" and "Sort Key" not in node
                else r"\bmeta\b"
            )
            if re.search(pattern, expression):
                work.append((field, expression))
        return work

    before_page = [
        (node["Node Type"], work)
        for limit in limits
        for node in _plan_nodes(limit)
        if (work := metadata_work(node))
    ]
    too_many_rows = [
        (node["Node Type"], node["Actual Rows"], node["Actual Loops"])
        for node in nodes
        if metadata_work(node) and node["Actual Rows"] * node["Actual Loops"] > page_size
    ]
    evidence = {
        "candidates": candidate_count,
        "max_metadata_bytes": largest_value,
        "execution_ms": explanation["Execution Time"],
        "shared_hit_blocks": plan["Shared Hit Blocks"],
        "shared_read_blocks": plan["Shared Read Blocks"],
        "metadata_before_page": before_page,
        "metadata_over_page_size": too_many_rows,
    }
    print(json.dumps(evidence))
    assert not before_page and not too_many_rows, evidence
