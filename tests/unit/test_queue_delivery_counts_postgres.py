"""Queue-delivery counts read stored columns, never jobs.meta, and count the same jobs.

`load_queue_delivery_counts` used to read `meta->'queue_delivery'` for every job.
jobs.meta is large and toasted, so the monitoring summary and the project overview
decompressed every job's meta (1.7 s for 700 jobs on the demo). The counts now read
two stored generated columns through a small partial index. These tests pin both
halves: the four counts equal the meta-based query on a mixed matrix of jobs, and
the plan neither reads meta nor misses the index.
"""

from __future__ import annotations

import itertools
import json
import re
import uuid
from pathlib import Path

import psycopg
import pytest

from core.application.jobs.queue_delivery_queries import load_queue_delivery_counts
from core.application.tooling.db import migration_runner

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = "20261203120000_jobs_queue_delivery_count_columns.sql"
INDEX = "idx_jobs_queue_delivery_counts"
COUNT_KEYS = (
    "queued_pending_jobs",
    "retrying_delivery_jobs",
    "dead_lettered_jobs",
    "post_claim_execution_failed_jobs",
)

# The query as it was before the columns existed, kept verbatim as the reference.
_META_COUNTS_SQL = """
    SELECT
        COUNT(*) FILTER (
            WHERE LOWER(COALESCE(status, '')) = 'pending'
              AND COALESCE(meta->'queue_delivery'->>'state', 'queued') <> 'retrying_delivery'
        )::int AS queued_pending_jobs,
        COUNT(*) FILTER (
            WHERE COALESCE(meta->'queue_delivery'->>'state', '') = 'retrying_delivery'
        )::int AS retrying_delivery_jobs,
        COUNT(*) FILTER (
            WHERE COALESCE(meta->'queue_delivery'->>'state', '') = 'dead_lettered'
              {acknowledged_filter}
        )::int AS dead_lettered_jobs,
        COUNT(*) FILTER (
            WHERE COALESCE(meta->'queue_delivery'->>'delivery_succeeded', 'false') = 'true'
              AND COALESCE(meta->'queue_delivery'->>'state', '') <> 'dead_lettered'
              {acknowledged_filter}
              AND LOWER(COALESCE(status, '')) IN (
                'failed',
                'max_iterations',
                'retryable_interrupted_step'
              )
        )::int AS post_claim_execution_failed_jobs
    FROM jobs
    {where_sql}
"""

_STATUSES = (
    "pending",
    "PENDING",
    "queued",
    "in_progress",
    "completed",
    "cancelled",
    "failed",
    "Failed",
    "max_iterations",
    "retryable_interrupted_step",
    "triage_needed",
    "awaiting_approval",
)
_MISSING = object()
_QUEUE_DELIVERY = (
    _MISSING,  # meta has no queue_delivery key
    None,  # meta is SQL NULL
    {},
    {"state": "queued"},
    {"state": "retrying_delivery"},
    {"state": "retrying_delivery", "delivery_succeeded": True},
    {"state": "dead_lettered"},
    {"state": "dead_lettered", "delivery_succeeded": True},
    {"state": "discarded", "delivery_succeeded": True},
    {"state": "delivery_succeeded", "delivery_succeeded": True},
    {"state": "delivery_succeeded", "delivery_succeeded": False},
    {"state": "delivery_succeeded", "delivery_succeeded": "true"},
    {"delivery_succeeded": True},
    {"state": None, "delivery_succeeded": True},
)


class _Logger:
    """The two members load_queue_delivery_counts uses from a platform logger."""

    def __init__(self, conn, *, deleted_at: bool = True, acknowledged_at: bool = True) -> None:
        self.conn = conn
        self._columns = {"deleted_at": deleted_at, "acknowledged_at": acknowledged_at}

    def _column_exists(self, table: str, column: str) -> bool:
        assert table == "jobs"
        return self._columns.get(column, True)


