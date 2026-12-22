"""A changed company role applies on the person's next request (item 12, ADR 0076 §8c).

Nothing keeps a role's permission set between requests: the middleware reads the
system roles' rows (``_stored_role_permissions``) and the person's scope limit, with
the permissions of the account's own roles, (``load_scope_limit``) on every request.
Removing ``workflows.manage`` from a custom company role ("operator +") therefore
takes it away on the next request and the next bootstrap built from it.
"""

from __future__ import annotations

from typing import Any

from core.application.auth.auth_http_runtime import _stored_role_permissions
from core.application.auth.permissions import PLACE_LEVEL_PERMISSION_KEYS
from core.application.auth.project_scope_limit import principal_places_payload, scoped_places
from core.application.auth.scoped_assignments import load_scope_limit

ACCOUNT = "00000000-0000-0000-0000-000000000002"
WORKSPACE = "aaaaaaaa-0000-4000-8000-00000000000a"
PROJECT = "11111111-0000-4000-8000-000000000001"
#: The company's own role "operator +", held on the whole company.
OPERATOR_PLUS = "place_" + "2" * 32
VIEWER = frozenset({"projects.read", "workflows.read", "jobs.read"})


class _Conn:
    """The person's limit row with "operator +" on the whole company; its keys are mutable."""

    def __init__(self, role_keys: set[str]) -> None:
        self.role_keys = role_keys
        self.system_rows = [{"key": "viewer", "permission_key": key} for key in sorted(VIEWER)]

    def cursor(self) -> Any:
        conn = self

        class _Cursor:
            description = None

            def __enter__(self) -> Any:
                return self

            def __exit__(self, *_exc: object) -> bool:
                return False

            def execute(self, sql: str, params: Any = None) -> None:
                text = " ".join(sql.split())
                if text.startswith("SELECT 1 AS present"):
                    self._rows = [{"present": 1}]
                elif "FROM public.user_roles ur" in text:
                    self._rows = []
                elif "JOIN public.roles r ON r.id = s.account_role_id" in text:
                    self._rows = [{"user_id": "u", "role_key": OPERATOR_PLUS}]
                elif "WHERE r.account_id IS NULL" in text:
                    self._rows = list(conn.system_rows)
                elif "FROM public.role_permissions" in text or "rp.permission_key" in text:
                    self._rows = [
                        {"role_key": OPERATOR_PLUS, "permission_key": key}
                        for key in sorted(conn.role_keys)
                    ]
                elif "FROM public.project_workflows" in text:
                    self._rows = []
                elif text.startswith("SELECT id::text AS workspace_id"):
                    self._rows = [{"workspace_id": WORKSPACE}]
                else:  # the projects of the workspaces
                    self._rows = [{"project_id": PROJECT, "workspace_id": WORKSPACE}]

            def fetchall(self) -> list[dict[str, Any]]:
                return list(self._rows)

        return _Cursor()


def _request_places(conn: _Conn) -> dict[str, Any]:
    """What one request computes for the person: their limit, then their places."""
    limit = load_scope_limit(conn, account_id=ACCOUNT, user_id="u")
    assert limit is not None
    places = scoped_places(
        VIEWER,
        limit,
        {"viewer": VIEWER},
        place_role_cap=PLACE_LEVEL_PERMISSION_KEYS,
    )
    return principal_places_payload(places)


def test_removing_workflows_manage_from_a_company_role_applies_on_the_next_request() -> None:
    conn = _Conn({"projects.read", "workflows.read", "jobs.read", "workflows.manage"})

    before = _request_places(conn)
    assert "workflows.manage" in before["place_only_permissions"]
    assert "workflows.manage" in before["project_permissions"][PROJECT]

    # The administrator saves "operator +" without workflows.manage.
    conn.role_keys.discard("workflows.manage")

    after = _request_places(conn)
    assert "workflows.manage" not in after["place_only_permissions"]
    assert "workflows.manage" not in after["project_permissions"][PROJECT]


class _Store:
    def __init__(self, conn: _Conn) -> None:
        self.conn = conn


def test_the_system_roles_rows_are_read_on_every_request() -> None:
    conn = _Conn(set())
    store = _Store(conn)

    assert "jobs.read" in _stored_role_permissions(store)["viewer"]

    conn.system_rows = [row for row in conn.system_rows if row["permission_key"] != "jobs.read"]

    assert "jobs.read" not in _stored_role_permissions(store)["viewer"]
