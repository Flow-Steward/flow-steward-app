"""Real RabbitMQ/PostgreSQL worker overlap with a deterministic graph boundary."""

from concurrent.futures import ThreadPoolExecutor
from secrets import token_hex
from threading import Barrier, Event
from urllib.parse import urlparse
from uuid import uuid4

import pytest

from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.extensions.artifact_storage import LocalFilesystemStorageAdapter
from core.application.jobs.execution_contracts import TaskGraphOutcome
from core.application.registry.db_store import RegistryDBStore
from core.application.registry.workflow_account import bound_workflow_account
from core.infrastructure.config.connection_strings import resolve_rabbitmq_url
from core.infrastructure.config.runtime_config import CONFIG
from core.infrastructure.runtime.worker.queue import consume_ready_projects
from core.infrastructure.runtime.worker.queue_broker import delete_project_queues
from core.infrastructure.runtime.worker.queue_publisher import enqueue_task
from core.infrastructure.runtime.worker.worker_execution_adapters import WorkerGraphExecutionAdapter
from core.infrastructure.runtime.worker.worker_schema_compat import _enforce_schema_compatibility
from core.infrastructure.runtime.worker.worker_task_execution import (
    compose_worker_execution_dependencies,
    execute_task,
)
from tests._tenant_fixtures import TENANT_ID

pytestmark = pytest.mark.integration
WORKFLOW = "overlap.invoice_review"


