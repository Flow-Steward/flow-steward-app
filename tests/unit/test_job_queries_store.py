from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.application.management import JobQueryService
from core.application.management.errors import ServiceValidationError
from core.application.management.scope import ScopeContext
from core.infrastructure.db import job_queries_store


class _Cursor:
    def __init__(self, conn: _Conn) -> None:
        self._conn = conn
        self.rowcount = 1

    def __enter__(self) -> _Cursor:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def execute(self, sql: Any, params: Any = None) -> None:
        if self._conn.raise_on_execute:
            raise RuntimeError("boom")
        self._conn.calls.append((str(sql), params))
        if self._conn.rowcount_results:
            self.rowcount = int(self._conn.rowcount_results.pop(0))

    def fetchone(self):
        if self._conn.fetchone_results:
            return self._conn.fetchone_results.pop(0)
        return None

    def fetchall(self):
        if self._conn.fetchall_results:
            return self._conn.fetchall_results.pop(0)
        return []


class _Conn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.fetchone_results: list[Any] = []
        self.fetchall_results: list[Any] = []
        self.rowcount_results: list[int] = []
        self.raise_on_execute = False
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, *args, **kwargs) -> _Cursor:
        return _Cursor(self)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


def test_get_jobs_respects_deleted_filter_and_pagination_bounds() -> None:
    conn = _Conn()
    conn.fetchall_results = [[{"id": 11}]]

    rows = job_queries_store.get_jobs(
        conn,
        column_exists=lambda table, column: table == "jobs" and column == "deleted_at",
        project_id=7,
        limit=25,
        offset=-9,
        include_trashed=False,
    )

    assert rows == [{"id": 11}]
    sql, params = conn.calls[0]
    assert "FROM jobs WHERE project_id = %s AND deleted_at IS NULL" in sql
    assert params == (7, 25, 0)


def test_count_jobs_omits_deleted_filter_when_trashed_included() -> None:
    conn = _Conn()
    conn.fetchone_results = [(9,)]

    count = job_queries_store.count_jobs(
        conn,
        column_exists=lambda _table, _column: True,
        project_id=5,
        include_trashed=True,
    )

    assert count == 9
    sql, params = conn.calls[0]
    assert "deleted_at IS NULL" not in sql
    assert "WHERE project_id = %s" in sql
    assert params == (5,)


def test_list_jobs_for_attention_builds_acknowledged_filters_and_bounds() -> None:
    conn = _Conn()
    conn.fetchall_results = [[{"id": 23}]]

    rows = job_queries_store.list_jobs_for_attention(
        conn,
        column_exists=lambda _table, _column: True,
        project_ids=[3, 1, 3],
        status="acknowledged",
        account_id="acc_default",
        finished_after="2026-03-30T00:00:00Z",
        finished_before=datetime(2026, 3, 31, 12, 0, 0),
        limit=5000,
        offset=-5,
        include_trashed=False,
    )

    assert rows == [{"id": 23}]
    sql, params = conn.calls[0]
    assert "j.deleted_at IS NULL" in sql
    assert "p.deleted_at IS NULL" in sql
    assert "p.account_id = %s" in sql
    assert "LEFT JOIN registry_workflows rw ON rw.workflow_id = j.selected_workflow" in sql
    assert "rw.display_name AS selected_workflow_display_name" in sql
    assert "j.meta ->> 'task_summary_key' AS task_summary_key" in sql
    assert "j.meta -> 'task_summary_params' AS task_summary_params" in sql
    assert "j.project_id = ANY(%s)" in sql
    assert "j.finished_at >= %s" in sql
    assert "j.finished_at < %s" in sql
    assert "j.acknowledged_at IS NOT NULL" in sql
    assert "LOWER(COALESCE(j.status, '')) IN ('failed', 'max_iterations', 'triage_needed')" in sql

    assert params[0] == "acc_default"
    assert params[1] == ["1", "3"]
    assert isinstance(params[2], datetime)
    assert params[2].tzinfo == UTC
    assert isinstance(params[3], datetime)
    assert params[3].tzinfo == UTC
    assert params[-2] == 2000
    assert params[-1] == 0


def test_count_jobs_for_attention_builds_status_equality_filter() -> None:
    conn = _Conn()
    conn.fetchone_results = [(4,)]

    count = job_queries_store.count_jobs_for_attention(
        conn,
        column_exists=lambda _table, _column: True,
        project_id=11,
        status="failed",
        include_trashed=True,
    )

    assert count == 4
    sql, params = conn.calls[0]
    assert "JOIN projects p ON p.id = j.project_id" in sql
    assert "j.deleted_at IS NULL" not in sql
    assert "LOWER(COALESCE(j.status, '')) = ANY(%s)" in sql
    assert params == ("11", ["failed"])


