"""Admission counts accepted launches across projects in one account."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest

from core.application.jobs.job_submission_repository import JobSubmissionRepository
from core.application.jobs.workflow_launch_admission import WorkflowLaunchLimitedError
from core.infrastructure.db import psycopg_runtime

pytestmark = pytest.mark.integration


def test_launch_admission_serializes_accounts_and_retains_rate_after_deletion(disposable_db):
    account_a, account_b = (str(uuid4()) for _ in range(2))
    project_a, sibling_a, project_b = (str(uuid4()) for _ in range(3))
    workspace_a, workspace_b = (str(uuid4()) for _ in range(2))
    with psycopg.connect(disposable_db.dsn) as conn:
        for account, workspace in ((account_a, workspace_a), (account_b, workspace_b)):
            conn.execute(
                "INSERT INTO accounts (id, account_key, display_name) VALUES (%s, %s, %s)",
                (account, account, account),
            )
            conn.execute(
                "INSERT INTO workspaces (id, account_id, workspace_key, display_name)"
                " VALUES (%s, %s, %s, %s)",
                (workspace, account, workspace, workspace),
            )
        for project, account, workspace in (
            (project_a, account_a, workspace_a),
            (sibling_a, account_a, workspace_a),
            (project_b, account_b, workspace_b),
        ):
            conn.execute(
                "INSERT INTO projects (id, name, account_id, workspace_id) VALUES (%s, %s, %s, %s)",
                (project, project, account, workspace),
            )

    limits = {"pending_runs": 1, "launches_per_minute": 1}
    barrier = threading.Barrier(2)

    def submit(project, *, simultaneous=False, source="manual_ui"):
        try:
            with closing(psycopg_runtime.connect(disposable_db.dsn)) as conn:
                conn.autocommit = False
                if simultaneous:
                    barrier.wait(timeout=10)
                job_id = JobSubmissionRepository(
                    SimpleNamespace(_column_exists=lambda _table, column: column != "complexity"),
                    conn,
                ).create(
                    encrypted_envelope="synthetic",
                    outbox_status="preparing",
                    preparation_owner_token=uuid4().hex,
                    account_launch_limit=lambda _account, key: limits[key],
                    project_id=project,
                    task_id=uuid4().hex,
                    task_source=source,
                    status="pending",
                )
                conn.commit()
            return job_id, None
        except WorkflowLaunchLimitedError as exc:
            return None, exc.payload["code"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        contenders = [
            pool.submit(submit, project, simultaneous=True, source="step_test_run")
            for project in (project_a, sibling_a)
        ]
        results = [contender.result(timeout=15) for contender in contenders]
    [(winner, _)] = [(job, code) for job, code in results if job]
    assert [code for _, code in results if code] == ["tenant_queue_full"]
    assert submit(project_b)[0]
    assert submit(project_a, source="invoke_workflow")[0]

    with psycopg.connect(disposable_db.dsn) as conn:
        conn.execute("DELETE FROM jobs WHERE id = %s", (winner,))

    assert submit(sibling_a) == (None, "tenant_launch_rate_limited")

    with psycopg.connect(disposable_db.dsn) as conn:
        conn.execute(
            "UPDATE workflow_launch_admissions SET accepted_at = now() - INTERVAL '61 seconds'"
            " WHERE job_id = %s",
            (winner,),
        )

    assert submit(sibling_a)[0]