def test_two_accounts_complete_overlapping_jobs(
    disposable_db, disposable_db_conn, two_tenants, monkeypatch, tmp_path
):
    """A barrier inside each claimed execution requires both workers to be active."""
    broker = resolve_rabbitmq_url()
    parsed = urlparse(broker)
    if parsed.hostname != "rabbitmq-audit" or parsed.path != "/flow_steward_audit":
        pytest.skip("requires the isolated quality-gate RabbitMQ")

    monkeypatch.setenv("ENCRYPTION_KEY", token_hex(32))
    monkeypatch.setenv("FS_OBSERVABILITY_DSN", disposable_db.dsn)
    monkeypatch.setitem(CONFIG, "fs_observability_dsn", disposable_db.dsn)
    # Each production worker checks its schema before consuming the first delivery.
    _enforce_schema_compatibility()
    conn = disposable_db_conn
    accounts = {
        str(uuid4()): (tenant, f"vendor-{label}")
        for tenant, label in [(two_tenants.a, "alpha"), (two_tenants.b, "beta")]
    }
    projects = {tenant.shared.id for tenant, _ in accounts.values()}
    store = RegistryDBStore(disposable_db.dsn)
    for job_id, (tenant, canary) in accounts.items():
        # This fixture predates projects' explicit account column.
        conn.execute(
            "UPDATE projects SET account_id = %s WHERE id = %s",
            (tenant.account_id, tenant.shared.id),
        )
        store.save_workflow(
            {"workflow_id": WORKFLOW, "display_name": canary, "enabled": True},
            account_id=tenant.account_id,
        )
        conn.execute(
            """
            INSERT INTO jobs (
                id, tenant_id, account_id, workspace_id, project_id, task_id,
                task_summary, thread_id, selected_workflow_key, status, meta
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending', '{}')
            """,
            (
                job_id,
                TENANT_ID,
                tenant.account_id,
                tenant.workspace_id,
                tenant.shared.id,
                job_id,
                canary,
                job_id,
                WORKFLOW,
            ),
        )
    conn.commit()

    storage = LocalFilesystemStorageAdapter(root_dir=str(tmp_path))
    barrier = Barrier(2, timeout=15)
    finished = Event()
    stop = Event()
    processed = Barrier(2, action=finished.set, timeout=20)
    observations = {}

    def run_graph(_adapter, request, *, job_row, project_id):
        tenant, canary = accounts[request.job_id]
        assert bound_workflow_account() == tenant.account_id
        assert project_id == tenant.shared.id
        assert request.workflow_id == WORKFLOW
        workflow = RegistryDBStore(disposable_db.dsn).get_workflow(WORKFLOW)
        assert workflow["display_name"] == canary
        barrier.wait()
        scope = {
            "account_id": tenant.account_id,
            "project_id": project_id,
            "workflow_id": WORKFLOW,
            "job_id": request.job_id,
        }
        handle, _ = ArtifactDatasetPlane(storage=storage).create_artifact(
            owner_scope=scope,
            run_id=request.job_id,
            step_id="vendor",
            filename="vendor.txt",
            content_type="text/plain",
            body=canary.encode(),
        )
        return TaskGraphOutcome(
            kind="result",
            result={
                "status": "completed",
                "workflow_outputs": {"vendor": canary, "canary_artifact": handle.artifact_id},
                "final_report": canary,
            },
        )

    monkeypatch.setattr(WorkerGraphExecutionAdapter, "run", run_graph)

    def worker(worker_id):
        deps = compose_worker_execution_dependencies(worker_id=lambda: worker_id)

        def deliver(message):
            assert bound_workflow_account() is None
            outcome = execute_task(message, dependencies=deps)
            observations[message["job_id"]] = (worker_id, bound_workflow_account(), outcome)
            processed.wait()
            return outcome

        consume_ready_projects(
            deliver,
            allowed_project_ids=projects,
            amqp_url=broker,
            worker_id=worker_id,
            stop_event=stop,
        )

    try:
        for job_id, (tenant, canary) in accounts.items():
            enqueue_task(
                tenant.shared.id,
                job_id,
                job_id,
                canary,
                "manual",
                tenant.shared.name,
                {},
                job_id,
                amqp_url=broker,
            )
        with ThreadPoolExecutor(max_workers=2) as workers:
            loops = [workers.submit(worker, str(uuid4())) for _ in range(2)]
            try:
                assert finished.wait(timeout=35), "both worker deliveries must complete"
            finally:
                stop.set()
                barrier.abort()
                for loop in loops:
                    loop.result(timeout=15)

        assert set(observations) == set(accounts)
        assert len({worker_id for worker_id, _, _ in observations.values()}) == 2
        reader = ArtifactDatasetPlane(storage=storage)
        artifact_ids = set()
        expected_events = set()
        for job_id, (tenant, canary) in accounts.items():
            _, retained_scope, outcome = observations[job_id]
            assert retained_scope is None
            assert outcome["action"] == "ack", outcome
            row = conn.execute(
                """
                SELECT account_id::text, project_id::text, status, final_report,
                       meta->'workflow_outputs'
                FROM jobs WHERE id = %s
                """,
                (job_id,),
            ).fetchone()
            assert row[:4] == (tenant.account_id, tenant.shared.id, "completed", canary)
            assert row[4]["vendor"] == canary
            artifact_id = row[4]["canary_artifact"]
            artifact_ids.add(artifact_id)
            assert reader.read_artifact_bytes(artifact_id, max_size_bytes=100) == canary.encode()
            assert reader.get_artifact(artifact_id)["owner_scope"] == {
                "account_id": tenant.account_id,
                "project_id": tenant.shared.id,
                "workflow_id": WORKFLOW,
                "job_id": job_id,
            }
            expected_events.add((job_id, tenant.account_id, tenant.shared.id, WORKFLOW, canary))
        assert len(artifact_ids) == 2
        events = conn.execute(
            """
            SELECT job_id::text, account_id::text, project_id::text, workflow_id,
                   payload_jsonb->>'task_summary'
            FROM domain_event_ledger
            WHERE job_id = ANY(%s::uuid[]) AND event_type = 'job.completed'
            """,
            (list(accounts),),
        ).fetchall()
        assert len(events) == len(expected_events), events
        assert set(events) == expected_events
        curation_events = conn.execute(
            """
            SELECT job_id::text, account_id::text, project_id::text, workflow_id,
                   payload_jsonb->>'terminal_status'
            FROM domain_event_outbox
            WHERE job_id = ANY(%s::uuid[])
              AND event_type = 'job.terminal.memory_curation_requested'
            """,
            (list(accounts),),
        ).fetchall()
        assert len(curation_events) == len(expected_events)
        assert set(curation_events) == {
            (job_id, account_id, project_id, workflow_id, "completed")
            for job_id, account_id, project_id, workflow_id, _ in expected_events
        }

    finally:
        conn.rollback()
        job_ids = list(accounts)
        conn.execute("DELETE FROM domain_event_outbox WHERE job_id = ANY(%s::uuid[])", (job_ids,))
        conn.execute("DELETE FROM domain_event_ledger WHERE job_id = ANY(%s::uuid[])", (job_ids,))
        conn.execute("DELETE FROM platform_events WHERE job_id = ANY(%s::uuid[])", (job_ids,))
        conn.execute("DELETE FROM platform_action_log WHERE job_id = ANY(%s::uuid[])", (job_ids,))
        conn.execute("DELETE FROM jobs WHERE id = ANY(%s::uuid[])", (job_ids,))
        conn.execute(
            "DELETE FROM registry_workflows WHERE workflow_id = %s AND account_id = ANY(%s::uuid[])",
            (WORKFLOW, [tenant.account_id for tenant, _ in accounts.values()]),
        )
        conn.commit()
        for project_id in projects:
            delete_project_queues(project_id, amqp_url=broker)
