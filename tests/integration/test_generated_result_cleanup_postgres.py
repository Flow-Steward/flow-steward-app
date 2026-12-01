"""Confirm exact generated-result cleanup and durable accounting on PostgreSQL."""

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.extensions.artifact_storage import LocalFilesystemStorageAdapter
from core.application.management.errors import ServiceConflictError
from core.application.settings.account_storage_quota import AccountStorageQuota
from core.infrastructure.db import psycopg_runtime

pytestmark = pytest.mark.integration


def test_exact_cleanup_recovers_after_unlink_and_preserves_other_files(
    disposable_db, tmp_path, monkeypatch
):
    from core.application.jobs import generated_result_cleanup_executor as executor
    from core.application.jobs.job_artifact_access import artifact_metadata_is_downloadable

    account, other_account, project, other_project, job, approval = (str(uuid4()) for _ in range(6))
    now = datetime.now(UTC)
    saved = now - timedelta(days=9)
    storage = LocalFilesystemStorageAdapter(root_dir=str(tmp_path))
    plane = ArtifactDatasetPlane(storage=storage)
    handles = []
    for source, owner, project_id, job_id in (
        ("http_request", account, project, job),
        (None, account, project, job),
        ("http_request", other_account, other_project, approval),
    ):
        handle, metadata = plane.create_artifact(
            owner_scope={
                "account_id": owner,
                "project_id": project_id,
                "job_id": job_id,
                "generated_result_source": source,
            },
            run_id=f"job:{job_id}",
            step_id="output",
            filename="result.txt",
            content_type="text/plain",
            body=b"result",
        )
        metadata.update(created_at=saved.timestamp(), updated_at=saved.timestamp())
        storage.put(
            f"artifacts/_metadata/{handle.artifact_id}.json",
            json.dumps(metadata).encode(),
            content_type="application/json",
        )
        handles.append((handle.artifact_id, metadata["object_key"]))
    (target, key), (receipt, receipt_key), (held, held_key) = handles

    with closing(psycopg_runtime.connect(disposable_db.dsn)) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            for owner, project_id in ((account, project), (other_account, other_project)):
                cur.execute(
                    "INSERT INTO accounts (id, account_key, display_name) VALUES (%s, %s, %s)",
                    (owner, owner, owner),
                )
                cur.execute(
                    "INSERT INTO projects (id, name, account_id) VALUES (%s, %s, %s)",
                    (project_id, project_id, owner),
                )
            for owner, project_id, job_id, status, files in (
                (account, project, job, "completed", [target, receipt]),
                (other_account, other_project, approval, "awaiting_approval", [held]),
            ):
                cur.execute(
                    """INSERT INTO jobs
                         (id, account_id, project_id, status, task_id, finished_at, meta)
                       VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)""",
                    (
                        job_id,
                        owner,
                        project_id,
                        status,
                        job_id,
                        saved,
                        json.dumps({"workflow_outputs": {"artifacts": {"files": files}}}),
                    ),
                )
        quota = AccountStorageQuota(conn)
        quota.mark_inventory_ready(account, {key: 6, receipt_key: 6})
        quota.mark_inventory_ready(other_account, {held_key: 6})
        params = {"account_id": account, "artifact_id": target, "retention_days": 7, "now": now}
        plan = executor.plan_generated_result_cleanup(conn, plane, **params)
        with pytest.raises(ServiceConflictError):
            executor.apply_generated_result_cleanup(
                conn, plane, confirmation="0" * 64, require_offline=lambda: None, **params
            )
        assert storage.get(key) == b"result"

        with conn.cursor() as cur:
            cur.execute("UPDATE jobs SET status = 'awaiting_approval' WHERE id = %s", (job,))
        with pytest.raises(ServiceConflictError):
            executor.apply_generated_result_cleanup(
                conn, plane, confirmation=plan.confirmation, require_offline=lambda: None, **params
            )
        with conn.cursor() as cur:
            cur.execute("UPDATE jobs SET status = 'completed' WHERE id = %s", (job,))

        def interrupt(*_args, **_kwargs):
            raise RuntimeError("interrupted after unlink")

        with monkeypatch.context() as patch:
            patch.setattr(executor, "_settle", interrupt)
            with pytest.raises(RuntimeError, match="interrupted"):
                executor.apply_generated_result_cleanup(
                    conn,
                    plane,
                    confirmation=plan.confirmation,
                    require_offline=lambda: None,
                    **params,
                )
        assert storage.stat(key) is None
        assert quota.snapshot(account).used_bytes == 12

        with monkeypatch.context() as patch:
            patch.setattr(executor, "_mark_removed", interrupt)
            with pytest.raises(RuntimeError, match="interrupted"):
                executor.apply_generated_result_cleanup(
                    conn,
                    plane,
                    confirmation=plan.confirmation,
                    require_offline=lambda: None,
                    **params,
                )
        assert quota.snapshot(account).used_bytes == 6
        replay = executor.apply_generated_result_cleanup(
            conn, plane, confirmation=plan.confirmation, require_offline=lambda: None, **params
        )
        assert replay.released_bytes == 6
        assert replay.already_completed
        restarted_plane = ArtifactDatasetPlane(storage=storage)
        removed = restarted_plane.get_artifact(target)
        assert removed is not None and removed["expired"] is True
        assert not artifact_metadata_is_downloadable(removed)
        assert restarted_plane.get_persisted_artifact(target) is None
        assert quota.snapshot(account).used_bytes == 6
        assert quota.snapshot(other_account).used_bytes == 6
        assert storage.get(receipt_key) == storage.get(held_key) == b"result"
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM jobs WHERE id = %s", (approval,))
            assert cur.fetchone() == ("awaiting_approval",)
            cur.execute("SELECT status, meta FROM jobs WHERE id = %s", (job,))
            assert cur.fetchone() == (
                "completed",
                {"workflow_outputs": {"artifacts": {"files": [target, receipt]}}},
            )


