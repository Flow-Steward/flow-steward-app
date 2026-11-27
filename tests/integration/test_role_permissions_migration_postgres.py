"""ADR 0076 on a real PostgreSQL: a 0.9.x database gets role permissions, users keep roles.

The disposable databases use published schemas and ledgers, plus the historical
demo ledger variant of the already-migrated account-qualified workflow catalog.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from core.application.auth.installation_admin import INSTALLATION_ACCOUNT_ID
from core.application.auth.permissions import SYSTEM_ROLE_DESCRIPTIONS, SYSTEM_ROLE_PERMISSIONS
from core.application.lifecycle.errors import LifecycleError
from core.application.tooling.db import (
    migration_runner,
    upgrade_db,
    upgrade_phases,
    upgrade_preflight,
)
from core.application.tooling.db.bootstrap_seed import apply_lookup_seed
from core.application.tooling.db.init_db import bootstrap_canonical_schema_if_empty
from core.application.tooling.db.models import DatabasePreflightRequest, DatabaseUpgradeRequest
from core.application.tooling.db.service import DatabaseToolingService
from core.infrastructure.config.platform_identity import DEFAULT_WORKSPACE_ID
from core.infrastructure.db import psycopg_runtime, schema_contract
from core.infrastructure.db.schema_state import record_canonical_schema_state
from tests._db_env import resolve_test_db_dsn

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "db" / "migrations" / "20261120090000_role_permissions.sql"
TABLES = (
    "roles",
    "user_roles",
    "role_permissions",
    "accounts",
    "user_account_memberships",
    "account_owner_transfers",
)
RELEASE_FIXTURES = ROOT / "tests" / "fixtures" / "release-handoff"
DEMO_ROLE_CHECKSUM = "8ed14adec5c568a5718ac399750324092f962f5bee2e06625b6280d389c4d574"
WORKFLOW_IDENTITY = "20261126180000_workflow_account_identity.sql"
BOOTSTRAP_TEMP_KEY = "migration_bootstrap_workflow_id_key"


@pytest.fixture(scope="module")
def create_database():
    base = str(resolve_test_db_dsn() or "").strip()
    if not base:
        pytest.skip("FS_DB_DSN is required for disposable migration verification")
    admin = psycopg.connect(base, autocommit=True)
    with admin.cursor() as cursor:
        cursor.execute("SELECT current_database()")
        assert cursor.fetchone()[0] == "flow_steward_audit", "refuse shared product database"
    created: list[str] = []

    def create(*, release: str | None = None) -> str:
        name = "fs_role_permissions_" + uuid4().hex[:12]
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        created.append(name)
        dsn = make_conninfo(base, dbname=name)
        if release:
            metadata = json.loads(
                (RELEASE_FIXTURES / f"v{release}-schema.json").read_text(encoding="utf-8")
            )
            assert metadata["tag"] == f"v{release}"
            archive = metadata.get("schema_archive", f"v{release}-schema.sql.gz")
            schema = gzip.decompress((RELEASE_FIXTURES / archive).read_bytes())
            assert hashlib.sha256(schema).hexdigest() == metadata["schema_sha256"]
            with psycopg.connect(dsn) as conn:
                conn.execute(schema.decode("utf-8"))
                migration_runner.ensure_migrations_table(conn)
                with conn.cursor() as cur:
                    cur.executemany(
                        "INSERT INTO public.platform_schema_migrations (migration_id, checksum) "
                        "VALUES (%s, %s)",
                        list(metadata["migrations"].items()),
                    )
                if fingerprint := metadata.get("baseline_schema_fingerprint"):
                    conn.execute(
                        """INSERT INTO public.platform_schema_state
                               (schema_key, schema_fingerprint, app_version)
                           VALUES ('canonical', %s, %s)""",
                        (fingerprint, release),
                    )
        else:
            bootstrap_canonical_schema_if_empty(dsn=dsn, root=ROOT)
        return dsn

    try:
        yield create
    finally:
        for name in created:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
        admin.close()


def _apply_migrations(dsn: str, *, bootstrap: bool = False) -> dict:
    conn = psycopg_runtime.connect(dsn)
    try:
        return migration_runner.apply_pending_migrations(
            conn, root=ROOT, canonical_bootstrap=bootstrap
        )
    finally:
        conn.close()


def _catalog(dsn: str) -> dict[str, list[tuple]]:
    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name, column_name, data_type, column_default, is_nullable
              FROM information_schema.columns
             WHERE table_schema = 'public' AND table_name = ANY(%s)
             ORDER BY table_name, column_name
            """,
            (list(TABLES),),
        )
        columns = cur.fetchall()
        cur.execute(
            """
            SELECT c.conrelid::regclass::text, c.conname, pg_get_constraintdef(c.oid, true)
              FROM pg_catalog.pg_constraint AS c
              JOIN pg_catalog.pg_class AS t ON t.oid = c.conrelid
             WHERE t.relname = ANY(%s)
             ORDER BY 1, 2
            """,
            (list(TABLES),),
        )
        constraints = cur.fetchall()
        cur.execute(
            """
            SELECT tablename, indexname, indexdef FROM pg_catalog.pg_indexes
             WHERE schemaname = 'public' AND tablename = ANY(%s)
             ORDER BY 1, 2
            """,
            (list(TABLES),),
        )
        indexes = cur.fetchall()
        cur.execute(
            """
            SELECT t.relname, g.tgname, pg_get_triggerdef(g.oid)
              FROM pg_catalog.pg_trigger AS g
              JOIN pg_catalog.pg_class AS t ON t.oid = g.tgrelid
             WHERE t.relname = ANY(%s) AND NOT g.tgisinternal
             ORDER BY 1, 2
            """,
            (list(TABLES),),
        )
        triggers = cur.fetchall()
    return {
        "columns": columns,
        "constraints": constraints,
        "indexes": indexes,
        "triggers": triggers,
    }