def test_attention_status_filter_matches_any_of_several_statuses() -> None:
    conn = _Conn()
    conn.fetchone_results = [(7,)]

    job_queries_store.count_jobs_for_attention(
        conn,
        column_exists=lambda _table, _column: True,
        project_id=11,
        status=("Failed", "stuck", "acknowledged", "failed"),
    )

    sql, params = conn.calls[0]
    assert (
        "(LOWER(COALESCE(j.status, '')) = ANY(%s) OR "
        "(LOWER(COALESCE(j.status, '')) IN ('failed', 'max_iterations', 'triage_needed') "
        "AND j.acknowledged_at IS NOT NULL))"
    ) in sql
    assert params == ("11", ["failed", "stuck"])


def test_hide_acknowledged_leaves_triaged_runs_out_of_rows_and_total() -> None:
    conn = _Conn()
    conn.fetchone_results = [(2,)]

    job_queries_store.list_jobs_for_attention(
        conn,
        column_exists=lambda _table, _column: True,
        status=("failed", "stuck"),
        hide_acknowledged=True,
    )
    job_queries_store.count_jobs_for_attention(
        conn,
        column_exists=lambda _table, _column: True,
        status=("failed", "stuck"),
        hide_acknowledged=True,
    )

    for sql, _params in conn.calls:
        assert "j.acknowledged_at IS NULL" in sql
    # Off by default: acknowledged runs stay listed.
    conn.calls.clear()
    job_queries_store.count_jobs_for_attention(
        conn, column_exists=lambda _table, _column: True, status="failed"
    )
    assert "j.acknowledged_at IS NULL" not in conn.calls[0][0]


def test_attention_queries_apply_workflow_and_text_search_to_rows_and_total() -> None:
    conn = _Conn()
    conn.fetchall_results = [[]]
    conn.fetchone_results = [(0,)]

    job_queries_store.list_jobs_for_attention(
        conn,
        column_exists=lambda _table, _column: True,
        workflow_id="inventory-import",
        search="supplier feed",
        limit=25,
    )
    job_queries_store.count_jobs_for_attention(
        conn,
        column_exists=lambda _table, _column: True,
        workflow_id="inventory-import",
        search="supplier feed",
    )

    list_sql, list_params = conn.calls[0]
    count_sql, count_params = conn.calls[1]
    for sql in (list_sql, count_sql):
        assert "LEFT JOIN registry_workflows rw ON rw.workflow_id = j.selected_workflow" in sql
        assert "j.selected_workflow = %s" in sql
        assert "COALESCE(j.task_summary, '') ILIKE %s" in sql
        assert "COALESCE(rw.display_name, '') ILIKE %s" in sql
    assert list_params[-2:] == (25, 0)
    assert list_params[:-2] == count_params
    assert count_params[0] == "inventory-import"
    assert all(param == "%supplier feed%" for param in count_params[1:])


def test_acknowledge_job_commits_on_success() -> None:
    conn = _Conn()
    conn.rowcount_results = [1]

    ok = job_queries_store.acknowledge_job(conn, job_id=42, username="alice")

    assert ok is True
    assert conn.commits == 1
    assert conn.rollbacks == 0
    sql, params = conn.calls[0]
    assert "UPDATE jobs SET acknowledged_at = NOW(), acknowledged_by = %s" in sql
    assert params == ("alice", "42")


def test_unacknowledge_job_rolls_back_on_failure() -> None:
    conn = _Conn()
    conn.raise_on_execute = True

    ok = job_queries_store.unacknowledge_job(conn, job_id=42)

    assert ok is False
    assert conn.commits == 0
    assert conn.rollbacks == 1


def test_scoped_job_rows_and_count_use_identical_parameterized_predicates():
    from core.application.management.scope import ScopeContext
    from core.infrastructure.db.platform_stores import PlatformJobStore

    scope = ScopeContext(
        account_id="account",
        tenant_id="tenant",
        allowed_project_ids=frozenset({"p"}),
        allowed_workspace_ids=frozenset({"w"}),
        allowed_workflow_ids=frozenset({"release"}),
    )
    conn = _Conn()
    conn.fetchone_results = [(0,)]
    store = PlatformJobStore.__new__(PlatformJobStore)
    store.conn = conn
    store._column_exists = lambda *_: True
    store.list_jobs_for_attention(scope=scope, workflow_id="release")
    store.count_jobs_for_attention(scope=scope, workflow_id="release")
    rows_sql, rows_params = conn.calls[0]
    count_sql, count_params = conn.calls[1]
    assert rows_params[:-2] == count_params
    for predicate in (
        "p.tenant_id = %s",
        "p.account_id = %s",
        "j.project_id = ANY(%s)",
        "j.selected_workflow = ANY(%s)",
        "p.workspace_id = ANY(%s)",
    ):
        assert predicate in rows_sql
        assert predicate in count_sql
    assert ["release"] in count_params


