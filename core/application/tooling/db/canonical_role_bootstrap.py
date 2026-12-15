"""The role-permissions migration on a freshly loaded canonical baseline.

A database initialized from ``db/schema/`` has no migration ledger yet. Its first
upgrade runs the released role-permissions migration unchanged on the empty,
account-qualified catalog, guarded by a release-bound marker in
``public.platform_schema_state``. ``migration_runner`` calls these functions and
re-exports :func:`canonical_role_bootstrap_pending`.
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType
from typing import Any

from core.application.tooling.db.migration_errors import (
    CanonicalMigrationHistoryMissingError,
    MigrationError,
)
from core.infrastructure.db.schema_contract import (
    ROLE_PERMISSIONS_MIGRATION,
    workflow_roles_have_account_key,
)
from core.infrastructure.db.schema_state import canonical_schema_fingerprint, fetch_schema_state

ROLE_BOOTSTRAP_STATE = "role_permissions_bootstrap"

_ROLE_BOOTSTRAP_RECOVERY = (
    "An initialized or populated database needs its installation migration history. "
    "Restore the matching installation backup containing the migration ledger. "
    "Without a matching backup, manually reconcile the catalog and ledger against the exact "
    "release artifacts before retrying."
)


def _runner() -> ModuleType:
    """The ledger helpers, read from ``migration_runner`` at call time (it imports us)."""
    from core.application.tooling.db import migration_runner

    return migration_runner


def canonical_role_bootstrap_pending(conn: Any, *, root: Path | None = None) -> bool:
    """Read the unfinished, release-bound marker written by canonical initialization."""
    state = fetch_schema_state(conn, schema_key=ROLE_BOOTSTRAP_STATE)
    if state is None:
        return False
    if state["schema_fingerprint"] != canonical_schema_fingerprint(root):
        raise MigrationError("Unfinished role bootstrap belongs to a different canonical schema")
    if ROLE_PERMISSIONS_MIGRATION in _runner().fetch_applied_migrations(conn):
        raise MigrationError("Unfinished role bootstrap already has a role migration ledger row")
    return True


def require_clean_role_catalog(cur: Any) -> None:
    cur.execute(
        """LOCK TABLE public.registry_workflows, public.users, public.roles,
                      public.user_roles, public.role_permissions IN ACCESS EXCLUSIVE MODE"""
    )
    if not workflow_roles_have_account_key(cur):
        raise MigrationError("Canonical role bootstrap requires the account-qualified workflow key")
    cur.execute(
        """SELECT NOT EXISTS (SELECT 1 FROM public.registry_workflows)
              AND NOT EXISTS (SELECT 1 FROM public.users)
              AND NOT EXISTS (SELECT 1 FROM public.roles)
              AND NOT EXISTS (SELECT 1 FROM public.user_roles)
              AND NOT EXISTS (SELECT 1 FROM public.role_permissions)"""
    )
    if not cur.fetchone()[0]:
        raise CanonicalMigrationHistoryMissingError(_ROLE_BOOTSTRAP_RECOVERY)


def prepare_canonical_role_bootstrap(conn: Any, *, root: Path | None) -> bool:
    runner = _runner()
    if runner.canonical_role_bootstrap_pending(conn, root=root):
        return True
    if runner.migrations_table_exists(conn):
        return False
    if fetch_schema_state(conn) is not None:
        raise CanonicalMigrationHistoryMissingError(_ROLE_BOOTSTRAP_RECOVERY)
    previous_autocommit = bool(getattr(conn, "autocommit", False))
    runner._set_autocommit(conn, False)
    try:
        with conn.cursor() as cur:
            require_clean_role_catalog(cur)
            cur.execute(
                """INSERT INTO public.platform_schema_state (schema_key, schema_fingerprint)
                   VALUES (%s, %s)""",
                (ROLE_BOOTSTRAP_STATE, canonical_schema_fingerprint(root)),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        runner._set_autocommit(conn, previous_autocommit)
    return True


def apply_role_permissions_to_canonical_bootstrap(cur: Any, content: str) -> None:
    """Run the unchanged released SQL on a freshly loaded account-qualified baseline."""
    require_clean_role_catalog(cur)
    cur.execute(
        """ALTER TABLE public.registry_workflows
           ADD CONSTRAINT migration_bootstrap_workflow_id_key UNIQUE (workflow_id)"""
    )
    cur.execute(content)
    cur.execute(
        """ALTER TABLE public.user_roles DROP CONSTRAINT user_roles_workflow_id_fkey;
           ALTER TABLE public.user_roles ADD CONSTRAINT user_roles_workflow_id_fkey
               FOREIGN KEY (workflow_account_id, workflow_id)
               REFERENCES public.registry_workflows(account_id, workflow_id) ON DELETE CASCADE;
           ALTER TABLE public.registry_workflows
               DROP CONSTRAINT migration_bootstrap_workflow_id_key"""
    )
