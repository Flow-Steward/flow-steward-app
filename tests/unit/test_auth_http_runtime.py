from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from starlette.requests import Request
from starlette.responses import Response

from core.application.auth import auth_http_runtime, serve_auth_runtime
from core.application.auth.permissions import SYSTEM_ROLE_PERMISSIONS
from core.application.auth.principal import ResolvedPrincipal
from core.application.auth.request_principal_runtime import roles_intersect
from core.application.auth.resolve import normalize_principal
from core.application.auth.route_permissions import ModuleRoutePermissionRegistry, route_admin_only


def is_admin_only_route(path: str, method: str = "GET") -> bool:
    """The former admin-only route list, now the route table's ``admin_only`` flag."""
    return route_admin_only(method, path)


def _request(
    path: str, *, method: str = "POST", headers: list[tuple[bytes, bytes]] | None = None
) -> Request:
    request_headers = headers if headers is not None else [(b"cookie", b"session=session-token")]
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": request_headers,
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
            "root_path": "",
        }
    )


def test_mcp_dev_system_principal_requires_both_explicit_flag_and_header(
    monkeypatch,
) -> None:
    request = _request(
        "/api/projects",
        method="GET",
        headers=[(b"x-flow-steward-mcp-dev-auth-disabled", b"1")],
    )

    monkeypatch.delenv("FS_MCP_AUTH_DISABLED", raising=False)
    assert auth_http_runtime.mcp_dev_system_principal(request) is None

    monkeypatch.setenv("FS_MCP_AUTH_DISABLED", "1")
    principal = auth_http_runtime.mcp_dev_system_principal(request)

    assert principal is not None
    assert principal.principal_type == "system_actor"
    assert principal.account_id == "00000000-0000-0000-0000-000000000002"
    assert principal.roles == ["admin"]
    assert principal.scopes == ["admin:all"]


def test_mcp_dev_system_principal_rejects_flag_without_internal_header(monkeypatch) -> None:
    monkeypatch.setenv("FS_MCP_AUTH_DISABLED", "1")

    assert (
        auth_http_runtime.mcp_dev_system_principal(
            _request("/api/projects", method="GET", headers=[])
        )
        is None
    )


def _run_middleware_with_principal(
    *,
    path: str,
    method: str = "POST",
    principal: ResolvedPrincipal | None,
    registry_read: bool = False,
    cookie_auth: bool = False,
    csrf_valid: bool = True,
    expected_account: str | None = None,
    csrf_header: bytes | None = None,
) -> Response:
    async def _call_next(_request: Request) -> Response:
        return Response(status_code=204)

    headers = [(b"cookie", b"session=session-token")] if cookie_auth else []
    if expected_account is not None:
        headers.append((b"x-fs-expected-account", expected_account.encode()))
    if cookie_auth and csrf_header is not None:
        headers[0] = (b"cookie", b"session=session-token; fs_csrf=csrf-token")
        headers.append((b"x-csrf-token", csrf_header))

    def read_session(_store: object, token: str):
        if token != "session-token" or principal is None:
            return None
        return principal.model_dump() if csrf_header is not None else principal

    def csrf_check(request: Request) -> bool:
        if csrf_header is None:
            return csrf_valid
        return serve_auth_runtime.csrf_request_valid(
            request,
            csrf_header_name="x-csrf-token",
            csrf_cookie_name="fs_csrf",
            same_origin_request_fn=lambda _request: False,
        )

    return asyncio.run(
        auth_http_runtime.local_auth_middleware(
            _request(path, method=method, headers=headers),
            _call_next,
            local_auth_enabled_fn=lambda: cookie_auth,
            external_auth_enabled=not cookie_auth,
            is_public_auth_path_fn=lambda _path: False,
            route_registered_fn=lambda _path, _method: True,
            request_principal_resolver_fn=lambda _request, _bl: principal,
            normalize_live_principal_fn=lambda user, **_kwargs: (
                normalize_principal(user) if isinstance(user, dict) else user
            ),
            get_logger_only_fn=lambda: object(),
            auth_tables_available_fn=lambda _bl: True,
            get_user_by_session_token_fn=lambda _bl, token: (
                principal.model_dump()
                if principal is not None and token == "session-token"
                else None
            ),
            local_auth_bootstrap_required_fn=lambda _bl=None: False,
            auth_account_tables_available_fn=lambda _bl: False,
            roles_intersect_fn=roles_intersect,
            is_registry_read_route_fn=lambda _path: registry_read,
            is_self_service_auth_write_route_fn=lambda _path: False,
            csrf_request_valid_fn=csrf_check,
            auth_cookie_name="session",
            auth_unsafe_methods={"POST", "PUT", "PATCH", "DELETE"},
            auth_admin_roles={"admin"},
            auth_write_roles={"admin", "operator"},
            err_database_not_configured="Database not configured",
            err_auth_tables_not_available="Auth tables unavailable",
            err_authentication_required="Authentication required",
            err_account_disabled="Account is disabled",
            err_admin_role_required="Admin role required",
            err_operator_role_required="Operator role required",
            path_bootstrap="/bootstrap",
            path_login="/login",
            load_role_permissions_fn=lambda _bl: SYSTEM_ROLE_PERMISSIONS,
        )
    )


@pytest.mark.parametrize(
    ("path", "method", "csrf_header", "expected_status"),
    [
        ("/api/auth/logout", "POST", b"csrf-token", 204),
        ("/api/auth/logout", "POST", b"invalid", 403),
        ("/api/users/me/profile", "PATCH", b"csrf-token", 403),
    ],
)
def test_external_viewer_can_end_own_session_without_profile_write(
    path: str, method: str, csrf_header: bytes, expected_status: int
) -> None:
    response = _run_middleware_with_principal(
        path=path,
        method=method,
        principal=ResolvedPrincipal(
            id="viewer-1", roles=["viewer"], principal_type="viewer", auth_source="external"
        ),
        cookie_auth=True,
        csrf_header=csrf_header,
    )

    assert response.status_code == expected_status
    if csrf_header == b"invalid":
        assert json.loads(response.body)["error"] == "CSRF validation failed"


def test_logout_still_enforces_token_scope() -> None:
    response = _run_middleware_with_principal(
        path="/api/auth/logout",
        principal=ResolvedPrincipal(
            id="viewer-1",
            roles=["viewer"],
            principal_type="viewer",
            auth_source="pat",
            scopes=["projects.read"],
        ),
    )
    assert response.status_code == 403
    assert "Missing required token scope" in json.loads(response.body)["error"]


@pytest.mark.parametrize(
    ("method", "path", "cookie_auth", "expected_account", "csrf_header", "expected_status"),
    [
        ("POST", "/api/projects", True, "acct-a", b"csrf-token", 409),
        ("POST", "/api/projects", True, "acct-b", b"csrf-token", 204),
        ("POST", "/api/projects", True, None, b"csrf-token", 204),
        ("POST", "/api/projects", True, "acct-a", b"invalid", 403),
        ("POST", "/api/projects", True, "acct-b", b"invalid", 403),
        ("GET", "/api/projects", True, "acct-a", b"invalid", 409),
        ("GET", "/api/projects", True, "acct-b", b"invalid", 204),
        ("GET", "/api/projects", True, None, b"invalid", 204),
        ("GET", "/api/projects", False, "acct-a", None, 204),
        ("POST", "/api/projects", False, "acct-a", None, 204),
        ("POST", "/api/auth/switch-account", True, "acct-a", b"csrf-token", 204),
        ("POST", "/api/auth/logout", True, "acct-a", b"csrf-token", 204),
    ],
)
def test_cookie_requests_with_an_expected_account_check_the_session(
    method: str,
    path: str,
    cookie_auth: bool,
    expected_account: str | None,
    csrf_header: bytes | None,
    expected_status: int,
) -> None:
    response = _run_middleware_with_principal(
        path=path,
        method=method,
        principal=ResolvedPrincipal(
            principal_type="user",
            auth_source="local",
            id="user-1",
            account_id="acct-b",
            roles=["admin"],
        ),
        cookie_auth=cookie_auth,
        csrf_header=csrf_header,
        expected_account=expected_account,
    )

    assert response.status_code == expected_status
    if expected_status == 409:
        assert json.loads(response.body)["code"] == "session_account_changed"
    if expected_status == 403:
        assert json.loads(response.body)["error"] == "CSRF validation failed"


