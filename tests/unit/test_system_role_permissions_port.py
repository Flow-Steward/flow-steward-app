"""The installation's system roles through Core's scoped roles port (ADR 0076 §2).

Only the installation administrator changes the permissions of ``viewer`` and
``operator``; ``admin`` is never changed. Each write replaces the stored keys and is
audited in the same transaction.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

import pytest

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.auth.permissions import SYSTEM_ROLE_PERMISSIONS
from core.application.auth.scoped_role_ports import ScopedRolesPort, SystemRoleInvalidError

INSTALLATION_ADMIN = {
    "id": 1,
    "username": "root",
    "roles": ["admin"],
    "account_id": DEFAULT_ACCOUNT_ID,
}
COMPANY_ADMIN = {"id": 2, "username": "acme", "roles": ["admin"], "account_id": "acme.other"}


class _Cursor:
    def __init__(self, statements: list[tuple[str, Any]]) -> None:
        self.statements = statements
        self.description = None
        self._rows: list[dict[str, Any]] = []

    def __enter__(self) -> _Cursor:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False

    def execute(self, sql: str, params: Any = None) -> None:
        text = " ".join(sql.split())
        self.statements.append((text, params))
        if "FROM public.roles WHERE key = %s AND account_id IS NULL" in text:
            self._rows = [{"id": "role-1"}]
        elif "FROM role_permissions rp" in text:
            self._rows = [
                {"key": "viewer", "permission_key": key} for key in ("jobs.read", "workflows.run")
            ]
        else:
            self._rows = []

    def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)


def _port() -> tuple[ScopedRolesPort, list[tuple[str, Any]]]:
    statements: list[tuple[str, Any]] = []

    @contextmanager
    def connection():
        class _Conn:
            def cursor(self) -> _Cursor:
                return _Cursor(statements)

        yield _Conn()

    return ScopedRolesPort(connection), statements


def test_the_installation_admin_replaces_a_system_roles_permissions() -> None:
    port, statements = _port()

    saved = port.save_system_role(
        "Viewer",
        permissions=["jobs.read", "workflows.run"],
        caller=INSTALLATION_ADMIN,
        created_by="root",
    )

    assert saved == ["jobs.read", "workflows.run"]
    inserted = [
        params[1]
        for sql, params in statements
        if sql.startswith("INSERT INTO public.role_permissions")
    ]
    assert inserted == ["jobs.read", "workflows.run"]
    assert any("platform_action_log" in sql for sql, _ in statements)


@pytest.mark.parametrize("caller", [COMPANY_ADMIN, None])
def test_only_the_installation_admin_changes_a_system_role(caller: Any) -> None:
    port, statements = _port()

    with pytest.raises(PermissionError):
        port.save_system_role("viewer", permissions=[], caller=caller, created_by="x")
    with pytest.raises(PermissionError):
        port.reset_system_role("viewer", caller=caller, created_by="x")
    assert statements == []


def test_administrator_and_unknown_keys_are_refused() -> None:
    port, _statements = _port()

    with pytest.raises(SystemRoleInvalidError):
        port.save_system_role("admin", permissions=[], caller=INSTALLATION_ADMIN, created_by="x")
    with pytest.raises(SystemRoleInvalidError):
        port.save_system_role(
            "viewer", permissions=["nope.read"], caller=INSTALLATION_ADMIN, created_by="x"
        )


def test_reset_puts_the_products_defaults_back_and_reads_report_the_change() -> None:
    port, _statements = _port()

    restored = port.reset_system_role("operator", caller=INSTALLATION_ADMIN, created_by="root")

    assert restored == sorted(SYSTEM_ROLE_PERMISSIONS["operator"])
    viewer = next(row for row in port.system_role_permissions() if row["key"] == "viewer")
    assert viewer["permissions"] == ["jobs.read", "workflows.run"]
    assert viewer["changed"] is True
    assert viewer["defaults"] == sorted(SYSTEM_ROLE_PERMISSIONS["viewer"])