def test_workflow_test_history_source_is_bound_in_both_scoped_queries_before_pagination():
    conn = _Conn()
    conn.fetchall_results = [[{"id": "run", "task_source": "workflow_test_run", "duration_ms": 0}]]
    conn.fetchone_results = [(12,)]
    scope_conditions = (
        [
            "p.account_id = %s",
            "p.tenant_id = %s",
            "j.account_id = p.account_id",
            "j.tenant_id = p.tenant_id",
            "j.workspace_id = p.workspace_id",
            "p.workspace_id = %s",
        ],
        ["account", "tenant", "workspace"],
    )
    filters = {
        "column_exists": lambda _t, _c: True,
        "project_id": "project",
        "workflow_id": "workflow",
        "task_source": "workflow_test_run",
        "scope_conditions": scope_conditions,
    }
    rows = job_queries_store.list_jobs_for_attention(conn, **filters, limit=8, offset=8)
    total = job_queries_store.count_jobs_for_attention(conn, **filters)
    assert rows == [{"id": "run", "task_source": "workflow_test_run", "duration_ms": 0}]
    assert total == 12
    rows_sql, rows_params = conn.calls[0]
    count_sql, count_params = conn.calls[1]
    for predicate in [
        *scope_conditions[0],
        "j.project_id = %s",
        "j.selected_workflow = %s",
        "j.task_source = %s",
    ]:
        assert predicate in rows_sql
        assert predicate in count_sql
    assert "j.task_source" in rows_sql.split("FROM jobs")[0]
    assert "j.duration_ms" in rows_sql.split("FROM jobs")[0]
    assert "ORDER BY COALESCE(j.started_at, j.queued_at) DESC NULLS LAST, j.id DESC" in rows_sql
    assert rows_params[-2:] == (8, 8)
    assert tuple(rows_params[:-2]) == tuple(count_params)
    assert "workflow_test_run" in count_params
    assert "workflow_test_run" not in rows_sql.split("FROM jobs j", 1)[1]


def test_attention_list_joins_the_hook_owner_so_a_hook_run_can_be_labelled() -> None:
    conn = _Conn()
    conn.fetchall_results = [[]]

    job_queries_store.list_jobs_for_attention(
        conn,
        column_exists=lambda _table, _column: True,
        account_id="acc_default",
    )

    sql = conn.calls[0][0]
    assert "COALESCE(rw.settings ? 'hook_storage', false) AS hook_storage" in sql
    assert "aw.display_name AS hook_author_workflow_display_name" in sql
    assert "rw.settings -> 'hook_storage' ->> 'author_workflow_id'" in sql


def _service(store: Any) -> JobQueryService:
    return JobQueryService(
        get_logger=lambda: store,
        serialize_attention_job_row=lambda row: row,
        serialize_awaiting_approval_job_row=lambda row: row,
        job_attention_group=lambda status, acknowledged_at=None: "failed",
        build_runtime_payload_for_api=AsyncMock(return_value={}),
    )


@pytest.mark.parametrize("restricted", [False, True])
def test_job_dates_use_local_whole_days_for_rows_and_count(restricted: bool) -> None:
    store = MagicMock()
    store.list_jobs_for_attention.return_value = []
    store.count_jobs_for_attention.return_value = 0
    _service(store).list_jobs(
        from_date="2026-03-29",
        to_date="2026-03-29",
        workflow_id="wf",
        status="failed",
        scope=ScopeContext(
            account_id="account",
            user_timezone="Europe/Vilnius",
            allowed_project_ids=frozenset({"one"}) if restricted else frozenset(),
        ),
    )
    for method in (store.list_jobs_for_attention, store.count_jobs_for_attention):
        kwargs = method.call_args.kwargs
        assert kwargs["started_after"] == datetime(2026, 3, 28, 22, tzinfo=UTC)
        assert kwargs["started_before"] == datetime(2026, 3, 29, 21, tzinfo=UTC)
        assert kwargs["workflow_id"] == "wf"
        assert kwargs["status"] == ("failed", "max_iterations", "triage_needed")


@pytest.mark.parametrize(
    "from_date,to_date",
    [
        ("2026-03-10", "2026-03-05"),
        ("2026-02-30", ""),
        ("garbage", ""),
        ("20260301", "2026-03-02"),
        ("", "2026-13-01"),
        ("2026-03-01", "9999-12-31"),
    ],
)
def test_job_dates_reject_invalid_or_reversed_ranges(from_date: str, to_date: str) -> None:
    store = MagicMock()
    with pytest.raises(ServiceValidationError):
        _service(store).list_jobs(from_date=from_date, to_date=to_date)
    store.list_jobs_for_attention.assert_not_called()