def test_both_auth_modes_disabled_fail_closed_in_production(monkeypatch) -> None:
    # Production configuration needs a salt even when this test is the first
    # importer of security.config; do not depend on an earlier dev-mode import.
    monkeypatch.setenv("SECURITY_PII_SALT", "unit-test-production-auth-pii-salt")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("FS_AUTH_ALLOW_DISABLED", raising=False)

    async def _call_next(_request: Request) -> Response:
        return Response(status_code=204)

    response = asyncio.run(
        auth_http_runtime.local_auth_middleware(
            _request("/api/projects", method="GET", headers=[]),
            _call_next,
            local_auth_enabled_fn=lambda: False,
            external_auth_enabled=False,
            is_public_auth_path_fn=lambda _path: False,
            route_registered_fn=lambda _path, _method: True,
            request_principal_resolver_fn=lambda _request, _bl: None,
            normalize_live_principal_fn=lambda user, **_kwargs: user,
            get_logger_only_fn=lambda: object(),
            auth_tables_available_fn=lambda _bl: True,
            get_user_by_session_token_fn=lambda _bl, _token: None,
            local_auth_bootstrap_required_fn=lambda _bl=None: False,
            auth_account_tables_available_fn=lambda _bl: False,
            roles_intersect_fn=roles_intersect,
            is_registry_read_route_fn=lambda _path: False,
            is_self_service_auth_write_route_fn=lambda _path: False,
            csrf_request_valid_fn=lambda _request: True,
            auth_cookie_name="session",
            auth_unsafe_methods={"POST", "PUT", "PATCH", "DELETE"},
            auth_admin_roles={"admin"},
            auth_write_roles={"admin", "operator"},
            err_database_not_configured="Database not configured",
            err_auth_tables_not_available="Auth tables unavailable",
            err_authentication_required="Authentication required",
            err_account_disabled="Account is disabled",
            err_admin_role_required="Admin role required",
            err_operator_role_required="Operator role required",
            path_bootstrap="/bootstrap",
            path_login="/login",
            load_role_permissions_fn=lambda _bl: SYSTEM_ROLE_PERMISSIONS,
        )
    )

    assert response.status_code == 503
    assert b"Authentication is not configured" in response.body


