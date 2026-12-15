"""Admission counts accepted launches across projects in one account."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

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

    def submit(project, *, simultaneous=False, source="manual_ui", meta=None):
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
                    meta=meta,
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
    assert submit(project_a, source="invoke_workflow", meta={"rerun_from_job_id": str(winner)}) == (
        None,
        "tenant_queue_full",
    )

    with psycopg.connect(disposable_db.dsn) as conn:
        conn.execute("DELETE FROM jobs WHERE id = %s", (winner,))

    assert submit(sibling_a) == (None, "tenant_launch_rate_limited")

    with psycopg.connect(disposable_db.dsn) as conn:
        conn.execute(
            "UPDATE workflow_launch_admissions SET accepted_at = now() - INTERVAL '61 seconds'"
            " WHERE job_id = %s",
            (winner,),
        )

    restarted_job, _ = submit(
        sibling_a, source="invoke_workflow", meta={"rerun_from_job_id": str(winner)}
    )
    assert restarted_job
    assert submit(project_a) == (None, "tenant_queue_full")

    retry_snapshot = {"agent_id": "operator", "step_id": "review"}

    def reset_to_interrupted():
        with psycopg.connect(disposable_db.dsn) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'failed', meta = %s WHERE id = %s",
                (Jsonb({"retryable_interrupted_step": retry_snapshot}), restarted_job),
            )
            conn.execute(
                "UPDATE job_dispatch_outbox SET status = 'published' WHERE job_id = %s",
                (restarted_job,),
            )

    def retry_step():
        with closing(psycopg_runtime.connect(disposable_db.dsn)) as conn:
            conn.autocommit = False
            JobSubmissionRepository(SimpleNamespace(), conn).queue_interrupted_step_retry(
                job_id=str(restarted_job),
                project_id=sibling_a,
                expected_status="failed",
                original_snapshot=retry_snapshot,
                queue_name=f"platform.project.{sibling_a}",
                meta_patch={"last_retry_step_request": {"manual": True}},
                encrypted_envelope="synthetic-retry",
                account_launch_limit=lambda _account, key: limits[key],
            )
            conn.commit()

    reset_to_interrupted()
    with pytest.raises(WorkflowLaunchLimitedError) as rejected:
        retry_step()
    assert rejected.value.payload["code"] == "tenant_launch_rate_limited"
    with psycopg.connect(disposable_db.dsn) as conn:
        assert conn.execute(
            "SELECT status, meta -> 'retryable_interrupted_step' FROM jobs WHERE id = %s",
            (restarted_job,),
        ).fetchone() == ("failed", retry_snapshot)

    limits["launches_per_minute"] = 3
    retry_step()
    assert submit(project_a) == (None, "tenant_queue_full")
    reset_to_interrupted()
    retry_step()
    with psycopg.connect(disposable_db.dsn) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM workflow_launch_admissions WHERE job_id = %s",
            (restarted_job,),
        ).fetchone() == (3,)
        assert conn.execute(
            "SELECT status, encrypted_envelope FROM job_dispatch_outbox WHERE job_id = %s",
            (restarted_job,),
        ).fetchone() == ("pending", "synthetic-retry")
