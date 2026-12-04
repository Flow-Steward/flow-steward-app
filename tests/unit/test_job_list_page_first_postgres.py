"""The jobs list reads ``jobs.meta`` only for the page it returns (PostgreSQL).

``jobs.meta`` can hold megabytes per run (resumable workflow state). The list
used to sort after extracting its display fields from ``meta``, so every call
read the ``meta`` of every listed job; the control watchdog called it every
pass for the 500 newest jobs of any status.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from core.infrastructure.db import job_queries_store
from core.infrastructure.runtime.control import scans
from tests.unit.test_workflow_definition_snapshot_repository import _RealDictConnection


class _RecordingConnection(_RealDictConnection):
    """Keeps the statements the store sends, so their plans can be inspected."""

    def __init__(self, conn) -> None:
        super().__init__(conn)
        self.statements: list[tuple[str, tuple[Any, ...]]] = []

    def cursor(self, cursor_factory=None, **kwargs):
        return _RecordingCursor(super().cursor(cursor_factory, **kwargs), self.statements)


class _RecordingCursor:
    def __init__(self, cursor, statements: list[tuple[str, tuple[Any, ...]]]) -> None:
        self._cursor = cursor
        self._statements = statements

    def __enter__(self):
        self._cursor.__enter__()
        return self

    def __exit__(self, *exc_info):
        return self._cursor.__exit__(*exc_info)

    def execute(self, sql, params=None, **kwargs):
        self._statements.append((sql, tuple(params or ())))
        return self._cursor.execute(sql, params, **kwargs)

    def __getattr__(self, name: str):
        return getattr(self._cursor, name)


def _insert_jobs(conn, project_id, rows: list[dict[str, Any]]) -> list[str]:
    ids: list[str] = []
    for row in rows:
        ids.append(
            str(
                conn.execute(
                    """
                    INSERT INTO jobs (
                        project_id, task_id, status, started_at, finished_at, deleted_at, meta
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                    RETURNING id
                    """,
                    (
                        project_id,
                        uuid.uuid4().hex,
                        row.get("status", "completed"),
                        row["started_at"],
                        row.get("finished_at"),
                        row.get("deleted_at"),
                        json.dumps(row.get("meta") or {}),
                    ),
                ).fetchone()[0]
            )
        )
    return ids


def _plan_nodes(node: dict[str, Any]):
    yield node
    for child in node.get("Plans") or ():
        yield from _plan_nodes(child)


def test_list_extracts_meta_fields_only_after_the_page_is_chosen(audit_db) -> None:
    _store, conn, _workflow_id, project_id = audit_db
    now = datetime.now(UTC)
    _insert_jobs(
        conn,
        project_id,
        [
            {"started_at": now - timedelta(minutes=i), "meta": {"run_title": f"Run {i}"}}
            for i in range(3)
        ],
    )
    recording = _RecordingConnection(conn)

    job_queries_store.list_jobs_for_attention(
        recording, column_exists=lambda _t, _c: True, project_id=project_id, limit=2
    )

    sql, params = recording.statements[-1]
    (explained,) = conn.execute(f"EXPLAIN (VERBOSE, FORMAT JSON) {sql}", params).fetchone()
    plan = (explained if isinstance(explained, list) else json.loads(explained))[0]["Plan"]
    limits = [node for node in _plan_nodes(plan) if node["Node Type"] == "Limit"]
    assert limits, "the page must be limited inside the query"
    # A scan may pass the whole row (a bare ``meta`` pointer, not read); extracting
    # a field from ``meta`` below the Limit would read it for every listed job.
    for limit in limits:
        for node in _plan_nodes(limit):
            outputs = " ".join(node.get("Output") or ())
            assert not re.search(r"\bmeta\s*->", outputs), (node["Node Type"], outputs)


def test_page_first_list_keeps_order_offset_trash_and_meta_fields(audit_db) -> None:
    _store, conn, _workflow_id, project_id = audit_db
    now = datetime.now(UTC)
    newest, trashed, second, third, oldest = _insert_jobs(
        conn,
        project_id,
        [
            {"started_at": now - timedelta(minutes=1), "meta": {"run_title": "newest"}},
            {"started_at": now - timedelta(minutes=2), "deleted_at": now},
            {
                "started_at": now - timedelta(minutes=3),
                "meta": {
                    "run_title": "second",
                    "task_summary_key": "runs.summary",
                    "task_summary_params": {"n": 2},
                    "composite_action": {"action_id": "a"},
                },
            },
            {"started_at": now - timedelta(minutes=4), "meta": {"run_title": "third"}},
            {"started_at": now - timedelta(minutes=5)},
        ],
    )
    adapter = _RealDictConnection(conn)

    rows = job_queries_store.list_jobs_for_attention(
        adapter, column_exists=lambda _t, _c: True, project_id=project_id, limit=2, offset=1
    )

    assert [str(row["id"]) for row in rows] == [second, third]
    assert rows[0]["run_title"] == "second"
    assert rows[0]["task_summary_key"] == "runs.summary"
    assert rows[0]["task_summary_params"] == {"n": 2}
    assert rows[0]["composite_action"] == {"action_id": "a"}
    every = job_queries_store.list_jobs_for_attention(
        adapter, column_exists=lambda _t, _c: True, project_id=project_id
    )
    assert [str(row["id"]) for row in every] == [newest, second, third, oldest]
    assert trashed not in {str(row["id"]) for row in every}


def test_watchdog_recovery_sees_a_marked_job_older_than_the_page(audit_db) -> None:
    _store, conn, _workflow_id, project_id = audit_db
    now = datetime.now(UTC)
    (stuck,) = _insert_jobs(
        conn, project_id, [{"status": "stuck", "started_at": now - timedelta(days=2)}]
    )
    newer = _insert_jobs(
        conn,
        project_id,
        [
            {
                "status": "completed",
                "started_at": now - timedelta(minutes=i),
                "finished_at": now - timedelta(minutes=i),
            }
            for i in range(60)
        ],
    )

    class _Store:
        list_jobs_for_attention = partial(
            job_queries_store.list_jobs_for_attention,
            _RealDictConnection(conn),
            column_exists=lambda _t, _c: True,
            project_id=project_id,
        )

    candidates = scans._list_watchdog_recovery_candidates(_Store(), limit=50)

    assert [str(row["id"]) for row in candidates] == [stuck]
    assert not set(newer) & {str(row["id"]) for row in candidates}