@pytest.mark.parametrize(
    ("method", "path", "mounted", "status"),
    [
        ("GET", "/api/projects", True, 204),
        ("GET", "/api/modules/acme.ledger/exports", True, 204),
        ("GET", "/api/modules/acme.ledger/entries", True, 403),
        ("POST", "/api/modules/acme.ledger/exports", True, 403),
        ("POST", "/api/modules/acme.ledger/exports", False, 204),
    ],
)
def test_explicit_auth_disabled_override_still_requires_rules_for_mounted_module_routes(
    method, path, mounted, status, monkeypatch
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("FS_AUTH_ALLOW_DISABLED", "1")

    registry = ModuleRoutePermissionRegistry()
    registry.register("acme.ledger", methods=("GET",), pattern="exports", permission="jobs.read")

    async def _call_next(_request: Request) -> Response:
        return Response(status_code=204)

    response = asyncio.run(
        auth_http_runtime.local_auth_middleware(
            _request(path, method=method, headers=[]),
            _call_next,
            local_auth_enabled_fn=lambda: False,
            external_auth_enabled=False,
            is_public_auth_path_fn=lambda _path: False,
            route_registered_fn=lambda _path, _method: mounted,
            request_principal_resolver_fn=lambda _request, _bl: None,
            normalize_live_principal_fn=lambda user, **_kwargs: user,
            get_logger_only_fn=lambda: object(),
            auth_tables_available_fn=lambda _bl: True,
            get_user_by_session_token_fn=lambda _bl, _token: None,
            local_auth_bootstrap_required_fn=lambda _bl=None: False,
            auth_account_tables_available_fn=lambda _bl: False,
            roles_intersect_fn=roles_intersect,
            is_registry_read_route_fn=lambda _path: False,
            is_self_service_auth_write_route_fn=lambda _path: False,
            csrf_request_valid_fn=lambda _request: True,
            auth_cookie_name="session",
            auth_unsafe_methods={"POST", "PUT", "PATCH", "DELETE"},
            auth_admin_roles={"admin"},
            auth_write_roles={"admin", "operator"},
            err_database_not_configured="Database not configured",
            err_auth_tables_not_available="Auth tables unavailable",
            err_authentication_required="Authentication required",
            err_account_disabled="Account is disabled",
            err_admin_role_required="Admin role required",
            err_operator_role_required="Operator role required",
            path_bootstrap="/bootstrap",
            path_login="/login",
            load_role_permissions_fn=lambda _bl: SYSTEM_ROLE_PERMISSIONS,
            contributed_route_rules_fn=registry.rules,
        )
    )

    assert response.status_code == status


def test_email_change_self_service_route_allows_local_viewer_without_operator_role() -> None:
    path = "/api/users/me/email-change/request"
    captured: dict[str, object] = {}

    async def _call_next(request: Request) -> Response:
        captured["auth_user"] = request.state.auth_user
        return Response(status_code=204)

    response = asyncio.run(
        auth_http_runtime.local_auth_middleware(
            _request(path),
            _call_next,
            local_auth_enabled_fn=lambda: True,
            external_auth_enabled=False,
            is_public_auth_path_fn=lambda _path: False,
            route_registered_fn=lambda _path, _method: True,
            request_principal_resolver_fn=lambda _request, _bl: None,
            normalize_live_principal_fn=lambda user, **_kwargs: ResolvedPrincipal(
                id=str(user["id"]),
                username=str(user["username"]),
                roles=list(user["roles"]),
                auth_source="local",
            ),
            get_logger_only_fn=lambda: object(),
            auth_tables_available_fn=lambda _bl: True,
            get_user_by_session_token_fn=lambda _bl, _token: {
                "id": "viewer-1",
                "username": "viewer",
                "roles": ["viewer"],
                "is_active": True,
            },
            local_auth_bootstrap_required_fn=lambda _bl=None: False,
            auth_account_tables_available_fn=lambda _bl: False,
            roles_intersect_fn=roles_intersect,
            is_registry_read_route_fn=lambda _path: False,
            is_self_service_auth_write_route_fn=lambda _path: False,
            csrf_request_valid_fn=lambda _request: True,
            auth_cookie_name="session",
            auth_unsafe_methods={"POST", "PUT", "PATCH", "DELETE"},
            auth_admin_roles={"admin"},
            auth_write_roles={"admin", "operator"},
            err_database_not_configured="Database not configured",
            err_auth_tables_not_available="Auth tables unavailable",
            err_authentication_required="Authentication required",
            err_account_disabled="Account is disabled",
            err_admin_role_required="Admin role required",
            err_operator_role_required="Operator role required",
            path_bootstrap="/bootstrap",
            path_login="/login",
            load_role_permissions_fn=lambda _bl: SYSTEM_ROLE_PERMISSIONS,
        )
    )

    assert response.status_code == 204
    assert captured["auth_user"]["roles"] == ["viewer"]


def test_pat_self_service_token_create_still_requires_command_scope(monkeypatch) -> None:
    path = "/api/auth/tokens"
    monkeypatch.setattr(
        "core.application.auth.resolve.resolve_pat_principal",
        lambda _bl, _token: {
            "id": "user-1",
            "username": "operator",
            "roles": ["operator"],
            "auth_source": "pat",
            "scopes": ["notify:dispatch"],
            "is_active": True,
        },
    )
    monkeypatch.setattr(
        "core.application.auth.resolve.resolve_machine_principal",
        lambda _bl, _token: None,
    )

    async def _call_next(_request: Request) -> Response:
        return Response(status_code=204)

    response = asyncio.run(
        auth_http_runtime.local_auth_middleware(
            _request(
                path,
                headers=[(b"authorization", b"Bearer scoped-token")],
            ),
            _call_next,
            local_auth_enabled_fn=lambda: True,
            external_auth_enabled=False,
            is_public_auth_path_fn=lambda _path: False,
            route_registered_fn=lambda _path, _method: True,
            request_principal_resolver_fn=lambda _request, _bl: None,
            normalize_live_principal_fn=lambda user, **_kwargs: ResolvedPrincipal(
                id=str(user["id"]),
                username=str(user["username"]),
                roles=list(user["roles"]),
                auth_source=str(user.get("auth_source") or "local"),
                scopes=list(user.get("scopes") or []),
            ),
            get_logger_only_fn=lambda: object(),
            auth_tables_available_fn=lambda _bl: True,
            get_user_by_session_token_fn=lambda _bl, _token: None,
            local_auth_bootstrap_required_fn=lambda _bl=None: False,
            auth_account_tables_available_fn=lambda _bl: False,
            roles_intersect_fn=roles_intersect,
            is_registry_read_route_fn=lambda _path: False,
            is_self_service_auth_write_route_fn=lambda candidate: candidate == path,
            csrf_request_valid_fn=lambda _request: True,
            auth_cookie_name="session",
            auth_unsafe_methods={"POST", "PUT", "PATCH", "DELETE"},
            auth_admin_roles={"admin"},
            auth_write_roles={"admin", "operator"},
            err_database_not_configured="Database not configured",
            err_auth_tables_not_available="Auth tables unavailable",
            err_authentication_required="Authentication required",
            err_account_disabled="Account is disabled",
            err_admin_role_required="Admin role required",
            err_operator_role_required="Operator role required",
            path_bootstrap="/bootstrap",
            path_login="/login",
            load_role_permissions_fn=lambda _bl: SYSTEM_ROLE_PERMISSIONS,
        )
    )

    assert response.status_code == 403
    assert b"Missing required token scope" in response.body


@pytest.mark.parametrize(
    "path",
    [
        "/api/auth/optional-self-service/setup",
        "/api/auth/optional-self-service/confirm",
        "/api/auth/optional-self-service/remove",
    ],
)
def test_pat_optional_self_service_routes_still_require_command_scope(
    monkeypatch,
    path: str,
) -> None:
    monkeypatch.setattr(
        "core.application.auth.resolve.resolve_pat_principal",
        lambda _bl, _token: {
            "id": "user-1",
            "username": "operator",
            "roles": ["operator"],
            "auth_source": "pat",
            "scopes": ["notify:dispatch"],
            "is_active": True,
        },
    )
    monkeypatch.setattr(
        "core.application.auth.resolve.resolve_machine_principal",
        lambda _bl, _token: None,
    )

    async def _call_next(_request: Request) -> Response:
        return Response(status_code=204)

    response = asyncio.run(
        auth_http_runtime.local_auth_middleware(
            _request(
                path,
                headers=[(b"authorization", b"Bearer scoped-token")],
            ),
            _call_next,
            local_auth_enabled_fn=lambda: True,
            external_auth_enabled=False,
            is_public_auth_path_fn=lambda _path: False,
            route_registered_fn=lambda _path, _method: True,
            request_principal_resolver_fn=lambda _request, _bl: None,
            normalize_live_principal_fn=lambda user, **_kwargs: ResolvedPrincipal(
                id=str(user["id"]),
                username=str(user["username"]),
                roles=list(user["roles"]),
                auth_source=str(user.get("auth_source") or "local"),
                scopes=list(user.get("scopes") or []),
            ),
            get_logger_only_fn=lambda: object(),
            auth_tables_available_fn=lambda _bl: True,
            get_user_by_session_token_fn=lambda _bl, _token: None,
            local_auth_bootstrap_required_fn=lambda _bl=None: False,
            auth_account_tables_available_fn=lambda _bl: False,
            roles_intersect_fn=roles_intersect,
            is_registry_read_route_fn=lambda _path: False,
            is_self_service_auth_write_route_fn=lambda candidate: candidate == path,
            csrf_request_valid_fn=lambda _request: True,
            auth_cookie_name="session",
            auth_unsafe_methods={"POST", "PUT", "PATCH", "DELETE"},
            auth_admin_roles={"admin"},
            auth_write_roles={"admin", "operator"},
            err_database_not_configured="Database not configured",
            err_auth_tables_not_available="Auth tables unavailable",
            err_authentication_required="Authentication required",
            err_account_disabled="Account is disabled",
            err_admin_role_required="Admin role required",
            err_operator_role_required="Operator role required",
            path_bootstrap="/bootstrap",
            path_login="/login",
            load_role_permissions_fn=lambda _bl: SYSTEM_ROLE_PERMISSIONS,
        )
    )

    assert response.status_code == 403
    assert b"Missing required token scope" in response.body


def test_pat_write_requires_command_scope() -> None:
    response = _run_middleware_with_principal(
        path="/api/projects",
        principal=ResolvedPrincipal(
            id="pat-1",
            username="pat",
            roles=["operator"],
            auth_source="pat",
            scopes=["notify:dispatch"],
        ),
    )

    assert response.status_code == 403
    assert b"Missing required token scope" in response.body


def test_pat_write_allows_command_scope() -> None:
    # Creating a project is configuration: an administrator's PAT (ADR 0066 amendment).
    response = _run_middleware_with_principal(
        path="/api/projects",
        principal=ResolvedPrincipal(
            id="pat-1",
            username="pat",
            roles=["admin"],
            auth_source="pat",
            scopes=["command:*"],
        ),
    )

    assert response.status_code == 204


def test_machine_notification_dispatch_allows_notify_scope() -> None:
    response = _run_middleware_with_principal(
        path="/api/projects/7/notifications/dispatch",
        principal=ResolvedPrincipal(
            id="svc-1",
            username="svc",
            roles=["operator"],
            auth_source="machine",
            principal_type="service_account",
            scopes=["notify:dispatch"],
        ),
    )

    assert response.status_code == 204


def test_machine_external_agent_route_allows_matching_agent_scope() -> None:
    response = _run_middleware_with_principal(
        path="/api/external-agents/claim",
        principal=ResolvedPrincipal(
            id="svc-1",
            username="svc",
            roles=["operator"],
            auth_source="machine",
            principal_type="service_account",
            scopes=["agent:claim"],
        ),
    )

    assert response.status_code == 204


def test_machine_external_agent_route_rejects_wrong_agent_scope() -> None:
    response = _run_middleware_with_principal(
        path="/api/external-agents/claim",
        principal=ResolvedPrincipal(
            id="svc-1",
            username="svc",
            roles=["operator"],
            auth_source="machine",
            principal_type="service_account",
            scopes=["agent:heartbeat"],
        ),
    )

    assert response.status_code == 403
    assert b"Missing required token scope" in response.body


def test_machine_admin_route_requires_admin_scope_even_for_admin_role() -> None:
    response = _run_middleware_with_principal(
        path="/api/preview",
        method="GET",
        principal=ResolvedPrincipal(
            id="svc-1",
            username="svc",
            roles=["admin"],
            auth_source="machine",
            principal_type="service_account",
            scopes=["command:*"],
        ),
    )

    assert response.status_code == 403
    assert b"Missing required token scope" in response.body


@pytest.mark.parametrize(
    "path,method",
    [
        ("/api/auth/users", "GET"),
        ("/api/auth/users", "POST"),
        ("/api/auth/users/77", "PUT"),
        ("/api/auth/accounts", "GET"),
        ("/api/auth/accounts", "POST"),
        ("/api/auth/accounts/acc-1/disable", "POST"),
        ("/api/model-providers", "POST"),
        ("/api/model-providers/provider-1", "PUT"),
        ("/api/model-providers/provider-1", "DELETE"),
    ],
)
def test_auth_admin_routes_require_admin_all_token_scope(path: str, method: str) -> None:
    assert is_admin_only_route(path, method) is True

    response = _run_middleware_with_principal(
        path=path,
        method=method,
        principal=ResolvedPrincipal(
            id="pat-1",
            username="admin-pat",
            roles=["admin"],
            auth_source="pat",
            scopes=["command:*"],
        ),
    )

    assert response.status_code == 403
    assert b"Missing required token scope" in response.body


@pytest.mark.parametrize(
    "path",
    [
        "/api/projects/proj-1/workflows/weekly_digest/contract",
        "/api/projects/proj-1/workflows/weekly_digest/validate",
        "/api/projects/proj-1/workflows/weekly_digest/suggestions",
    ],
)
def test_project_workflow_diagnostics_are_not_admin_only(path: str) -> None:
    # Read-only project workflow diagnostics are operator/viewer-readable for parity
    # with workflow-catalog / workflow-entrypoints (which are not admin-only).
    assert is_admin_only_route(path) is False


@pytest.mark.parametrize(
    "path",
    [
        "/api/projects/proj-1/workflows",  # PUT bindings (write) stays admin
        "/api/projects/proj-1/providers/openai",  # provider mgmt stays admin
    ],
)
def test_project_workflow_writes_and_providers_stay_admin_only(path: str) -> None:
    assert is_admin_only_route(path, "PUT") is True


@pytest.mark.parametrize(
    "path",
    [
        "/api/workflows",
        "/api/workflows/weekly_digest",
        "/api/workflows/weekly_digest/contract",
    ],
)
def test_global_workflow_catalog_is_not_admin_only(path: str) -> None:
    # The global workflow registry catalog is operator-readable via the registry-read
    # gate, not admin-only. Keeping it out of the admin-only list is what lets
    # operators load the catalog (writes are still admin via the registry-write gate).
    assert is_admin_only_route(path) is False


def test_operator_can_read_global_workflow_catalog() -> None:
    response = _run_middleware_with_principal(
        path="/api/workflows",
        method="GET",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="op-1", username="operator", roles=["operator"], auth_source="session"
        ),
    )
    assert response.status_code == 204