@pytest.mark.parametrize(
    ("trash", "manual"),
    [(False, False), (True, False), (True, True)],
    ids=["scheduled-live", "scheduled-trash", "manual-trash"],
)
def test_managed_job_purge_removes_only_unheld_owned_results(
    disposable_db, tmp_path, monkeypatch, trash, manual
):
    from core.application.jobs.job_invocation_artifacts import capture_replay_snapshot
    from core.application.tooling.ops import managed_job_retention
    from core.infrastructure.db.db_pool import transaction_connection
    from core.infrastructure.security import secret_codec

    monkeypatch.setattr(secret_codec, "runtime_env", {"ENCRYPTION_KEY": "retention-test-key"})

    account, project, job, protected_job, approval = (str(uuid4()) for _ in range(5))
    saved = datetime.now(UTC) - timedelta(days=0 if manual else 9)
    storage = LocalFilesystemStorageAdapter(root_dir=str(tmp_path))
    plane = ArtifactDatasetPlane(storage=storage)
    snapshot = {
        "workflow_id": "retention-test",
        "inputs": {},
        "files": [],
        "test_mode": False,
        "input_contract": "direct_inputs",
        "task_envelope": {"inputs": {}, "files": []},
        "_workflow_secret_ref_fingerprints": [],
    }
    replay = {
        owner_job: capture_replay_snapshot(
            artifact_plane=plane, job_id=owner_job, project_id=project, snapshot=snapshot
        )
        for owner_job in (job, protected_job)
    }
    reports = {}
    for owner_job, source in ((job, "http_request"), (protected_job, None)):
        handle, metadata = plane.create_artifact(
            owner_scope={
                "account_id": account,
                "project_id": project,
                "job_id": owner_job,
                "generated_result_source": source,
            },
            run_id=f"job:{owner_job}",
            step_id="output",
            filename="result.txt",
            content_type="text/plain",
            body=b"result",
        )
        metadata.update(created_at=saved.timestamp(), updated_at=saved.timestamp())
        storage.put(
            f"artifacts/_metadata/{handle.artifact_id}.json",
            json.dumps(metadata).encode(),
            content_type="application/json",
        )
        reports[owner_job] = (handle.artifact_id, metadata["object_key"])

    with closing(psycopg_runtime.connect(disposable_db.dsn)) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO accounts (id, account_key, display_name) VALUES (%s, %s, %s)",
                (account, account, account),
            )
            cur.execute(
                "INSERT INTO projects (id, name, account_id) VALUES (%s, %s, %s)",
                (project, project, account),
            )
            for owner_job, status in (
                (job, "completed"),
                (protected_job, "completed"),
                (approval, "awaiting_approval"),
            ):
                artifact = reports.get(owner_job)
                meta = (
                    {"workflow_outputs": {"artifacts": {"result": artifact[0]}}} if artifact else {}
                )
                if owner_job in replay:
                    meta["replay_snapshot"] = replay[owner_job]
                cur.execute(
                    """INSERT INTO jobs
                         (id, account_id, project_id, status, task_id, finished_at, deleted_at, meta)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)""",
                    (
                        owner_job,
                        account,
                        project,
                        status,
                        owner_job,
                        saved,
                        saved if trash and artifact else None,
                        json.dumps(meta),
                    ),
                )
        quota = AccountStorageQuota(conn)
        quota.mark_inventory_ready(account, {key: 6 for _, key in reports.values()})

        def attempt(candidate, *, dry_run=False, expected_project=project):
            return managed_job_retention.purge_managed_job(
                conn,
                storage=storage,
                account_id=account,
                job_id=candidate,
                days=None if manual else 7,
                trash=trash,
                project_id=expected_project if manual else None,
                dry_run=dry_run,
            )

        assert not attempt(job)
        assert not attempt(approval)
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE jobs SET status = 'cancelled', finished_at = now() WHERE id = %s",
                (approval,),
            )
            cur.execute(
                """
                INSERT INTO workflow_kept_test_outputs
                    (account_id, workflow_id, step_id, outputs_jsonb)
                VALUES (%s, 'retention-test', 'kept', %s::jsonb)
                """,
                (account, json.dumps({"file": reports[job][1]})),
            )
        assert not attempt(job)
        with conn.cursor() as cur:
            cur.execute("DELETE FROM workflow_kept_test_outputs WHERE account_id = %s", (account,))
        assert not attempt(protected_job)
        assert not attempt(approval)
        if not manual:
            assert not attempt(job, dry_run=True)
            assert not attempt(job)
            assert quota.snapshot(account).used_bytes == 12
            assert storage.get(reports[job][1]) == b"result"
            assert storage.get(reports[protected_job][1]) == b"result"
            return
        assert not attempt(job, expected_project=str(uuid4()))
        with transaction_connection(conn):
            assert not attempt(job)
        with conn.cursor() as cur:
            cur.execute("UPDATE jobs SET deleted_at = NULL WHERE id = %s", (job,))
        assert not attempt(job)
        with conn.cursor() as cur:
            cur.execute("UPDATE jobs SET deleted_at = now() WHERE id = %s", (job,))
        assert attempt(job, dry_run=True)
        assert quota.snapshot(account).used_bytes == 12
        assert storage.get(reports[job][1]) == b"result"
        with (
            closing(psycopg_runtime.connect(disposable_db.dsn)) as writer,
            writer.cursor() as writer_cur,
        ):
            writer_cur.execute("LOCK TABLE workflow_kept_test_outputs IN ROW EXCLUSIVE MODE")
            assert not attempt(job)
            writer.rollback()

        with monkeypatch.context() as patch:

            def interrupt(*_args, **_kwargs):
                raise RuntimeError("interrupted after unlink")

            patch.setattr(
                managed_job_retention.ArtifactDatasetPlane,
                "mark_local_artifact_body_removed",
                interrupt,
            )
            with pytest.raises(RuntimeError, match="interrupted after unlink"):
                attempt(job)
        assert storage.stat(reports[job][1]) is None
        assert quota.snapshot(account).used_bytes == 12
        assert attempt(job)
        assert not attempt(job)
        assert quota.snapshot(account).used_bytes == 6
        assert storage.stat(reports[job][1]) is None
        assert storage.get(reports[protected_job][1]) == b"result"
        removed = plane.get_durable_artifact_metadata(reports[job][0])
        assert removed["expired"] is True
        assert removed["preview_text"] == ""
        # The quota-exempt snapshot keeps its independent audit lifetime.
        assert plane.get_persisted_artifact(replay[job]["artifact_id"])
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id::text FROM jobs WHERE id = ANY(%s::uuid[])", ([job, protected_job],)
            )
            assert cur.fetchall() == [(protected_job,)]


