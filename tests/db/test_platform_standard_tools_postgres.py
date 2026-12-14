"""The platform Standard Tools migration on PostgreSQL (ADR 0084, section 9).

The shipped Standard Tools owned by the installation account become platform rows;
a tool of another account, the installation's own operations tool, and a Standard
Tool id moved to a project are left as they are. The migration runs again without
change. Every test runs inside a transaction that is rolled back.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.infrastructure.db import psycopg_runtime

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "db/migrations/20261214100000_platform_standard_tools.sql"
TENANT_ID = "00000000-0000-0000-0000-000000000001"


@pytest.fixture
def conn(disposable_db) -> Iterator[object]:
    connection = psycopg_runtime.connect(disposable_db.dsn)
    connection.autocommit = False
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


def _account(conn) -> str:
    account_id = str(uuid.uuid4())
    suffix = uuid.uuid4().hex[:8]
    conn.execute(
        """INSERT INTO accounts (id, tenant_id, account_key, display_name, is_active)
           VALUES (%s, %s, %s, %s, true)""",
        (account_id, TENANT_ID, f"co-{suffix}", f"Company {suffix}"),
    )
    return account_id


def _upsert_tool(conn, tool_id: str, account_id: str | None) -> None:
    # Ids are unique per owner only (ADR 0084, section 11): replace every row of
    # the id with the one row this test needs.
    conn.execute("DELETE FROM registry_agent_tools WHERE tool_id = %s", (tool_id,))
    conn.execute("DELETE FROM registry_tools WHERE tool_id = %s", (tool_id,))
    conn.execute(
        """INSERT INTO registry_tools (tool_id, display_name, account_id, scope_kind)
           VALUES (%s, %s, %s, 'system')""",
        (tool_id, tool_id, account_id),
    )


def _owner(conn, tool_id: str) -> str | None:
    with conn.cursor() as cur:
        cur.execute("SELECT account_id::text FROM registry_tools WHERE tool_id = %s", (tool_id,))
        row = cur.fetchone()
    return row[0] if row else None


def test_shipped_tools_become_platform_rows_and_nothing_else_moves(conn) -> None:
    company = _account(conn)
    for tool_id in ("std.text", "std.json", "workflow_ops"):
        _upsert_tool(conn, tool_id, DEFAULT_ACCOUNT_ID)
    _upsert_tool(conn, "company.tool", company)

    sql = MIGRATION.read_text(encoding="utf-8")
    conn.execute(sql)

    assert _owner(conn, "std.text") is None
    assert _owner(conn, "std.json") is None
    assert _owner(conn, "workflow_ops") == DEFAULT_ACCOUNT_ID
    assert _owner(conn, "company.tool") == company

    # A second run changes nothing.
    conn.execute(sql)
    assert _owner(conn, "std.text") is None
    assert _owner(conn, "workflow_ops") == DEFAULT_ACCOUNT_ID
    assert _owner(conn, "company.tool") == company


def test_a_standard_tool_id_owned_by_a_company_is_left_alone(conn) -> None:
    company = _account(conn)
    _upsert_tool(conn, "std.money", company)

    conn.execute(MIGRATION.read_text(encoding="utf-8"))

    assert _owner(conn, "std.money") == company