def test_viewer_cannot_read_global_workflow_catalog() -> None:
    response = _run_middleware_with_principal(
        path="/api/workflows",
        method="GET",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="vw-1", username="viewer", roles=["viewer"], auth_source="session"
        ),
    )
    assert response.status_code == 403
    assert b"Operator role required" in response.body


def test_viewer_cannot_read_extension_archive_lifecycle_capability() -> None:
    response = _run_middleware_with_principal(
        path="/api/extensions/capabilities/archive-lifecycle",
        method="GET",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="vw-1", username="viewer", roles=["viewer"], auth_source="session"
        ),
    )

    assert response.status_code == 403
    assert b"Operator role required" in response.body


@pytest.mark.parametrize(
    "path",
    [
        "/api/extensions/fixture.extension",
        "/api/extensions/fixture.extension/compiled-manifest",
    ],
)
@pytest.mark.parametrize("role", ["admin", "operator", "viewer"])
def test_authenticated_roles_can_read_exact_extension_detail(path: str, role: str) -> None:
    response = _run_middleware_with_principal(
        path=path,
        method="GET",
        registry_read=True,
        principal=ResolvedPrincipal(
            id=f"{role}-1", username=role, roles=[role], auth_source="session"
        ),
    )

    assert response.status_code == 204


@pytest.mark.parametrize(
    "path",
    [
        "/api/extensions/fixture.extension",
        "/api/extensions/fixture.extension/compiled-manifest",
    ],
)
def test_anonymous_cannot_read_exact_extension_detail(path: str) -> None:
    response = _run_middleware_with_principal(
        path=path,
        method="GET",
        registry_read=True,
        principal=None,
    )

    assert response.status_code == 401
    assert b"Authentication required" in response.body


@pytest.mark.parametrize(
    "path",
    [
        "/api/extensions",
        "/api/extensions/marketplace",
        "/api/extensions/fixture.extension/preview",
        "/api/extensions/fixture.extension/callbacks",
        "/api/extensions/fixture.extension/uninstall-plan",
    ],
)
def test_viewer_cannot_read_extension_admin_surfaces(path: str) -> None:
    response = _run_middleware_with_principal(
        path=path,
        method="GET",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="viewer-1", username="viewer", roles=["viewer"], auth_source="session"
        ),
    )

    assert response.status_code == 403
    assert b"Operator role required" in response.body


def test_operator_cannot_write_global_workflow_catalog() -> None:
    response = _run_middleware_with_principal(
        path="/api/workflows",
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="op-1", username="operator", roles=["operator"], auth_source="session"
        ),
    )
    assert response.status_code == 403
    assert b"Admin role required" in response.body


@pytest.mark.parametrize(
    "path",
    [
        "/api/extensions/fixture.extension/callbacks/updates",
        "/api/extensions/fixture.extension/callbacks/registration-1/rotate",
        "/api/extensions/fixture.extension/callbacks/registration-1/status",
    ],
)
@pytest.mark.parametrize(("role", "expected"), [("admin", 204), ("operator", 403)])
def test_admins_write_exact_extension_callback_routes(path: str, role: str, expected: int) -> None:
    # Registering a connection's callback is configuration (ADR 0066 amendment).
    response = _run_middleware_with_principal(
        path=path,
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id=f"{role}-1", username=role, roles=[role], auth_source="session"
        ),
    )

    assert response.status_code == expected


def test_operator_can_invoke_exact_project_scoped_extension_action_route() -> None:
    response = _run_middleware_with_principal(
        path="/api/extensions/fixture.extension/action/test_runtime_connection",
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="op-1", username="operator", roles=["operator"], auth_source="session"
        ),
    )

    assert response.status_code == 204


def test_viewer_cannot_invoke_exact_project_scoped_extension_action_route() -> None:
    response = _run_middleware_with_principal(
        path="/api/extensions/fixture.extension/action/test_runtime_connection",
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="viewer-1", username="viewer", roles=["viewer"], auth_source="session"
        ),
    )

    assert response.status_code == 403
    assert b"Operator role required" in response.body


@pytest.mark.parametrize(
    ("scopes", "expected_status"),
    [
        (["projects.write"], 204),
        (["command:*"], 204),
        (["notify:dispatch"], 403),
    ],
)
def test_operator_pat_extension_action_requires_project_or_command_scope(
    scopes: list[str], expected_status: int
) -> None:
    response = _run_middleware_with_principal(
        path="/api/extensions/fixture.extension/action/test_runtime_connection",
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="pat-1",
            username="operator-pat",
            roles=["operator"],
            auth_source="pat",
            scopes=scopes,
        ),
    )

    assert response.status_code == expected_status


@pytest.mark.parametrize(
    ("role", "expected_status"), [("admin", 204), ("operator", 204), ("viewer", 403)]
)
def test_extension_query_route_follows_the_action_role_rule(
    role: str, expected_status: int
) -> None:
    """ADR 0067: a query may spend a connection's credentials, like an action."""
    response = _run_middleware_with_principal(
        path="/api/extensions/acme.notifier/query/list_channels",
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id=f"{role}-1", username=role, roles=[role], auth_source="session"
        ),
    )

    assert response.status_code == expected_status
    if expected_status == 403:
        assert b"Operator role required" in response.body


@pytest.mark.parametrize(
    ("scopes", "expected_status"),
    [
        (["projects.write"], 204),
        (["projects:*"], 204),
        (["command:*"], 204),
        (["registry.read"], 403),
        (["notify:dispatch"], 403),
    ],
)
def test_operator_pat_extension_query_needs_the_scopes_of_an_action_write(
    scopes: list[str], expected_status: int
) -> None:
    response = _run_middleware_with_principal(
        path="/api/extensions/acme.notifier/query/list_channels",
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="pat-1",
            username="operator-pat",
            roles=["operator"],
            auth_source="pat",
            scopes=scopes,
        ),
    )

    assert response.status_code == expected_status
    if expected_status == 403:
        assert b"Missing required token scope" in response.body


