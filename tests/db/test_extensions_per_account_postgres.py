"""Every account installs its own extensions, on the disposable audit database.

ADR 0084 section 12: the installation account and two companies each install the
same extension, in different versions. Each lists, resolves and projects only its
own install; the bundle rows are per account; and the migration turns an older
per-account enablement of the installation's install into the company's own install
at the same release. Every test runs in a transaction that is rolled back.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from core.application.extensions.install import DBExtensionInstallStore
from core.application.extensions.runtime_store_db import DBExtensionRuntimeStore
from core.application.registry.projected_artifact_rows import list_projections_reaching_account
from core.infrastructure.config.platform_identity import DEFAULT_ACCOUNT_ID, DEFAULT_TENANT_ID
from core.infrastructure.db.logger_extensions_accounts_query_mixin import (
    PlatformLoggerExtensionsAccountsQueryMixin,
)
from core.infrastructure.db.psycopg_runtime._connection import ConnectionAdapter

EXTENSION = "acme.crm-sync"
REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATION = REPO_ROOT / "db/migrations/20261223180000_extensions_installed_per_account.sql"


class _Logger(PlatformLoggerExtensionsAccountsQueryMixin):
    """The query mixin on the test connection, as the platform logger uses it."""

    def __init__(self, conn: Any) -> None:
        self.conn = ConnectionAdapter(conn)

    def _table_exists(self, name: str) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("SELECT to_regclass(%s) IS NOT NULL", (f"public.{name}",))
            return bool(cur.fetchone()[0])

    def _column_exists(self, table: str, column: str) -> bool:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM information_schema.columns"
                " WHERE table_schema = 'public' AND table_name = %s AND column_name = %s",
                (table, column),
            )
            return cur.fetchone() is not None


def _account(conn: Any, key: str) -> str:
    account_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO accounts (id, tenant_id, account_key, display_name, is_active)
           VALUES (%s, %s, %s, %s, true)""",
        (account_id, DEFAULT_TENANT_ID, f"{key}-{account_id[:8]}", key),
    )
    return account_id


def _release(conn: Any, account_id: str, version: str, bundle_root: str) -> str:
    release_id = f"pr_{uuid.uuid4().hex[:24]}"
    conn.execute(
        """INSERT INTO extension_releases
               (release_id, extension_id, release_version, descriptor_jsonb,
                descriptor_sha256, source_kind, source_ref, account_id)
           VALUES (%s, %s, %s, %s::jsonb, %s, 'extension_scan', %s, %s)""",
        (
            release_id,
            EXTENSION,
            version,
            json.dumps({"extension_id": EXTENSION, "bundle_root": bundle_root}),
            "ab" * 32,
            EXTENSION,
            account_id,
        ),
    )
    return release_id


def _projection(conn: Any, account_id: str, install_id: str, release_id: str) -> None:
    conn.execute(
        """INSERT INTO extension_registry_projections
               (account_id, install_id, release_id, extension_id, artifact_kind,
                artifact_id, artifact_ref, projection_jsonb, is_active)
           VALUES (%s, %s, %s, %s, 'workflow', 'order_intake', 'workflow:order_intake',
                   '{"workflow_id": "order_intake"}'::jsonb, true)""",
        (account_id, install_id, release_id, EXTENSION),
    )


@pytest.fixture
def world(disposable_db_conn) -> Iterator[dict[str, Any]]:
    conn = disposable_db_conn
    with conn.transaction(force_rollback=True):
        conn.execute(
            """INSERT INTO accounts (id, tenant_id, account_key, display_name, is_active)
               VALUES (%s, %s, 'default', 'Default Account', true)
               ON CONFLICT DO NOTHING""",
            (DEFAULT_ACCOUNT_ID, DEFAULT_TENANT_ID),
        )
        store = DBExtensionInstallStore(conn)
        root = "/data/extensions"
        main_release = _release(
            conn, DEFAULT_ACCOUNT_ID, "1.1.0", f"{root}/.releases/acme_crm_sync/1.1.0-aa"
        )
        main = store.install(
            extension_id=EXTENSION,
            version="1.1.0",
            account_id=DEFAULT_ACCOUNT_ID,
            release_id=main_release,
        )
        _projection(conn, DEFAULT_ACCOUNT_ID, main.install_id, main_release)
        yield {
            "conn": conn,
            "store": store,
            "main": main,
            "main_release": main_release,
            "root": root,
            "a": _account(conn, "company-a"),
            "b": _account(conn, "company-b"),
            "logger": _Logger(conn),
            "runtime": DBExtensionRuntimeStore(conn),
        }