def _meta(queue_delivery) -> str | None:
    if queue_delivery is None:
        return None
    meta: dict = {"run_title": "fixture", "workflow_resume": ["x" * 64] * 8}
    if queue_delivery is not _MISSING:
        meta["queue_delivery"] = queue_delivery
    return json.dumps(meta)


def _insert_matrix(conn, project_id) -> int:
    rows = list(itertools.product(_STATUSES, _QUEUE_DELIVERY, (False, True), (False, True)))
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO jobs (project_id, task_id, status, meta, acknowledged_at, deleted_at)
            VALUES (%s, %s, %s, %s::jsonb, CASE WHEN %s THEN now() END, CASE WHEN %s THEN now() END)
            """,
            [
                (project_id, uuid.uuid4().hex, status, _meta(qd), acknowledged, deleted)
                for status, qd, acknowledged, deleted in rows
            ],
        )
    return len(rows)


def _meta_counts(conn, *, project_id=None, deleted_at=True, acknowledged_at=True) -> dict:
    where, params = [], []
    if project_id is not None:
        where.append("project_id = %s")
        params.append(project_id)
    if deleted_at:
        where.append("deleted_at IS NULL")
    statement = _META_COUNTS_SQL.format(
        acknowledged_filter="AND acknowledged_at IS NULL" if acknowledged_at else "",
        where_sql=f"WHERE {' AND '.join(where)}" if where else "",
    )
    row = conn.execute(statement, tuple(params)).fetchone()
    return dict(zip(COUNT_KEYS, row, strict=True))


@pytest.mark.parametrize(
    ("deleted_at", "acknowledged_at"),
    [(True, True), (True, False), (False, True), (False, False)],
)
def test_counts_equal_the_meta_based_query(audit_db, deleted_at, acknowledged_at) -> None:
    _store, conn, _workflow_id, project_id = audit_db
    assert _insert_matrix(conn, project_id) > 600
    logger = _Logger(conn, deleted_at=deleted_at, acknowledged_at=acknowledged_at)
    columns = {"deleted_at": deleted_at, "acknowledged_at": acknowledged_at}

    project_counts = load_queue_delivery_counts(logger, project_id=str(project_id))
    expected_project = _meta_counts(conn, project_id=project_id, **columns)
    assert project_counts == expected_project
    # The matrix reaches every count, so equality is not 0 == 0.
    assert all(project_counts[key] > 0 for key in COUNT_KEYS), project_counts

    assert load_queue_delivery_counts(logger) == _meta_counts(conn, **columns)


def test_columns_follow_meta_writes(audit_db) -> None:
    _store, conn, _workflow_id, project_id = audit_db
    job_id = conn.execute(
        "INSERT INTO jobs (project_id, task_id, status, meta) VALUES (%s, %s, 'pending', %s::jsonb)"
        " RETURNING id",
        (project_id, uuid.uuid4().hex, _meta({"state": "retrying_delivery"})),
    ).fetchone()[0]
    logger = _Logger(conn)

    assert load_queue_delivery_counts(logger, project_id=str(project_id)) == {
        "queued_pending_jobs": 0,
        "retrying_delivery_jobs": 1,
        "dead_lettered_jobs": 0,
        "post_claim_execution_failed_jobs": 0,
    }

    conn.execute(
        """
        UPDATE jobs
           SET status = 'failed',
               meta = jsonb_set(meta, '{queue_delivery}',
                                '{"state": "delivery_succeeded", "delivery_succeeded": true}')
         WHERE id = %s
        """,
        (job_id,),
    )
    assert load_queue_delivery_counts(logger, project_id=str(project_id)) == {
        "queued_pending_jobs": 0,
        "retrying_delivery_jobs": 0,
        "dead_lettered_jobs": 0,
        "post_claim_execution_failed_jobs": 1,
    }

    conn.execute("UPDATE jobs SET acknowledged_at = now() WHERE id = %s", (job_id,))
    assert load_queue_delivery_counts(logger, project_id=str(project_id)) == dict.fromkeys(
        COUNT_KEYS, 0
    )


class _CapturingConn:
    """Runs the counts query and keeps its text and parameters for EXPLAIN."""

    def __init__(self, conn) -> None:
        self._conn = conn
        self.statements: list[tuple[str, tuple]] = []

    def cursor(self):
        outer = self

        class _Cursor:
            def __enter__(self):
                self._cur = outer._conn.cursor().__enter__()
                return self

            def __exit__(self, *exc):
                return self._cur.__exit__(*exc)

            def execute(self, statement, params=()):
                outer.statements.append((statement.as_string(outer._conn), tuple(params)))
                return self._cur.execute(statement, params)

            def fetchone(self):
                return self._cur.fetchone()

        return _Cursor()


@pytest.mark.parametrize("scoped_to_project", [True, False])
def test_plan_uses_the_partial_index_and_never_reads_meta(audit_db, scoped_to_project) -> None:
    _store, conn, _workflow_id, project_id = audit_db
    _insert_matrix(conn, project_id)
    conn.execute("ANALYZE jobs")
    capturing = _CapturingConn(conn)
    load_queue_delivery_counts(
        _Logger(capturing),
        project_id=str(project_id) if scoped_to_project else None,
    )
    [(statement, params)] = capturing.statements

    with conn.transaction():
        # With sequential scans priced out, an index scan proves that the row filter
        # implies the index predicate; a drifted filter would fall back to a seq scan.
        conn.execute("SET LOCAL enable_seqscan = off")
        plan = "\n".join(
            str(row[0]) for row in conn.execute(f"EXPLAIN (VERBOSE, COSTS OFF) {statement}", params)
        )

    assert INDEX in plan, plan
    # No filter, condition or aggregate evaluates a meta path. A plain index scan
    # may still list meta in its physical Output; that passes the stored tuple
    # through without decompressing it, so only `meta -> ...` counts as a read.
    assert not re.search(r"\bmeta\s*->", plan), plan


def test_migration_adds_the_columns_and_index_idempotently(audit_db) -> None:
    _store, conn, _workflow_id, _project_id = audit_db
    path = ROOT / "db" / "migrations" / MIGRATION
    migration_sql = path.read_text(encoding="utf-8")
    assert migration_runner.parse_transactional(migration_sql)
    assert migration_runner.find_explicit_transaction_control(migration_sql) == []
    ledger = json.loads((ROOT / "db" / "released_migrations.json").read_text(encoding="utf-8"))
    assert ledger["migrations"][MIGRATION] == migration_runner.migration_checksum(migration_sql)

    def definitions() -> dict[str, str]:
        found = {
            str(name): str(expression)
            for name, expression in conn.execute(
                """
                SELECT a.attname, pg_get_expr(d.adbin, d.adrelid)
                  FROM pg_attribute a
                  JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
                 WHERE a.attrelid = 'public.jobs'::regclass
                   AND a.attgenerated = 's'
                   AND a.attname IN ('meta_queue_delivery_state', 'meta_queue_delivery_succeeded')
                """
            )
        }
        index = conn.execute(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = 'public' AND indexname = %s",
            (INDEX,),
        ).fetchone()
        if index:
            found[INDEX] = str(index[0])
        return found

    fresh = definitions()
    assert set(fresh) == {"meta_queue_delivery_state", "meta_queue_delivery_succeeded", INDEX}

    with conn.transaction():
        # An installation upgraded from a release without the objects; rolled back.
        conn.execute("SELECT set_config('lock_timeout', '5s', true)")
        conn.execute(
            "ALTER TABLE public.jobs DROP COLUMN meta_queue_delivery_state,"
            " DROP COLUMN meta_queue_delivery_succeeded"
        )
        assert definitions() == {}
        conn.execute(migration_sql)
        conn.execute(migration_sql)
        assert definitions() == fresh
        raise psycopg.Rollback

    assert definitions() == fresh