def test_extension_query_route_near_miss_remains_admin_only() -> None:
    response = _run_middleware_with_principal(
        path="/api/extensions/acme.notifier/query/list_channels/extra",
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="operator-1", username="operator", roles=["operator"], auth_source="session"
        ),
    )

    assert response.status_code == 403
    assert b"Admin role required" in response.body


def test_extension_action_route_near_miss_remains_admin_only() -> None:
    response = _run_middleware_with_principal(
        path="/api/extensions/fixture.extension/action/test_runtime_connection/extra",
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="op-1", username="operator", roles=["operator"], auth_source="session"
        ),
    )

    assert response.status_code == 403
    assert b"Admin role required" in response.body


@pytest.mark.parametrize(
    "path",
    [
        "/api/extensions/fixture.extension/callbacks/updates",
        "/api/extensions/fixture.extension/callbacks/registration-1/rotate",
        "/api/extensions/fixture.extension/callbacks/registration-1/status",
    ],
)
def test_viewer_cannot_write_extension_callback_routes(path: str) -> None:
    response = _run_middleware_with_principal(
        path=path,
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="viewer-1", username="viewer", roles=["viewer"], auth_source="session"
        ),
    )

    assert response.status_code == 403
    # Callbacks are a connection's configuration: admin (ADR 0066 amendment).
    assert b"Admin role required" in response.body


def test_admin_pat_can_write_project_callback_with_project_scope() -> None:
    response = _run_middleware_with_principal(
        path="/api/extensions/fixture.extension/callbacks/updates",
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="pat-1",
            username="admin-pat",
            roles=["admin"],
            auth_source="pat",
            scopes=["projects.write"],
        ),
    )

    assert response.status_code == 204


def test_operator_pat_cannot_write_project_callback_with_unrelated_scope() -> None:
    response = _run_middleware_with_principal(
        path="/api/extensions/fixture.extension/callbacks/updates",
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="pat-1",
            username="operator-pat",
            roles=["operator"],
            auth_source="pat",
            scopes=["notify:dispatch"],
        ),
    )

    assert response.status_code == 403
    assert b"Missing required token scope" in response.body


def test_callback_write_near_miss_remains_admin_only() -> None:
    response = _run_middleware_with_principal(
        path="/api/extensions/fixture.extension/callbacks/updates/delete",
        method="POST",
        registry_read=True,
        principal=ResolvedPrincipal(
            id="op-1", username="operator", roles=["operator"], auth_source="session"
        ),
    )

    assert response.status_code == 403
    assert b"Admin role required" in response.body


def test_auth_admin_routes_allow_admin_all_token_scope() -> None:
    path = "/api/auth/accounts"
    assert is_admin_only_route(path, "POST") is True

    response = _run_middleware_with_principal(
        path=path,
        method="POST",
        principal=ResolvedPrincipal(
            id="pat-1",
            username="admin-pat",
            roles=["admin"],
            auth_source="pat",
            scopes=["admin:all"],
        ),
    )

    assert response.status_code == 204


@pytest.mark.parametrize(
    "path",
    [
        "/api/extensions/descriptors/import/file",
        "/api/extensions/descriptors/import/url",
        "/api/extensions/runtime/token",
    ],
)
def test_extension_lifecycle_routes_are_admin_only(path: str) -> None:
    # FS-DEEP-CAND-042/043/044: these lifecycle/runtime routes must be matched
    # by an admin-only middleware pattern (operators are rejected at the gate).
    assert is_admin_only_route(path, "POST") is True


@pytest.mark.parametrize(
    "path",
    [
        "/api/extensions",
        "/api/extensions/fixture.extension/invoke",
        "/api/extensions/fixture.extension/action/toggle_route",
        "/api/extensions/fixture.extension/query/list",
        "/api/extensions/install",
        "/api/extensions/scan",
    ],
)
def test_operator_reachable_extension_routes_are_not_admin_only(path: str) -> None:
    # The new lifecycle patterns must NOT over-gate operator-reachable extension
    # routes (invoke/action/query/list/install/scan stay non-admin at the route
    # layer; their own service-layer scope checks apply).
    assert is_admin_only_route(path, "POST") is False


@pytest.mark.parametrize(
    "path",
    [
        # FS-DEEP-CAND-017: watchdog recovery (kill/retry) is destructive.
        "/api/watchdog/jobs/job-123/recover",
        "/api/watchdog/jobs/abc-def/recover",
    ],
)
def test_watchdog_recover_routes_are_admin_only(path: str) -> None:
    assert is_admin_only_route(path, "POST") is True


@pytest.mark.parametrize(
    "path",
    [
        # The read-only watchdog scan (GET) stays operator-readable; only the POST
        # recover mutation is admin-gated.
        "/api/watchdog/jobs/scan",
    ],
)
def test_watchdog_scan_read_route_is_not_admin_only(path: str) -> None:
    assert is_admin_only_route(path) is False


def test_machine_jobs_read_requires_jobs_read_scope() -> None:
    response = _run_middleware_with_principal(
        path="/api/jobs",
        method="GET",
        principal=ResolvedPrincipal(
            id="svc-1",
            username="svc",
            roles=["operator"],
            auth_source="machine",
            principal_type="service_account",
            scopes=["mcp:use"],
        ),
    )

    assert response.status_code == 403
    assert b"Missing required token scope" in response.body


def test_machine_jobs_read_allows_jobs_read_scope() -> None:
    response = _run_middleware_with_principal(
        path="/api/jobs",
        method="GET",
        principal=ResolvedPrincipal(
            id="svc-1",
            username="svc",
            roles=["operator"],
            auth_source="machine",
            principal_type="service_account",
            scopes=["jobs.read"],
        ),
    )

    assert response.status_code == 204


def _pat(*, roles: list[str], scopes: list[str]) -> ResolvedPrincipal:
    return ResolvedPrincipal(
        id="user-1", username="owner", roles=roles, auth_source="pat", scopes=scopes
    )


@pytest.mark.parametrize("scope,expected", [("workflows.write", 204), ("jobs.write", 403)])
def test_direct_workflow_launch_requires_workflow_write_scope(scope, expected):
    response = _run_middleware_with_principal(
        path="/api/workflow-runs",
        method="POST",
        principal=_pat(roles=["operator"], scopes=[scope]),
    )
    assert response.status_code == expected


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/projects"),
        ("PUT", "/api/projects/p1"),
        ("PUT", "/api/projects/p1/policy"),
        ("PUT", "/api/projects/p1/workflows"),
    ],
)
def test_a_ui_token_with_projects_write_configures_a_project(method, path) -> None:
    """T1 acceptance: PUT .../workflows still answered 403 "Missing required token
    scope" -- the path is admin-only, and the admin branch ran before projects.write.
    Through the middleware, with the route flags the application computes."""
    from core.infrastructure.runtime.http_app_auth_runtime import (
        _is_registry_read_route,
    )

    response = _run_middleware_with_principal(
        path=path,
        method=method,
        principal=_pat(roles=["admin"], scopes=["projects.write"]),
        registry_read=bool(_is_registry_read_route(path)),
    )

    assert response.status_code == 204


def test_linking_workflows_stays_an_administrators_whatever_the_scope() -> None:
    """projects.write lets an administrator delegate it, never an operator do it."""
    response = _run_middleware_with_principal(
        path="/api/projects/p1/workflows",
        method="PUT",
        principal=_pat(roles=["operator"], scopes=["projects.write"]),
    )

    assert response.status_code == 403
    assert b"Admin role required" in response.body