def test_scheduled_managed_retention_progresses_in_large_account(
    disposable_db, tmp_path, monkeypatch
):
    from core.application.tooling.ops import managed_job_retention
    from core.application.tooling.ops.retention_cleanup import AccountRetentionPolicy

    account, project, other_project, eligible, held, approval = (str(uuid4()) for _ in range(6))
    saved = datetime.now(UTC) - timedelta(days=9)
    storage = LocalFilesystemStorageAdapter(root_dir=str(tmp_path))
    policy = AccountRetentionPolicy(
        account_id=account,
        job_logs_days=7,
        action_logs_days=7,
        trash_days=7,
        terminal_job_checkpoints_days=7,
        preserve_jobs=True,
        managed_storage_cleanup=True,
    )
    monkeypatch.setattr(managed_job_retention, "_candidate_after", None)
    with closing(psycopg_runtime.connect(disposable_db.dsn)) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO accounts (id, account_key, display_name) VALUES (%s, %s, %s)",
                (account, account, account),
            )
            for project_id in (project, other_project):
                cur.execute(
                    "INSERT INTO projects (id, name, account_id) VALUES (%s, %s, %s)",
                    (project_id, project_id, account),
                )
            cur.execute(
                """
                INSERT INTO jobs (account_id, project_id, status, task_id, finished_at)
                SELECT %s, %s, 'completed', gen_random_uuid()::text, now()
                FROM generate_series(1, 1025)
                """,
                (account, project),
            )
            for job_id, project_id, status, metadata in (
                (str(uuid4()), project, "running", {}),
                (eligible, project, "completed", {}),
                (held, project, "completed", {}),
                (approval, other_project, "awaiting_approval", {"invoke_parent_job_id": held}),
            ):
                cur.execute(
                    """
                    INSERT INTO jobs (id, account_id, project_id, status, task_id, finished_at, meta)
                    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                    """,
                    (job_id, account, project_id, status, job_id, saved, json.dumps(metadata)),
                )
        AccountStorageQuota(conn).mark_inventory_ready(account, {})

        with (
            closing(psycopg_runtime.connect(disposable_db.dsn)) as writer,
            writer.cursor() as writer_cur,
        ):
            writer_cur.execute("LOCK TABLE workflow_kept_test_outputs IN ROW EXCLUSIVE MODE")
            assert managed_job_retention.run_managed_job_retention(
                conn, storage=storage, policies=[policy], dry_run=False, child_tables=()
            ) == (1, 0, 0)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT id::text FROM jobs WHERE id = ANY(%s::uuid[]) ORDER BY id",
                ([eligible, held, approval],),
            )
            assert [row[0] for row in cur.fetchall()] == sorted([held, approval])
