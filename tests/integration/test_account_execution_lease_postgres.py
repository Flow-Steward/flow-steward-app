"""Account execution slots serialize admissions across sibling projects."""

from __future__ import annotations

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from core.application.tooling.db.init_db import (
    apply_clean_bootstrap,
    bootstrap_canonical_schema_if_empty,
)
from core.infrastructure.db import project_execution_store, psycopg_runtime

pytestmark = pytest.mark.integration


@pytest.fixture
def lease_dsn():
    gate_dsn = os.environ.get("FS_DB_DSN", "")
    connection = conninfo_to_dict(gate_dsn)
    if os.environ.get("FS_AUDIT_ISOLATED") != "1" or connection.get("host") != "pg-audit":
        pytest.fail("Account execution lease verification requires the isolated fs-audit gate")
    database_name = f"fs_execution_lease_{uuid.uuid4().hex}"
    test_dsn = make_conninfo(gate_dsn, dbname=database_name)
    with psycopg.connect(gate_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))
        try:
            bootstrap_canonical_schema_if_empty(dsn=test_dsn)
            apply_clean_bootstrap(dsn=test_dsn, author="account-execution-lease-test")
            yield test_dsn
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database_name))
            )


def test_account_limit_serializes_concurrent_projects_and_releases_expired_slots(lease_dsn):
    accounts = [str(uuid.uuid4()) for _ in range(2)]
    projects = [str(uuid.uuid4()) for _ in range(4)]
    workspaces = [str(uuid.uuid4()) for _ in accounts]
    cap = dict.fromkeys(accounts, 1)
    with psycopg.connect(lease_dsn, autocommit=True) as conn:
        for account, workspace in zip(accounts, workspaces, strict=True):
            conn.execute(
                "INSERT INTO accounts (id, account_key, display_name) VALUES (%s, %s, %s)",
                (account, account, account),
            )
            conn.execute(
                """
                INSERT INTO workspaces (id, account_id, workspace_key, display_name)
                VALUES (%s, %s, %s, %s)
                """,
                (workspace, account, workspace, workspace),
            )
        for project, account_slot in zip(projects, [0, 0, 0, 1], strict=True):
            conn.execute(
                "INSERT INTO projects (id, name, account_id, workspace_id) VALUES (%s, %s, %s, %s)",
                (project, project, accounts[account_slot], workspaces[account_slot]),
            )

    barrier = threading.Barrier(2)

    def acquire(project, *, simultaneous=False, token=None):
        with psycopg_runtime.connect(lease_dsn, autocommit=True) as conn:
            if simultaneous:
                barrier.wait(timeout=10)
            return project_execution_store.acquire_project_execution_lease(
                conn=conn,
                table_exists=lambda _: True,
                coerce_int=lambda value, default: int(value) if value is not None else default,
                project_id=project,
                worker_instance_id=project,
                lease_token=token,
                account_execution_limit=cap.get,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(acquire, project, simultaneous=True) for project in projects[:2]]
        results = [future.result(timeout=15) for future in futures]

    assert sum(lease is not None for lease in results) == 1
    assert acquire(projects[3]) is not None
    winner = next(lease for lease in results if lease is not None)
    loser = next(project for project in projects[:2] if project != winner["project_id"])
    cap[accounts[0]] = 2
    assert acquire(winner["project_id"], token=winner["lease_token"]) is None
    assert acquire(loser) is not None
    cap[accounts[0]] = 1
    assert acquire(projects[2]) is None
    cap[accounts[0]] = 0
    assert acquire(winner["project_id"], token=winner["lease_token"]) is None

    with psycopg_runtime.connect(lease_dsn, autocommit=True) as conn:
        conn.execute(
            "UPDATE project_execution_slots SET expires_at = now() WHERE project_id = ANY(%s::uuid[])",
            (projects[:2],),
        )
        assert (
            project_execution_store.heartbeat_project_execution_lease(
                conn=conn,
                table_exists=lambda _: True,
                coerce_int=lambda value, default: int(value) if value is not None else default,
                project_id=winner["project_id"],
                worker_instance_id=winner["worker_instance_id"],
                lease_token=winner["lease_token"],
                serialize_account=True,
            )
            is None
        )
    assert acquire(loser) is None
    cap[accounts[0]] = 1
    renewed = acquire(winner["project_id"], token=winner["lease_token"])
    assert renewed is not None
    assert renewed["lease_token"] != winner["lease_token"]
    assert acquire(loser) is None
    del cap[accounts[0]]
    assert acquire(loser) is not None

    with psycopg_runtime.connect(lease_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE project_execution_slots SET expires_at = now()"
                " WHERE project_id = %s RETURNING worker_instance_id, lease_token",
                (loser,),
            )
            worker_instance_id, lease_token = cur.fetchone()
        renewed = project_execution_store.heartbeat_project_execution_lease(
            conn=conn,
            table_exists=lambda _: True,
            coerce_int=lambda value, default: int(value) if value is not None else default,
            project_id=loser,
            worker_instance_id=worker_instance_id,
            lease_token=lease_token,
        )
        assert renewed is not None
        assert renewed["lease_token"] == lease_token