@pytest.mark.parametrize("role", ["viewer", "operator"])
def test_authoring_validate_allows_current_workflow_read_roles_with_read_token(role):
    response = _run_middleware_with_principal(
        path="/api/projects/p1/workflow-authoring/validate",
        principal=_pat(roles=[role], scopes=["workflows.read"]),
    )
    assert response.status_code == 204


@pytest.mark.parametrize(
    "roles,scopes,expected",
    [
        (["admin"], ["admin:all"], 204),
        (["admin"], ["workflows.write"], 403),
        (["operator"], ["admin:all"], 403),
    ],
)
def test_authoring_save_requires_both_current_admin_role_and_scope(roles, scopes, expected):
    for path in (
        "/api/projects/p1/workflow-authoring/drafts",
        "/api/projects/p1/workflow-imports",
    ):
        response = _run_middleware_with_principal(
            path=path,
            principal=_pat(roles=roles, scopes=scopes),
        )
        assert response.status_code == expected, path


@pytest.mark.parametrize(
    "path,method",
    [
        ("/api/projects/p1/workflow-authoring/validate/extra", "POST"),
        ("/api/projects/p1/workflow-authoring/validate", "PUT"),
    ],
)
def test_authoring_validate_near_misses_do_not_skip_write_role_gate(path, method):
    response = _run_middleware_with_principal(
        path=path,
        method=method,
        principal=_pat(roles=["viewer"], scopes=["admin:all"]),
    )
    assert response.status_code == 403


@pytest.mark.parametrize("csrf_valid,expected", [(False, 403), (True, 204)])
def test_authoring_read_post_preserves_cookie_csrf_enforcement(csrf_valid, expected):
    response = _run_middleware_with_principal(
        path="/api/projects/p1/workflow-authoring/validate",
        cookie_auth=True,
        csrf_valid=csrf_valid,
        principal=ResolvedPrincipal(
            id="viewer", username="viewer", roles=["viewer"], auth_source="local"
        ),
    )
    assert response.status_code == expected
    if not csrf_valid:
        assert b"CSRF validation failed" in response.body


@pytest.mark.parametrize(
    "method,suffix,allowed_scope",
    [
        ("GET", "", "projects.read"),
        ("POST", "/effect/resolution", "projects.write"),
    ],
)
def test_direct_effect_recovery_routes_use_project_token_scopes(method, suffix, allowed_scope):
    principal = ResolvedPrincipal(
        username="operator",
        roles=["operator"],
        scopes=[allowed_scope],
        auth_source="pat",
        principal_type="operator",
    )
    response = _run_middleware_with_principal(
        path=f"/api/projects/project/extensions/install/external-effects{suffix}",
        method=method,
        principal=principal,
    )
    assert response.status_code == 204
    denied = principal.model_copy(update={"scopes": ["jobs.read"]})
    assert (
        _run_middleware_with_principal(
            path=f"/api/projects/project/extensions/install/external-effects{suffix}",
            method=method,
            principal=denied,
        ).status_code
        == 403
    )


def test_direct_effect_resolution_denies_viewers_and_invalid_csrf():
    path = "/api/projects/project/extensions/install/external-effects/effect/resolution"
    viewer = ResolvedPrincipal(
        username="viewer",
        roles=["viewer"],
        scopes=["projects.write"],
        auth_source="pat",
        principal_type="viewer",
    )
    assert _run_middleware_with_principal(path=path, principal=viewer).status_code == 403
    operator = ResolvedPrincipal(
        username="operator",
        roles=["operator"],
        scopes=["projects.write"],
        auth_source="local",
        principal_type="operator",
    )
    assert (
        _run_middleware_with_principal(
            path=path, principal=operator, cookie_auth=True, csrf_valid=False
        ).status_code
        == 403
    )


def test_near_miss_direct_resolution_path_does_not_gain_project_write_scope():
    principal = ResolvedPrincipal(
        username="operator",
        roles=["operator"],
        scopes=["projects.write"],
        auth_source="pat",
        principal_type="operator",
    )
    assert (
        _run_middleware_with_principal(
            path="/api/projects/project/extensions/install/external-effects/effect/resolution/other",
            principal=principal,
        ).status_code
        == 403
    )


@pytest.mark.parametrize(
    "role,csrf_valid,expected",
    [
        ("admin", True, 204),
        ("admin", False, 403),
        # ADR 0075: an operator starts runs from a section's form (same route).
        ("operator", True, 204),
        ("operator", False, 403),
        ("viewer", True, 403),
    ],
)
def test_builder_normal_run_keeps_cookie_csrf_and_admits_the_operator(role, csrf_valid, expected):
    from core.infrastructure.runtime.http_app_constants import _AUTH_REGISTRY_READ_PATTERNS
    from core.infrastructure.runtime.serve_request_runtime import build_path_pattern_matcher

    is_registry_read_route = build_path_pattern_matcher(patterns=_AUTH_REGISTRY_READ_PATTERNS)

    path = "/api/workflows/stock/run"
    response = _run_middleware_with_principal(
        path=path,
        cookie_auth=True,
        csrf_valid=csrf_valid,
        registry_read=is_registry_read_route(path),
        principal=ResolvedPrincipal(id="user", username="user", roles=[role], auth_source="local"),
    )
    assert response.status_code == expected


_OPERATOR = ResolvedPrincipal(
    id="op-1", username="operator", roles=["operator"], auth_source="session"
)
_VIEWER = ResolvedPrincipal(id="vw-1", username="viewer", roles=["viewer"], auth_source="session")


@pytest.mark.parametrize(
    ("principal", "expected_status"),
    [
        (
            ResolvedPrincipal(
                id="admin-1", username="admin", roles=["admin"], auth_source="session"
            ),
            204,
        ),
        (_OPERATOR, 403),
        (_VIEWER, 403),
        (None, 401),
    ],
)
def test_core_update_notice_is_an_admin_only_http_read(principal, expected_status):
    path = "/api/system/core-updates"
    assert is_admin_only_route(path)
    response = _run_middleware_with_principal(path=path, method="GET", principal=principal)
    assert response.status_code == expected_status


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/projects/proj-1/workflows/orders_sync/secret-approval"),
        ("POST", "/api/projects/proj-1/workflows/orders_sync/secret-approval"),
        ("PUT", "/api/projects/proj-1/workflows/orders_sync/secret-bindings/api_key"),
        ("DELETE", "/api/projects/proj-1/workflows/orders_sync/secret-bindings/api_key"),
    ],
)
def test_an_operator_reads_but_does_not_bind_or_approve_workflow_secrets(
    method: str, path: str
) -> None:
    # ADR 0066 amendment: binding and configuration approval are the admin's; the
    # operator still reads the approval state.
    response = _run_middleware_with_principal(path=path, method=method, principal=_OPERATOR)
    assert response.status_code == (204 if method == "GET" else 403)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/projects/proj-1/workflows/orders_sync/secret-approval"),
        ("PUT", "/api/projects/proj-1/workflows/orders_sync/secret-bindings/api_key"),
    ],
)
def test_a_viewer_cannot_bind_or_approve_workflow_secrets(method: str, path: str) -> None:
    response = _run_middleware_with_principal(path=path, method=method, principal=_VIEWER)
    assert response.status_code == 403


@pytest.mark.parametrize(
    "path",
    [
        "/api/projects/proj-1/workflows",
        "/api/projects/proj-1/workflows/orders_sync",
        "/api/projects/proj-1/workflows/orders_sync/secret-approval/extra",
        "/api/projects/proj-1/workflows/orders_sync/secret-bindings",
        "/api/projects/proj-1/workflows/orders_sync/secret-bindings/a/b",
    ],
)
def test_project_workflow_management_beside_the_secret_leaves_stays_admin_only(path: str) -> None:
    assert is_admin_only_route(path, "PUT") is True
    response = _run_middleware_with_principal(path=path, method="PUT", principal=_OPERATOR)
    assert response.status_code == 403
    assert b"Admin role required" in response.body


