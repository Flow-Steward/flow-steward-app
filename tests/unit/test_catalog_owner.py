"""Which row an agent, skill or tool id names in an account (ADR 0084, section 11)."""

from __future__ import annotations

import pytest

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.registry.catalog_owner import (
    OwnerKeyedManifests,
    PlatformCatalogWriteError,
    choose_owner,
    is_catalog_id_conflict,
    require_catalog_row_writable,
    resolve_catalog_owner,
    row_owner_key,
)
from core.application.registry.workflow_account import workflow_account_scope

A = "11111111-1111-1111-1111-111111111111"
B = "22222222-2222-2222-2222-222222222222"


def test_an_account_sees_its_own_row_else_a_platform_row_never_another_accounts() -> None:
    assert choose_owner([A, B], A) == A
    assert choose_owner([B], A) is None
    assert choose_owner(["", B], A) == ""
    assert choose_owner([], A) is None


def test_without_an_account_platform_then_installation_then_the_only_row() -> None:
    assert choose_owner(["", A], "") == ""
    assert choose_owner([DEFAULT_ACCOUNT_ID, A], "") == DEFAULT_ACCOUNT_ID
    assert choose_owner([A], "") == A
    # Several accounts and neither a platform nor an installation row: nothing.
    assert choose_owner([A, B], "") is None


class _Cursor:
    def __init__(self, owners: list[str]) -> None:
        self.owners = owners
        self.sql: list[tuple[str, tuple]] = []

    def execute(self, sql, params=None):
        self.sql.append((sql, params))

    def fetchall(self):
        return [{"owner_key": owner} for owner in self.owners]


def test_resolution_uses_the_bound_account_unless_one_is_named() -> None:
    cur = _Cursor([A, B])
    with workflow_account_scope(B):
        assert resolve_catalog_owner(cur, "agent", "writer") == B
        assert resolve_catalog_owner(cur, "agent", "writer", account_id=A) == A
    assert resolve_catalog_owner(cur, "agent", "writer") is None
    sql, params = cur.sql[0]
    assert "FROM registry_agents WHERE agent_id = %s" in sql
    assert params == ("writer",)


def test_a_platform_row_is_changed_only_from_the_installation_account() -> None:
    require_catalog_row_writable("tool", "std.text", "", DEFAULT_ACCOUNT_ID)
    require_catalog_row_writable("tool", "std.text", "", "")
    require_catalog_row_writable("tool", "own", A, A)
    with pytest.raises(PlatformCatalogWriteError):
        require_catalog_row_writable("tool", "std.text", "", A)


def test_the_cache_never_serves_another_accounts_entry() -> None:
    cache = OwnerKeyedManifests()
    cache.put(A, "writer", "A writer")
    cache.put(B, "writer", "B writer")
    cache.put("", "std.text", "platform text")

    with workflow_account_scope(A):
        assert cache.get("writer") == "A writer"
        assert cache.get("std.text") == "platform text"
        assert sorted(cache.values()) == ["A writer", "platform text"]
    with workflow_account_scope(B):
        assert cache.get("writer") == "B writer"
    assert cache.get("writer", B) == "B writer"
    # Unbound, two accounts use the id and none is the installation's: nothing.
    assert cache.get("writer") is None
    assert cache.get("std.text") == "platform text"
    with workflow_account_scope("33333333-3333-3333-3333-333333333333"):
        assert cache.get("writer") is None


def test_row_owner_key_reads_the_owner_column_else_the_account() -> None:
    assert row_owner_key({"owner_key": A, "account_id": B}) == A
    assert row_owner_key({"account_id": B}) == B
    assert row_owner_key({"account_id": None}) == ""
    assert row_owner_key(None) == ""


def test_only_an_id_key_violation_is_a_create_conflict() -> None:
    class _Diag:
        constraint_name = "registry_agents_agent_id_key"

    class _Unique(Exception):
        pgcode = "23505"
        diag = _Diag()

    class _Other(Exception):
        pgcode = "23503"
        diag = _Diag()

    assert is_catalog_id_conflict(_Unique())
    assert not is_catalog_id_conflict(_Other())
    assert not is_catalog_id_conflict(ValueError("x"))