def _system_roles(dsn: str) -> dict[str, tuple[bool, str, set[str]]]:
    with psycopg.connect(dsn, autocommit=True) as conn:
        rows = conn.execute(
            """
            SELECT r.key, r.is_system, r.description,
                   COALESCE(array_agg(rp.permission_key) FILTER (WHERE rp.permission_key IS NOT NULL),
                            ARRAY[]::text[])
              FROM public.roles AS r
              LEFT JOIN public.role_permissions AS rp ON rp.role_id = r.id
             GROUP BY r.key, r.is_system, r.description
            """
        ).fetchall()
    return {str(key): (bool(system), str(text), set(keys)) for key, system, text, keys in rows}


def _expected_system_roles() -> dict[str, tuple[bool, str, set[str]]]:
    return {
        role: (True, description, set(SYSTEM_ROLE_PERMISSIONS.get(role, ())))
        for role, description in SYSTEM_ROLE_DESCRIPTIONS.items()
    }


def _user_roles(dsn: str) -> dict[str, list[str]]:
    with psycopg.connect(dsn, autocommit=True) as conn:
        rows = conn.execute(
            """
            SELECT u.username, array_agg(r.key ORDER BY r.key)
              FROM public.users AS u
              JOIN public.user_roles AS ur ON ur.user_id = u.id
              JOIN public.roles AS r ON r.id = ur.role_id
             GROUP BY u.username
            """
        ).fetchall()
    return {str(name): list(roles) for name, roles in rows}