@pytest.mark.parametrize(
    "path",
    [
        "/api/projects/proj-1/connections/conn-1/secret-bindings/api_key",
        "/api/projects/proj-1/connections/conn-1",
        "/api/projects/proj-1/workflows/orders_sync/secret-bindings",
        "/api/projects/proj-1",
    ],
)
def test_a_person_below_admin_deletes_nothing(path: str) -> None:
    # ADR 0066 amendment: unbinding a secret is configuration too.
    response = _run_middleware_with_principal(path=path, method="DELETE", principal=_OPERATOR)
    assert response.status_code == 403


def test_only_an_admin_deletes_a_catalog_secret() -> None:
    # ADR 0066 amendment: the admin sees every consumer the delete unbinds.
    path = "/api/secrets/7c9e6679-7425-40de-944b-e07fc1f90ae7"
    assert is_admin_only_route(path, "DELETE") is False
    admin = _run_middleware_with_principal(
        path=path,
        method="DELETE",
        principal=ResolvedPrincipal(
            id="admin-1", username="admin", roles=["admin"], auth_source="session"
        ),
    )
    operator = _run_middleware_with_principal(path=path, method="DELETE", principal=_OPERATOR)
    viewer = _run_middleware_with_principal(path=path, method="DELETE", principal=_VIEWER)
    assert admin.status_code == 204
    assert operator.status_code == 403
    assert viewer.status_code == 403


@pytest.mark.parametrize(
    ("path", "error"),
    [
        # No route of the application deletes these: no permission maps them, so
        # nobody may (ADR 0076: closed by default).
        ("/api/secrets", b"No permission is defined for this route"),
        ("/api/secrets/s1/value", b"No permission is defined for this route"),
        ("/api/secrets/s1/extra", b"No permission is defined for this route"),
        ("/api/projects/proj-1/connections/conn-1", b"Admin role required"),
    ],
)
def test_deletes_beside_a_catalog_secret_stay_admin_only(path: str, error: bytes) -> None:
    response = _run_middleware_with_principal(path=path, method="DELETE", principal=_OPERATOR)
    assert response.status_code == 403
    assert error in response.body


_CATALOG_WRITES = [
    ("POST", "/api/secrets", "secrets:write"),
    ("PATCH", "/api/secrets/s1", "secrets:write"),
    ("PUT", "/api/secrets/s1/value", "secrets:write"),
    ("DELETE", "/api/secrets/s1", "secrets:write"),
    ("PUT", "/api/projects/proj-1/workflows/wf/secret-bindings/api_key", "secrets:bind"),
    ("DELETE", "/api/projects/proj-1/workflows/wf/secret-bindings/api_key", "secrets:bind"),
    ("PUT", "/api/projects/proj-1/connections/c1/secret-bindings/api_key", "secrets:bind"),
    ("DELETE", "/api/projects/proj-1/connections/c1/secret-bindings/api_key", "secrets:bind"),
]


def _catalog_pat(*scopes: str) -> ResolvedPrincipal:
    # A service account: its scope rule is unchanged by the ADR 0066 amendment. A
    # person's own token also needs the admin role for bind and delete (see
    # tests/unit/test_user_section_role_matrix.py).
    return ResolvedPrincipal(
        id="sa-1",
        username="robot",
        roles=["operator"],
        auth_source="machine",
        principal_type="service_account",
        scopes=list(scopes),
    )


@pytest.mark.parametrize(("method", "path", "scope"), _CATALOG_WRITES)
def test_one_exact_catalog_scope_is_enough_for_its_write(
    method: str, path: str, scope: str
) -> None:
    # ADR 0057: create, replace, edit and delete need exact secrets:write; bind and
    # unbind need exact secrets:bind. Nothing else rides along.
    response = _run_middleware_with_principal(
        path=path,
        method=method,
        principal=_catalog_pat(scope),
    )
    assert response.status_code == 204


@pytest.mark.parametrize(("method", "path", "scope"), _CATALOG_WRITES)
@pytest.mark.parametrize(
    "held",
    [
        ("admin:all",),
        ("secrets:*",),
        ("*:*",),
        ("command:*",),
        ("*:bind", "*:write", "projects:*"),
    ],
)
def test_no_wildcard_or_admin_scope_stands_in_for_an_exact_catalog_scope(
    method: str, path: str, scope: str, held: tuple[str, ...]
) -> None:
    response = _run_middleware_with_principal(
        path=path,
        method=method,
        principal=_catalog_pat(*held),
    )
    assert response.status_code == 403
    assert b"Missing required token scope" in response.body


@pytest.mark.parametrize(("method", "path", "scope"), _CATALOG_WRITES)
def test_the_other_catalog_scope_does_not_stand_in(method: str, path: str, scope: str) -> None:
    other = "secrets:bind" if scope == "secrets:write" else "secrets:write"
    response = _run_middleware_with_principal(
        path=path,
        method=method,
        principal=_catalog_pat(other),
    )
    assert response.status_code == 403


def _roleless_session_middleware(path: str, method: str, *, roles: list[str]) -> Response:
    """A cookie session of a person with ``roles`` in the session's account."""

    async def _call_next(_request: Request) -> Response:
        return Response(status_code=204)

    return asyncio.run(
        auth_http_runtime.local_auth_middleware(
            _request(path, method=method),
            _call_next,
            local_auth_enabled_fn=lambda: True,
            external_auth_enabled=False,
            is_public_auth_path_fn=lambda _path: False,
            route_registered_fn=lambda _path, _method: True,
            request_principal_resolver_fn=lambda _request, _bl: None,
            normalize_live_principal_fn=lambda user, **_kwargs: ResolvedPrincipal(
                id=str(user["id"]),
                username=str(user["username"]),
                roles=list(user["roles"]),
                auth_source="local",
            ),
            get_logger_only_fn=lambda: object(),
            auth_tables_available_fn=lambda _bl: True,
            get_user_by_session_token_fn=lambda _bl, _token: {
                "id": "person-1",
                "username": "invited@example.com",
                "roles": roles,
                "is_active": True,
            },
            local_auth_bootstrap_required_fn=lambda _bl=None: False,
            auth_account_tables_available_fn=lambda _bl: False,
            roles_intersect_fn=roles_intersect,
            is_registry_read_route_fn=lambda _path: False,
            is_self_service_auth_write_route_fn=lambda _path: False,
            csrf_request_valid_fn=lambda _request: True,
            auth_cookie_name="session",
            auth_unsafe_methods={"POST", "PUT", "PATCH", "DELETE"},
            auth_admin_roles={"admin"},
            auth_write_roles={"admin", "operator"},
            err_database_not_configured="Database not configured",
            err_auth_tables_not_available="Auth tables unavailable",
            err_authentication_required="Authentication required",
            err_account_disabled="Account is disabled",
            err_admin_role_required="Admin role required",
            err_operator_role_required="Operator role required",
            path_bootstrap="/bootstrap",
            path_login="/login",
            load_role_permissions_fn=lambda _bl: SYSTEM_ROLE_PERMISSIONS,
        )
    )


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/auth/invitations/preview"),
        ("POST", "/api/auth/invitations/accept"),
        ("POST", "/api/auth/invitations/decline"),
        ("POST", "/api/auth/logout"),
        ("POST", "/api/auth/switch-account"),
        ("GET", "/api/auth/me"),
        ("GET", "/api/app/bootstrap"),
    ],
)
def test_a_session_without_a_role_answers_its_invitation_and_signs_out(
    method: str, path: str
) -> None:
    """ADR 0085, P5: the minimal session of a person with a role nowhere."""
    assert _roleless_session_middleware(path, method, roles=[]).status_code == 204


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/projects"),
        ("GET", "/api/auth/oauth-grants"),
        ("POST", "/api/auth/tokens"),
        ("POST", "/api/auth/change-password"),
        ("PATCH", "/api/users/me/profile"),
        ("GET", "/api/auth/users"),
    ],
)
def test_a_session_without_a_role_is_refused_everywhere_else(method: str, path: str) -> None:
    response = _roleless_session_middleware(path, method, roles=[])

    assert response.status_code == 403
    assert json.loads(response.body) == {
        "error": "You have no role in this company. Ask its administrator.",
        "code": "no_role_in_account",
    }