@pytest.mark.parametrize("method", ["list_jobs_for_attention", "count_jobs_for_attention"])
def test_job_date_sql_uses_start_with_queued_fallback_and_exclusive_end(method: str) -> None:
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.fetchone.return_value = (0,)
    start = datetime(2026, 3, 5, tzinfo=UTC)
    end = datetime(2026, 3, 11, tzinfo=UTC)
    getattr(job_queries_store, method)(
        conn,
        column_exists=lambda *_: True,
        started_after=start,
        started_before=end,
        workflow_id="wf",
        status="failed",
    )
    sql, params = conn.cursor.return_value.__enter__.return_value.execute.call_args.args
    assert "COALESCE(j.started_at, j.queued_at) >= %s" in sql
    assert "COALESCE(j.started_at, j.queued_at) < %s" in sql
    assert "j.deleted_at IS NULL" in sql
    assert start in params and end in params


def test_job_dates_reject_utc_underflow_in_positive_offset_timezone() -> None:
    store = MagicMock()
    with pytest.raises(ServiceValidationError):
        _service(store).list_jobs(
            from_date="0001-01-01",
            to_date="0001-01-01",
            scope=ScopeContext(account_id="account", user_timezone="Europe/Vilnius"),
        )
    store.list_jobs_for_attention.assert_not_called()


def test_get_workflow_stats_reads_run_metrics_without_monetary_queries() -> None:
    conn = _Conn()
    conn.fetchone_results = [
        {
            "total_runs": 4,
            "completed_count": 2,
            "failed_count": 1,
            "active_count": 1,
            "cancelled_count": 0,
            "avg_duration_seconds": 12.5,
        }
    ]

    stats = job_queries_store.get_workflow_stats(
        conn,
        column_exists=lambda _table, _column: False,
        workflow_id="workflow-1",
    )

    assert stats["total_runs"] == 4
    assert stats["success_rate"] == 2 / 3
    assert stats["avg_duration_seconds"] == 12.5
    assert "total_cost_usd" not in stats
    assert "avg_cost_per_run_usd" not in stats
    assert "jobs_with_cost" not in stats
    assert len(conn.calls) == 1
    assert "platform_action_log" not in conn.calls[0][0]


def test_grouped_status_counts_have_the_same_scope_as_the_job_list(audit_db) -> None:
    from core.application.jobs.query_scope import job_scope_conditions

    _, conn, _, project_id = audit_db
    account_id, tenant_id, workspace_id = conn.execute(
        "SELECT account_id, tenant_id, workspace_id FROM projects WHERE id = %s", (project_id,)
    ).fetchone()
    statuses = ("in_progress", "awaiting_event")
    scope = ScopeContext(
        account_id=str(account_id),
        tenant_id=str(tenant_id),
        allowed_workspace_ids=frozenset({str(workspace_id)}),
        allowed_project_ids=frozenset({str(project_id)}),
        allowed_workflow_ids=frozenset({"visible"}),
    )

    with conn.transaction(force_rollback=True):
        other_project = conn.execute(
            "INSERT INTO projects (name) VALUES ('Hidden project') RETURNING id"
        ).fetchone()[0]
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO jobs (account_id, tenant_id, workspace_id, project_id,
                                  task_id, status, selected_workflow, deleted_at)
                VALUES (%s, %s, %s, %s, 'counter fixture', %s, %s,
                        CASE WHEN %s THEN now() END)
                """,
                [
                    (
                        account_id,
                        tenant_id,
                        workspace_id,
                        selected_project,
                        status,
                        workflow,
                        deleted,
                    )
                    for selected_project, status, workflow, deleted in (
                        (project_id, "in_progress", "visible", False),
                        (project_id, "awaiting_event", "visible", False),
                        (project_id, "awaiting_event", "visible", True),
                        (project_id, "in_progress", "hidden", False),
                        (other_project, "in_progress", "visible", False),
                    )
                ],
            )
        kwargs = {
            "column_exists": lambda _table, _column: True,
            "scope_conditions": job_scope_conditions(scope),
            "account_id": scope.account_id,
        }
        counts = job_queries_store.count_jobs_by_status(conn, status=statuses, **kwargs)
        listed_totals = {
            status: job_queries_store.count_jobs_for_attention(conn, status=status, **kwargs)
            for status in statuses
        }

    assert counts == listed_totals == {"in_progress": 1, "awaiting_event": 1}
