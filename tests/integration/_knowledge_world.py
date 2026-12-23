"""A disposable database with people of every role, for the knowledge base tests."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from core.application.knowledge_base.postgres import postgres_session
from core.application.tooling.db.init_db import bootstrap_canonical_schema_if_empty
from core.application.tooling.ops import retention_knowledge
from core.infrastructure.db import psycopg_runtime
from tests._db_env import resolve_test_db_dsn
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, OTHER_ACCOUNT, USERS

ROOT = Path(__file__).resolve().parents[2]


class Database:
    """Opens a new connection for every session, as the pool would."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    @contextmanager
    def session(self):
        conn = psycopg_runtime.connect(self.dsn)
        conn.autocommit = True
        try:
            with postgres_session(lambda: conn)() as storage:
                yield storage
        finally:
            conn.close()

    def query(self, statement: str, params=()) -> list[tuple]:
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            cur = conn.execute(statement, params)
            return cur.fetchall() if cur.description else []


def clean_revisions(database: Database, *, keep: int) -> int:
    """The nightly cleanup, some time after everything that was published."""
    database.query("UPDATE knowledge_publications SET created_at = now() - interval '1 hour'")
    return clean_revisions_now(database, keep=keep)


def clean_revisions_now(database: Database, *, keep: int) -> int:
    with psycopg.connect(database.dsn) as conn, conn.cursor() as cur:
        return retention_knowledge.delete_or_count_knowledge_revisions(
            cur, cache={}, account_id=ACCOUNT, keep=keep, dry_run=False
        )


def knowledge_database():
    base = str(resolve_test_db_dsn() or "").strip()
    if not base:
        pytest.skip("FS_DB_DSN is required for disposable knowledge verification")
    admin = psycopg.connect(base, autocommit=True)
    row = admin.execute("SELECT current_database()").fetchone()
    assert row is not None and row[0] == "flow_steward_audit", "refuse shared product database"
    name = "fs_knowledge_" + uuid4().hex[:12]
    admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        dsn = make_conninfo(base, dbname=name)
        bootstrap_canonical_schema_if_empty(dsn=dsn, root=ROOT)
        database = Database(dsn)
        for account, key in ((ACCOUNT, "default"), (OTHER_ACCOUNT, "other")):
            database.query(
                "INSERT INTO accounts (id, account_key, display_name) VALUES (%s, %s, %s) "
                "ON CONFLICT DO NOTHING",
                (account, key, key),
            )
        for username, (user_id, role) in USERS.items():
            database.query(
                "INSERT INTO users (id, username, password_hash, display_name) "
                "VALUES (%s, %s, 'x', %s)",
                (user_id, username, username.title()),
            )
            database.query(
                "INSERT INTO user_account_memberships (user_id, account_id, is_default) "
                "VALUES (%s, %s, true)",
                (user_id, ACCOUNT),
            )
            database.query(
                "INSERT INTO roles (key, label, is_system) VALUES (%s, %s, true) "
                "ON CONFLICT DO NOTHING",
                (role, role),
            )
            database.query(
                "INSERT INTO user_roles (user_id, role_id, role_is_system) "
                "SELECT %s, id, true FROM roles WHERE key = %s",
                (user_id, role),
            )
        yield database
    finally:
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )
        admin.close()