def test_a_viewer_keeps_the_usual_refusal_wording() -> None:
    response = _roleless_session_middleware("/api/auth/users", "GET", roles=["viewer"])

    assert response.status_code == 403
    assert json.loads(response.body) == {"error": "Admin role required"}


def test_a_personal_token_of_a_person_without_a_role_reads_nothing() -> None:
    """No role is not a viewer (ADR 0085 §1): the token is refused, not read as one."""
    response = _run_middleware_with_principal(
        path="/api/projects",
        method="GET",
        principal=_pat(roles=[], scopes=["projects.read", "read:*"]),
    )

    assert response.status_code == 403
    assert json.loads(response.body)["code"] == "no_role_in_account"


def _run_disabled_middleware(
    *,
    path: str,
    accept: str,
    user_active: bool = True,
    account_active: bool = True,
    public_paths: frozenset[str] = frozenset({"/login"}),
    account_within_limit_fn: Any = None,
) -> tuple[Response, list[str]]:
    reached: list[str] = []

    async def _call_next(request: Request) -> Response:
        reached.append(request.url.path)
        return Response(status_code=200)

    principal = ResolvedPrincipal(
        id="user-1",
        account_id="acct-a",
        roles=["admin"],
        principal_type="user",
        auth_source="local",
        is_active=user_active,
    )
    store = type("Store", (), {"is_account_active": lambda _self, _account: account_active})()
    headers = [(b"cookie", b"session=session-token")]
    if accept:
        headers.append((b"accept", accept.encode()))
    response = asyncio.run(
        auth_http_runtime.local_auth_middleware(
            _request(path, method="GET", headers=headers),
            _call_next,
            local_auth_enabled_fn=lambda: True,
            external_auth_enabled=False,
            is_public_auth_path_fn=lambda candidate: candidate in public_paths,
            route_registered_fn=lambda _path, _method: True,
            request_principal_resolver_fn=lambda _request, _bl: None,
            normalize_live_principal_fn=lambda user, **_kwargs: user,
            get_logger_only_fn=lambda: store,
            auth_tables_available_fn=lambda _bl: True,
            get_user_by_session_token_fn=lambda _bl, token: (
                principal if token == "session-token" else None
            ),
            local_auth_bootstrap_required_fn=lambda _bl=None: False,
            auth_account_tables_available_fn=lambda _bl: True,
            roles_intersect_fn=roles_intersect,
            is_registry_read_route_fn=lambda _path: False,
            is_self_service_auth_write_route_fn=lambda _path: False,
            csrf_request_valid_fn=lambda _request: True,
            auth_cookie_name="session",
            auth_unsafe_methods={"POST", "PUT", "PATCH", "DELETE"},
            auth_admin_roles={"admin"},
            auth_write_roles={"admin", "operator"},
            err_database_not_configured="Database not configured",
            err_auth_tables_not_available="Auth tables unavailable",
            err_authentication_required="Authentication required",
            err_account_disabled="Account is disabled",
            err_admin_role_required="Admin role required",
            err_operator_role_required="Operator role required",
            path_bootstrap="/bootstrap",
            path_login="/login",
            load_role_permissions_fn=lambda _bl: SYSTEM_ROLE_PERMISSIONS,
            account_within_limit_fn=account_within_limit_fn,
        )
    )
    return response, reached


_BROWSER_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"


@pytest.mark.parametrize(
    ("user_active", "account_active", "code"),
    [(False, True, "user_disabled"), (True, False, "account_disabled")],
)
def test_a_disabled_person_or_company_opening_a_page_goes_to_sign_in_with_the_reason(
    user_active: bool, account_active: bool, code: str
) -> None:
    response, reached = _run_disabled_middleware(
        path="/settings",
        accept=_BROWSER_ACCEPT,
        user_active=user_active,
        account_active=account_active,
    )

    assert response.status_code == 302
    assert response.headers["location"] == f"/login?flash={code}"
    assert reached == []


@pytest.mark.parametrize(
    ("path", "accept"),
    [
        ("/api/projects", _BROWSER_ACCEPT),
        ("/api/projects", "application/json"),
        ("/settings", "application/json"),
        ("/settings", ""),
    ],
)
@pytest.mark.parametrize(("user_active", "account_active"), [(False, True), (True, False)])
def test_a_disabled_person_or_company_keeps_the_json_refusal_outside_page_loads(
    path: str, accept: str, user_active: bool, account_active: bool
) -> None:
    response, reached = _run_disabled_middleware(
        path=path, accept=accept, user_active=user_active, account_active=account_active
    )

    assert response.status_code == 403
    assert json.loads(response.body) == {"error": "Account is disabled"}
    assert reached == []


@pytest.mark.parametrize(("user_active", "account_active"), [(False, True), (True, False)])
def test_the_sign_in_page_opens_for_a_disabled_session_without_another_redirect(
    user_active: bool, account_active: bool
) -> None:
    response, reached = _run_disabled_middleware(
        path="/login",
        accept=_BROWSER_ACCEPT,
        user_active=user_active,
        account_active=account_active,
    )

    assert response.status_code == 200
    assert reached == ["/login"]


# --- an active company over the account limit (ADR 0082 §13) -------------------------


def test_an_active_company_over_the_account_limit_opening_a_page_goes_to_sign_in() -> None:
    checked: list[str] = []

    def over_limit(_bl: Any, account_id: str) -> bool:
        checked.append(account_id)
        return False

    response, reached = _run_disabled_middleware(
        path="/settings", accept=_BROWSER_ACCEPT, account_within_limit_fn=over_limit
    )

    assert response.status_code == 302
    assert response.headers["location"] == "/login?flash=account_disabled"
    assert reached == []
    assert checked == ["acct-a"]


@pytest.mark.parametrize(
    ("path", "accept"),
    [("/api/projects", "application/json"), ("/api/projects", _BROWSER_ACCEPT)],
)
def test_an_active_company_over_the_account_limit_is_refused_like_a_disabled_one(
    path: str, accept: str
) -> None:
    response, reached = _run_disabled_middleware(
        path=path, accept=accept, account_within_limit_fn=lambda _bl, _account: False
    )

    assert response.status_code == 403
    assert json.loads(response.body) == {"error": "Account is disabled"}
    assert reached == []


def test_a_company_within_the_limit_or_an_unknown_answer_keeps_working() -> None:
    def failing(_bl: Any, _account: str) -> bool:
        raise RuntimeError("limit unavailable")

    within, reached_within = _run_disabled_middleware(
        path="/api/projects",
        accept="application/json",
        account_within_limit_fn=lambda _bl, _account: True,
    )
    unknown, reached_unknown = _run_disabled_middleware(
        path="/api/projects", accept="application/json", account_within_limit_fn=failing
    )

    assert within.status_code == 200 and reached_within == ["/api/projects"]
    # A failing limit check never locks the company out.
    assert unknown.status_code == 200 and reached_unknown == ["/api/projects"]


def test_the_sign_in_page_opens_for_a_company_over_the_account_limit() -> None:
    response, reached = _run_disabled_middleware(
        path="/login",
        accept=_BROWSER_ACCEPT,
        account_within_limit_fn=lambda _bl, _account: False,
    )

    assert response.status_code == 200
    assert reached == ["/login"]


def test_the_sign_in_redirect_carries_the_reason_beside_a_return_path() -> None:
    assert (
        auth_http_runtime._login_redirect_target("/login", next_path="", flash="user_disabled")
        == "/login?flash=user_disabled"
    )
    assert (
        auth_http_runtime._login_redirect_target("/login", next_path="/settings")
        == "/login?next=%2Fsettings"
    )
    assert auth_http_runtime._login_redirect_target("/login", next_path="//evil") == "/login"