def _membership_roles(dsn: str) -> dict[str, str]:
    """Each person's role on their installation-account membership (ADR 0085)."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        rows = conn.execute(
            """
            SELECT u.username, r.key
              FROM public.users AS u
              JOIN public.user_account_memberships AS m
                ON m.user_id = u.id AND m.account_id = %s
              JOIN public.roles AS r ON r.id = m.role_id
            """,
            (INSTALLATION_ACCOUNT_ID,),
        ).fetchall()
    return {str(name): str(role) for name, role in rows}


def _seed_0920_users(dsn: str) -> None:
    with psycopg.connect(dsn, autocommit=True) as conn:
        # A released installation has its installation account (seeded at install);
        # its people belong to it.
        conn.execute(
            "INSERT INTO public.accounts (id, account_key, display_name) "
            "VALUES (%s, 'default', 'Default') ON CONFLICT (id) DO NOTHING",
            (INSTALLATION_ACCOUNT_ID,),
        )
        conn.execute(
            "INSERT INTO public.roles (key, label) VALUES "
            "('admin', 'Admin'), ('operator', 'Operator'), ('viewer', 'Viewer'), "
            "('auditor', 'Auditor')"
        )
        for username, roles in (
            ("everything@example.test", ("viewer", "operator", "admin")),
            ("works@example.test", ("viewer", "operator")),
            ("reads@example.test", ("viewer",)),
            ("audits@example.test", ("viewer", "auditor")),
        ):
            conn.execute(
                "INSERT INTO public.users (username, password_hash) VALUES (%s, 'x')", (username,)
            )
            conn.execute(
                """
                INSERT INTO public.user_roles (user_id, role_id)
                SELECT u.id, r.id FROM public.users AS u, public.roles AS r
                 WHERE u.username = %s AND r.key = ANY(%s)
                """,
                (username, list(roles)),
            )


def test_an_upgraded_0920_database_matches_a_fresh_install_and_keeps_the_highest_role(
    create_database,
) -> None:
    fresh = create_database()
    applied_fresh = _apply_migrations(fresh, bootstrap=True)
    assert MIGRATION.name in applied_fresh["applied"]

    upgraded = create_database(release="0.9.20")
    _seed_0920_users(upgraded)
    assert MIGRATION.name in _apply_migrations(upgraded)["applied"]

    assert _catalog(upgraded) == _catalog(fresh)
    assert _system_roles(fresh) == _expected_system_roles()
    roles = _system_roles(upgraded)
    assert {key: roles[key] for key in SYSTEM_ROLE_DESCRIPTIONS} == _expected_system_roles()
    assert roles["auditor"] == (False, "", set())
    # The highest system role stays. ADR 0076 keeps one system role per user; the
    # later roles-per-account migration (ADR 0085, 20261127170000) moves that role
    # onto the person's installation-account membership and removes every global
    # user_roles row, a role outside the ladder included.
    assert _user_roles(upgraded) == {}
    assert _membership_roles(upgraded) == {
        "everything@example.test": "admin",
        "works@example.test": "operator",
        "reads@example.test": "viewer",
        "audits@example.test": "viewer",
    }

    with psycopg.connect(upgraded) as conn:
        assert conn.execute(
            """SELECT u.username FROM public.accounts a
                 JOIN public.users u ON u.id = a.owner_user_id WHERE a.id = %s""",
            (INSTALLATION_ACCOUNT_ID,),
        ).fetchone() == ("everything@example.test",)

    # Replaying the upgrade consults the ledger and changes nothing.
    def state() -> tuple:
        return (
            _catalog(upgraded),
            _system_roles(upgraded),
            _user_roles(upgraded),
            _membership_roles(upgraded),
        )

    before = state()
    assert MIGRATION.name in _apply_migrations(upgraded)["skipped"]
    assert state() == before


def test_the_schema_holds_one_system_role_per_user_and_scope(create_database) -> None:
    dsn = create_database()
    _apply_migrations(dsn, bootstrap=True)
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("INSERT INTO public.roles (key, label) VALUES ('auditor', 'Auditor')")
        user_id = conn.execute(
            "INSERT INTO public.users (username, password_hash) VALUES ('one@example.test', 'x') "
            "RETURNING id"
        ).fetchone()[0]

        # A role without a scope is held on the membership (ADR 0085): user_roles
        # keeps scoped rows only, so the rule is shown within one project.
        account_id = conn.execute(
            "INSERT INTO public.accounts (account_key, display_name) "
            "VALUES ('one-role', 'One role') RETURNING id"
        ).fetchone()[0]
        workspace_id = conn.execute(
            "INSERT INTO public.workspaces (account_id, workspace_key, display_name) "
            "VALUES (%s, 'one-role', 'One role') RETURNING id",
            (account_id,),
        ).fetchone()[0]
        project_id = conn.execute(
            "INSERT INTO public.projects (name, account_id, workspace_id) "
            "VALUES ('One role', %s, %s) RETURNING id",
            (account_id, workspace_id),
        ).fetchone()[0]

        def assign(role: str) -> None:
            conn.execute(
                "INSERT INTO public.user_roles (user_id, role_id, project_id) "
                "SELECT %s, id, %s FROM public.roles WHERE key = %s",
                (user_id, project_id, role),
            )

        assign("operator")
        assign("auditor")  # a role outside the ladder is allowed beside it
        with pytest.raises(psycopg.errors.UniqueViolation):
            assign("admin")
        flags = dict(
            conn.execute(
                "SELECT r.key, ur.role_is_system FROM public.user_roles AS ur "
                "JOIN public.roles AS r ON r.id = ur.role_id WHERE ur.user_id = %s",
                (user_id,),
            ).fetchall()
        )
        assert flags == {"operator": True, "auditor": False}
        # A workflow scope needs its project.
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "INSERT INTO public.user_roles (user_id, role_id, workflow_id) "
                "SELECT %s, id, 'wf' FROM public.roles WHERE key = 'viewer'",
                (user_id,),
            )


def _seed_edited_role_and_scoped_grant(dsn: str) -> tuple:
    with psycopg.connect(dsn) as conn:
        conn.execute(
            """INSERT INTO public.accounts (id, account_key, display_name)
               VALUES (%s, 'default', 'Default') ON CONFLICT (id) DO NOTHING""",
            (INSTALLATION_ACCOUNT_ID,),
        )
        operator_id = conn.execute(
            """INSERT INTO public.roles (key, label, description, is_system)
               VALUES ('operator', 'Custom label', 'Custom description', true)
               ON CONFLICT (key) DO UPDATE
                   SET label = EXCLUDED.label, description = EXCLUDED.description
               RETURNING id"""
        ).fetchone()[0]
        conn.execute(
            "DELETE FROM public.role_permissions WHERE role_id = %s AND permission_key = 'jobs.read'",
            (operator_id,),
        )
        conn.execute(
            """INSERT INTO public.role_permissions (role_id, permission_key)
               VALUES (%s, 'fixture.review')""",
            (operator_id,),
        )
        user_id = conn.execute(
            """INSERT INTO public.users (username, password_hash)
               VALUES ('operator@example.test', 'x') RETURNING id"""
        ).fetchone()[0]
        workspace_id = conn.execute(
            """INSERT INTO public.workspaces (account_id, workspace_key, display_name)
               VALUES (%s, 'upgrade-roles', 'Upgrade roles') RETURNING id""",
            (INSTALLATION_ACCOUNT_ID,),
        ).fetchone()[0]
        conn.execute(
            """INSERT INTO public.user_roles (user_id, role_id, workspace_id)
               VALUES (%s, %s, %s)""",
            (user_id, operator_id, workspace_id),
        )
    return user_id, operator_id, workspace_id


def _assert_roles_preserved(dsn: str, grant: tuple) -> None:
    user_id, role_id, workspace_id = grant
    with psycopg.connect(dsn) as conn:
        assert conn.execute(
            "SELECT label, description FROM public.roles WHERE id = %s",
            (role_id,),
        ).fetchone() == ("Custom label", "Custom description")
        permissions = conn.execute(
            """SELECT permission_key FROM public.role_permissions
               WHERE role_id = %s AND permission_key IN ('fixture.review', 'jobs.read')""",
            (role_id,),
        ).fetchall()
        assert permissions == [("fixture.review",)]
        assert conn.execute(
            """SELECT role_id, workspace_id, role_is_system
               FROM public.user_roles WHERE user_id = %s""",
            (user_id,),
        ).fetchall() == [(role_id, workspace_id, True)]


def _released_installation_snapshot(dsn: str, grant: tuple) -> dict:
    user_id, role_id, workspace_id = grant
    with psycopg.connect(dsn) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return {
            "ledger": {
                migration_id: (checksum, applied_at)
                for migration_id, checksum, applied_at in conn.execute(
                    """SELECT migration_id, checksum, applied_at
                       FROM public.platform_schema_migrations"""
                ).fetchall()
            },
            "user": conn.execute(
                """SELECT id, username, password_hash, account_id, is_active
                   FROM public.users WHERE id = %s""",
                (user_id,),
            ).fetchone(),
            "role": conn.execute(
                """SELECT id, key, label, description, is_system
                   FROM public.roles WHERE id = %s""",
                (role_id,),
            ).fetchone(),
            "permissions": conn.execute(
                """SELECT permission_key, created_at FROM public.role_permissions
                   WHERE role_id = %s ORDER BY permission_key""",
                (role_id,),
            ).fetchall(),
            "account": conn.execute(
                """SELECT display_name, is_active FROM public.accounts WHERE id = %s""",
                (INSTALLATION_ACCOUNT_ID,),
            ).fetchone(),
            "workspace": conn.execute(
                """SELECT display_name, description, status FROM public.workspaces WHERE id = %s""",
                (DEFAULT_WORKSPACE_ID,),
            ).fetchone(),
            "provider_type": conn.execute(
                """SELECT label, description, enabled FROM public.provider_types
                   WHERE key = 'task_provider'"""
            ).fetchone(),
            "scoped_assignment": conn.execute(
                """SELECT id, role_id, workspace_id, created_at
                   FROM public.user_roles WHERE user_id = %s AND workspace_id = %s""",
                (user_id, workspace_id),
            ).fetchone(),
        }


@pytest.mark.parametrize("release", ["0.9.29", "0.9.30"])
def test_published_ledger_upgrades_and_preserves_installed_roles(
    create_database, release: str
) -> None:
    dsn = create_database(release=release)
    # Materialize the released role seed before making the administrator's edits.
    with psycopg.connect(dsn) as conn:
        conn.execute(MIGRATION.read_text(encoding="utf-8"))
    grant = _seed_edited_role_and_scoped_grant(dsn)
    user_id, role_id, _ = grant
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO public.user_roles (user_id, role_id) VALUES (%s, %s)",
            (user_id, role_id),
        )
        conn.execute(
            """UPDATE public.accounts SET display_name = 'Customer account' WHERE id = %s""",
            (INSTALLATION_ACCOUNT_ID,),
        )
        conn.execute(
            """INSERT INTO public.workspaces
                   (id, account_id, workspace_key, display_name, description, status)
               VALUES (%s, %s, 'default', 'Operations', 'Customer workspace', 'active')""",
            (DEFAULT_WORKSPACE_ID, INSTALLATION_ACCOUNT_ID),
        )
        conn.execute(
            """INSERT INTO public.provider_types (key, label, description, enabled)
               VALUES ('task_provider', 'Customer tasks', 'Customer provider setting', false)"""
        )
        assert not conn.execute(
            "SELECT 1 FROM public.provider_types WHERE key = 'notification_provider'"
        ).fetchone()

    snapshot = _released_installation_snapshot(dsn, grant)
    assert snapshot["user"][0] == user_id
    assert snapshot["scoped_assignment"][1] == role_id
    assert "fixture.review" in {key for key, _ in snapshot["permissions"]}
    assert "jobs.read" not in {key for key, _ in snapshot["permissions"]}
    assert len(snapshot["ledger"]) == 18
    service = DatabaseToolingService(project_root=ROOT)
    preflight = service.preflight(DatabasePreflightRequest(dsn=dsn))
    assert preflight.status == "ok"
    assert WORKFLOW_IDENTITY in preflight.details["pending_migrations"]
    assert MIGRATION.name not in preflight.details["pending_migrations"]
    assert _released_installation_snapshot(dsn, grant) == snapshot

    upgrade = service.upgrade(DatabaseUpgradeRequest(dsn=dsn, maintenance_confirmed=True))
    assert upgrade.status == "completed"
    result = upgrade.details["schema_migrations"]
    assert MIGRATION.name in result["skipped"]
    assert WORKFLOW_IDENTITY in result["applied"]
    assert _membership_roles(dsn)["operator@example.test"] == "operator"

    after = _released_installation_snapshot(dsn, grant)
    assert {key: after["ledger"][key] for key in snapshot["ledger"]} == snapshot["ledger"]
    for field in (
        "user",
        "role",
        "permissions",
        "scoped_assignment",
        "account",
        "workspace",
        "provider_type",
    ):
        assert after[field] == snapshot[field], field
    with psycopg.connect(dsn) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        assert conn.execute(
            "SELECT enabled FROM public.provider_types WHERE key = 'notification_provider'"
        ).fetchone() == (True,)
    preflight = service.preflight(DatabasePreflightRequest(dsn=dsn))
    assert preflight.status == "ok"
    assert preflight.details["pending_migrations"] == []
    assert preflight.details["pending_phases"] == []
    assert _released_installation_snapshot(dsn, grant) == after
    installer_seed = subprocess.run(
        [
            sys.executable,
            "-m",
            "core.application.tooling.db.bootstrap_seed",
            "--author=installer",
            "--preserve-existing-lookup",
        ],
        cwd=ROOT,
        env={**os.environ, "FS_DB_DSN": dsn},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert installer_seed.returncode == 0, installer_seed.stderr
    assert json.loads(installer_seed.stdout)["schema_state"]["updated"] == 1
    assert _released_installation_snapshot(dsn, grant) == after
    _assert_bootstrap_keys(dsn)


def test_upgrade_lookup_seed_inserts_missing_defaults_without_promoting_key_collision(
    create_database,
) -> None:
    dsn = create_database()
    with psycopg.connect(dsn) as conn:
        custom_admin = conn.execute(
            """INSERT INTO public.roles (key, label, description, is_system)
               VALUES ('admin', 'Existing custom role', 'Keep this role', false)
               RETURNING id"""
        ).fetchone()[0]

    apply_lookup_seed(dsn=dsn, preserve_existing=True)

    with psycopg.connect(dsn) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        assert conn.execute(
            "SELECT id, label, description, is_system FROM public.roles WHERE key = 'admin'"
        ).fetchone() == (custom_admin, "Existing custom role", "Keep this role", False)
        assert not conn.execute(
            "SELECT 1 FROM public.role_permissions WHERE role_id = %s", (custom_admin,)
        ).fetchone()
        assert not conn.execute(
            "SELECT 1 FROM public.user_account_memberships WHERE role_id = %s", (custom_admin,)
        ).fetchone()
        assert conn.execute(
            "SELECT is_system FROM public.roles WHERE key = 'viewer'"
        ).fetchone() == (True,)
        assert conn.execute(
            "SELECT is_active FROM public.accounts WHERE id = %s", (INSTALLATION_ACCOUNT_ID,)
        ).fetchone() == (True,)
        assert conn.execute(
            "SELECT status FROM public.workspaces WHERE id = %s", (DEFAULT_WORKSPACE_ID,)
        ).fetchone() == ("active",)


@pytest.mark.parametrize("provenance", ["known", "other-digest", "wrong-key", "wrong-neighbor"])
def test_demo_ledger_requires_exact_provenance_and_catalog(
    create_database, provenance: str
) -> None:
    dsn = create_database()
    _apply_migrations(dsn, bootstrap=True)
    grant = _seed_edited_role_and_scoped_grant(dsn)
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "UPDATE public.platform_schema_migrations SET checksum = %s WHERE migration_id = %s",
            ("f" * 64 if provenance == "other-digest" else DEMO_ROLE_CHECKSUM, MIGRATION.name),
        )
        if provenance == "wrong-neighbor":
            conn.execute(
                "UPDATE public.platform_schema_migrations SET checksum = %s WHERE migration_id = %s",
                ("f" * 64, WORKFLOW_IDENTITY),
            )
        if provenance == "wrong-key":
            conn.execute(
                "ALTER TABLE public.user_roles DROP CONSTRAINT user_roles_workflow_id_fkey"
            )
        upgrade_phases.run_pending_phases(conn)
    with psycopg.connect(dsn) as conn:
        issues = upgrade_preflight.source_migration_issues(conn, root=ROOT)
        inspector = schema_contract._ConnectionSchemaInspector(conn)
        if provenance == "known":
            assert issues == []
            schema_contract._enforce_migration_history(inspector, component="test")
        else:
            assert "migration_drift" in {item["code"] for item in issues}
            with pytest.raises(schema_contract.RuntimeSchemaContractViolation, match="drifted"):
                schema_contract._enforce_migration_history(inspector, component="test")
    if provenance == "known":
        result = _apply_migrations(dsn)
        assert MIGRATION.name in result["skipped"]
        with psycopg.connect(dsn) as conn:
            assert (
                migration_runner.fetch_applied_migrations(conn)[MIGRATION.name]
                == DEMO_ROLE_CHECKSUM
            )
        _assert_roles_preserved(dsn, grant)
    else:
        with pytest.raises(migration_runner.MigrationChecksumError, match=MIGRATION.name):
            _apply_migrations(dsn)


def _assert_bootstrap_keys(dsn: str) -> None:
    with psycopg.connect(dsn) as conn:
        assert conn.execute(
            """SELECT pg_get_constraintdef(oid) FROM pg_catalog.pg_constraint
               WHERE conrelid = 'public.user_roles'::regclass
                 AND conname = 'user_roles_workflow_id_fkey'"""
        ).fetchone()[0] == (
            "FOREIGN KEY (workflow_account_id, workflow_id) "
            "REFERENCES registry_workflows(account_id, workflow_id) ON DELETE CASCADE"
        )
        assert not conn.execute(
            """SELECT 1 FROM pg_catalog.pg_constraint
               WHERE conrelid = 'public.registry_workflows'::regclass AND conname = %s""",
            (BOOTSTRAP_TEMP_KEY,),
        ).fetchone()


def _interrupt_fresh_role_bootstrap(dsn: str) -> None:
    with psycopg.connect(dsn) as conn:
        conn.execute(
            """CREATE FUNCTION public.fixture_refuse_role_write() RETURNS trigger
               LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'fixture role seed failure'; END; $$;
               CREATE TRIGGER fixture_refuse_role_write BEFORE INSERT ON public.roles
               FOR EACH ROW EXECUTE FUNCTION public.fixture_refuse_role_write()"""
        )
    with psycopg.connect(dsn) as conn:
        assert MIGRATION.name in migration_runner.inspect_migrations(conn, root=ROOT)["pending"]
        assert not migration_runner.canonical_role_bootstrap_pending(conn, root=ROOT)
    with pytest.raises(psycopg.errors.RaiseException, match="fixture role seed failure"):
        upgrade_db.baseline_migration_history(dsn=dsn, module_sources=lambda: ())
    with psycopg.connect(dsn) as conn:
        committed_prefix = migration_runner.fetch_applied_migrations(conn)
        assert committed_prefix and MIGRATION.name not in committed_prefix
        assert migration_runner.canonical_role_bootstrap_pending(conn, root=ROOT)
        conn.execute("DROP TRIGGER fixture_refuse_role_write ON public.roles")


@pytest.mark.parametrize("entrypoint", ["installer", "operator"])
def test_fresh_role_bootstrap_is_atomic_and_global_key_never_persists(
    create_database, entrypoint: str
) -> None:
    dsn = create_database()
    _interrupt_fresh_role_bootstrap(dsn)
    _assert_bootstrap_keys(dsn)

    with psycopg.connect(dsn) as conn:
        conn.execute(
            """UPDATE public.platform_schema_state SET schema_fingerprint = %s
               WHERE schema_key = 'role_permissions_bootstrap'""",
            ("f" * 64,),
        )
    with pytest.raises(migration_runner.MigrationError, match="different canonical schema"):
        upgrade_db.baseline_migration_history(dsn=dsn, module_sources=lambda: ())
    with psycopg.connect(dsn) as conn:
        assert conn.execute(
            """SELECT schema_fingerprint FROM public.platform_schema_state
               WHERE schema_key = 'role_permissions_bootstrap'"""
        ).fetchone() == ("f" * 64,)
        conn.execute(
            """UPDATE public.platform_schema_state SET schema_fingerprint = %s
               WHERE schema_key = 'role_permissions_bootstrap'""",
            (migration_runner.canonical_schema_fingerprint(ROOT),),
        )

    with pytest.raises(psycopg.errors.InvalidForeignKey):
        _apply_migrations(dsn)
    _assert_bootstrap_keys(dsn)

    if entrypoint == "installer":
        result = upgrade_db.baseline_migration_history(dsn=dsn, module_sources=lambda: ())
    else:
        report = upgrade_db.upgrade_database(
            dsn=dsn,
            maintenance_confirmed=True,
            module_sources=lambda: (),
        )
        result = report["schema_migrations"]
    assert MIGRATION.name in result["applied"]
    _assert_bootstrap_keys(dsn)
    assert _system_roles(dsn) == _expected_system_roles()
    with psycopg.connect(dsn) as conn:
        assert not migration_runner.canonical_role_bootstrap_pending(conn, root=ROOT)
        assert (
            migration_runner.fetch_applied_migrations(conn)[MIGRATION.name]
            == hashlib.sha256(MIGRATION.read_bytes()).hexdigest()
        )
        for account_key in ("one", "two"):
            account_id = conn.execute(
                """INSERT INTO public.accounts (account_key, display_name)
                   VALUES (%s, %s) RETURNING id""",
                (account_key, account_key),
            ).fetchone()[0]
            conn.execute(
                """INSERT INTO public.registry_workflows (workflow_key, display_name, account_id)
                   VALUES ('shared-key', 'Workflow', %s)""",
                (account_id,),
            )


@pytest.mark.parametrize("damage", ["unknown", "pre-release", "drift", "gap", "already-applied"])
def test_installer_resume_checks_existing_ledger_before_writing(
    create_database, damage: str
) -> None:
    dsn = create_database()
    _interrupt_fresh_role_bootstrap(dsn)
    with psycopg.connect(dsn) as conn:
        ledger = migration_runner.fetch_applied_migrations(conn)
        first = next(iter(sorted(ledger)))
        if damage == "drift":
            conn.execute(
                "UPDATE public.platform_schema_migrations SET checksum = %s WHERE migration_id = %s",
                ("f" * 64, first),
            )
        elif damage == "gap":
            conn.execute(
                "DELETE FROM public.platform_schema_migrations WHERE migration_id = %s", (first,)
            )
        else:
            name = {
                "unknown": "20990101000000_unknown.sql",
                "pre-release": "20260901000000_pre_release.sql",
                "already-applied": MIGRATION.name,
            }[damage]
            conn.execute(
                "INSERT INTO public.platform_schema_migrations (migration_id, checksum) VALUES (%s, %s)",
                (name, "f" * 64),
            )
        ledger = migration_runner.fetch_applied_migrations(conn)
    reason = {
        "unknown": "newer_database",
        "pre-release": "pre-release",
        "drift": "migration_drift",
        "gap": "unknown_schema",
        "already-applied": "already has a role migration",
    }[damage]
    with pytest.raises(RuntimeError, match=reason):
        upgrade_db.baseline_migration_history(dsn=dsn, module_sources=lambda: ())
    with psycopg.connect(dsn) as conn:
        assert migration_runner.fetch_applied_migrations(conn) == ledger
        assert conn.execute("SELECT count(*) FROM public.roles").fetchone() == (0,)
    _assert_bootstrap_keys(dsn)


@pytest.mark.parametrize("entrypoint", ["installer", "operator"])
def test_populated_canonical_without_ledger_refuses_to_reseed_grants(
    create_database, entrypoint: str
) -> None:
    dsn = create_database()
    grant = _seed_edited_role_and_scoped_grant(dsn)
    if entrypoint == "operator":
        with psycopg.connect(dsn) as conn:
            record_canonical_schema_state(conn, root=ROOT)

    guidance = "Restore the matching installation backup"
    if entrypoint == "installer":
        with pytest.raises(migration_runner.CanonicalMigrationHistoryMissingError, match=guidance):
            upgrade_db.baseline_migration_history(dsn=dsn, module_sources=lambda: ())
    else:
        service = DatabaseToolingService(project_root=ROOT)
        with pytest.raises(LifecycleError) as blocked:
            service.upgrade(DatabaseUpgradeRequest(dsn=dsn, maintenance_confirmed=True))
        assert blocked.value.code == "database_upgrade_blocked"
        [finding] = blocked.value.details["findings"]
        assert finding["check_id"] == "migration_history_missing"
        assert guidance in finding["title"]

    _assert_roles_preserved(dsn, grant)
    _assert_bootstrap_keys(dsn)
    with psycopg.connect(dsn) as conn:
        assert not migration_runner.migrations_table_exists(conn)
        assert not migration_runner.canonical_role_bootstrap_pending(conn, root=ROOT)