def _install_for(world: dict[str, Any], account_id: str, version: str) -> Any:
    release = _release(
        world["conn"],
        account_id,
        version,
        f"{world['root']}/.accounts/{account_id}/.releases/acme_crm_sync/{version}-bb",
    )
    install = world["store"].install(
        extension_id=EXTENSION, version=version, account_id=account_id, release_id=release
    )
    _projection(world["conn"], account_id, install.install_id, release)
    return install


def test_each_account_lists_and_resolves_only_its_own_install(world) -> None:
    store, logger, a, b = world["store"], world["logger"], world["a"], world["b"]
    own = _install_for(world, a, "1.0.0")

    assert [(row.install_id, row.version) for row in store.list_for_account(a)] == [
        (own.install_id, "1.0.0")
    ]
    assert store.list_for_account(b, include_global=True) == []
    assert [row.version for row in store.list_for_account(DEFAULT_ACCOUNT_ID)] == ["1.1.0"]
    assert logger.get_extension_account_access(EXTENSION, account_id=a)["install_id"] == (
        own.install_id
    )
    assert logger.get_extension_account_access(EXTENSION, account_id=b) is None
    main_id = world["main"].install_id
    assert logger.get_extension_by_install_id_for_runtime_gate(main_id, account_id=a) is None
    assert logger.get_extension_by_install_id(own.install_id, account_id=b) is None


def test_projections_are_the_accounts_own(world) -> None:
    a, b = world["a"], world["b"]
    _install_for(world, a, "1.0.0")

    def workflows(account_id: str) -> list[tuple[str, str]]:
        return [
            (row.account_id, row.artifact_id)
            for row in list_projections_reaching_account(
                world["runtime"], account_id=account_id, artifact_kind="workflow"
            )
        ]

    assert workflows(a) == [(a, "order_intake")]
    assert workflows(b) == []
    assert workflows(DEFAULT_ACCOUNT_ID) == [(DEFAULT_ACCOUNT_ID, "order_intake")]


def test_a_bundle_row_belongs_to_one_account(world) -> None:
    conn, a = world["conn"], world["a"]
    insert = (
        "INSERT INTO extension_bundles (extension_key, kind, bundle_root, manifest_path,"
        " account_id) VALUES (%s, 'tool_provider', '/x', '/x/extension.yaml', %s)"
    )
    conn.execute(insert, (EXTENSION, DEFAULT_ACCOUNT_ID))
    conn.execute(insert, (EXTENSION, a))
    with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
        conn.execute(insert, (EXTENSION, a))


def test_the_migration_gives_an_enabled_company_its_own_install(world) -> None:
    conn, a, b = world["conn"], world["a"], world["b"]
    main = world["main"]
    conn.execute(
        """INSERT INTO extension_account_enablements
               (account_id, extension_id, install_id, state, settings_jsonb)
           VALUES (%s, %s, %s, 'enabled', '{"region": "eu"}'::jsonb),
                  (%s, %s, %s, 'disabled', '{}'::jsonb)""",
        (a, EXTENSION, main.install_id, b, EXTENSION, main.install_id),
    )

    sql = MIGRATION.read_text(encoding="utf-8")
    conn.execute(sql)
    conn.execute(sql)

    rows = conn.execute(
        """SELECT ei.account_id::text, ei.version, ei.state, ei.config_jsonb,
                  er.descriptor_jsonb->>'bundle_root', er.account_id::text
             FROM extension_installs ei JOIN extension_releases er USING (release_id)
            WHERE ei.extension_id = %s ORDER BY ei.account_id""",
        (EXTENSION,),
    ).fetchall()
    by_account = {row[0]: row for row in rows}
    assert by_account[a][1:4] == ("1.1.0", "active", {"region": "eu"})
    assert by_account[a][4] == (f"{world['root']}/.accounts/{a}/.releases/acme_crm_sync/1.1.0-aa")
    assert by_account[a][5] == a
    assert by_account[b][2] == "disabled"
    assert by_account[DEFAULT_ACCOUNT_ID][4] == (
        f"{world['root']}/.releases/acme_crm_sync/1.1.0-aa"
    )
    projected = conn.execute(
        "SELECT count(*) FROM extension_registry_projections WHERE account_id = %s", (a,)
    ).fetchone()[0]
    assert projected == 1
    left = conn.execute("SELECT count(*) FROM extension_account_enablements").fetchone()[0]
    assert left == 0
