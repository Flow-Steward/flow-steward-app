"""ADR 0076 §4: ``tools/list`` shows the tools the caller's role allows in the token's account.

Discovery is presentation only; the application API still decides every call.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest

from core.application.auth.effective_permissions import effective_permissions
from core.application.auth.permissions import ALL_PERMISSION_KEYS, SYSTEM_ROLE_PERMISSIONS
from core.entrypoints.api.auth_users_introspection import (
    introspection_payload,
    mcp_target_permissions,
)
from core.entrypoints.mcp.server_api_auth import AppApiTokenVerifier
from core.entrypoints.mcp.server_discovery import (
    McpToolDiscoveryMiddleware,
    visible_mcp_tool_names,
)
from core.entrypoints.mcp.server_tool_scopes import MCP_TOOL_SCOPES, tool_allowed_for_permissions
from tests.unit.test_route_permission_parity import middleware_decision

PERMISSIONS_PATH = "/api/auth/introspect"
ALL_TOOLS = sorted(MCP_TOOL_SCOPES)


@pytest.fixture(autouse=True)
def _configured_mcp_forward_secret(monkeypatch):
    monkeypatch.setenv("FS_MCP_FORWARD_SECRET", "f" * 40)


def _role_keys(role: str) -> list[str]:
    person = {"id": f"{role}-1", "username": role, "roles": [role], "auth_source": "local"}
    return sorted(
        effective_permissions(person, role_permissions=SYSTEM_ROLE_PERMISSIONS).permissions
    )


def _request(state: object) -> Any:
    """A stand-in request carrying only ``state``."""
    return cast(Any, SimpleNamespace(state=state))


def _introspection(permissions: list[str] | None) -> dict:
    principal: dict = {
        "id": "u-1",
        "account_id": "account-a",
        "principal_type": "user",
        "scopes": ["admin:all"],
    }
    if permissions is not None:
        principal["permissions"] = permissions
    return {"active": True, "principal": principal}


class _FakeApi:
    """The app's introspection route, answering per bearer; counts calls per bearer."""

    def __init__(self, by_bearer: dict[str, object]) -> None:
        self.by_bearer = by_bearer
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == PERMISSIONS_PATH
        bearer = request.headers["Authorization"].removeprefix("Bearer ")
        self.calls.append(bearer)
        answer = self.by_bearer.get(bearer)
        if isinstance(answer, int):
            return httpx.Response(answer, json={"error": "nope"})
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(200, json=answer)

    def verifier(self):
        return AppApiTokenVerifier(
            base_url="http://fs-app", transport=httpx.MockTransport(self.handler)
        )

    def verify(self, bearer: str):
        return asyncio.run(self.verifier().verify_token(bearer))

    def middleware(self, *, targets=True):
        if targets:
            for payload in self.by_bearer.values():
                if isinstance(payload, dict):
                    payload.setdefault(
                        "mcp_target_permissions",
                        {
                            kind: sorted(ALL_PERMISSION_KEYS)
                            for kind in ("project", "workflow", "launch")
                        },
                    )
        return McpToolDiscoveryMiddleware(
            auth_enabled=True, load_target_permissions=self.verifier().discovery_target_permissions
        )


def _list_tools(monkeypatch, middleware, *, access_token) -> list[str]:
    from mcp.types import ListToolsResult, Tool

    monkeypatch.setattr(
        "mcp.server.auth.middleware.auth_context.get_access_token",
        lambda: access_token,
    )
    result = ListToolsResult(
        tools=[Tool.model_validate({"name": name, "inputSchema": {}}) for name in ALL_TOOLS]
    )

    async def _next(_ctx):
        return result

    listed = asyncio.run(middleware(SimpleNamespace(method="tools/list"), _next))
    return sorted(tool.name for tool in listed.tools)


@pytest.mark.parametrize("role", ["viewer", "operator", "admin"])
def test_a_role_sees_exactly_the_tools_its_permissions_allow(monkeypatch, role) -> None:
    keys = _role_keys(role)
    api = _FakeApi({f"tok-{role}": _introspection(keys)})
    middleware = api.middleware()

    listed = _list_tools(monkeypatch, middleware, access_token=api.verify(f"tok-{role}"))

    expected = sorted(tool for tool in ALL_TOOLS if tool_allowed_for_permissions(tool, set(keys)))
    assert listed == expected
    if role == "admin":
        assert listed == ALL_TOOLS
    else:
        assert listed != ALL_TOOLS


def test_viewer_list_is_narrower_than_operator_list_which_is_narrower_than_admin() -> None:
    def allowed(role: str) -> set[str]:
        keys = set(_role_keys(role))
        return {tool for tool in ALL_TOOLS if tool_allowed_for_permissions(tool, keys)}

    assert allowed("viewer") < allowed("operator") < allowed("admin")
    assert "job_cancel" not in allowed("viewer")
    assert "job_list" in allowed("viewer")


def test_role_filter_applies_after_the_token_scope_filter(monkeypatch) -> None:
    payload = _introspection(_role_keys("admin"))
    payload["principal"]["scopes"] = ["jobs.read"]
    api = _FakeApi({"tok": payload})
    middleware = api.middleware()

    listed = _list_tools(monkeypatch, middleware, access_token=api.verify("tok"))

    scoped_tools = visible_mcp_tool_names(["jobs.read"], auth_enabled=True)
    assert "project_jobs" in scoped_tools
    assert listed == sorted(scoped_tools - {"project_jobs"})
    assert api.calls == ["tok"]


def test_the_token_account_role_decides_not_the_persons_other_accounts(monkeypatch) -> None:
    """Admin in account B, viewer in account A: a token bound to A lists the viewer's tools.

    The app resolves the acting account's role for the bearer (ADR 0085); its
    introspection of the A token carries the viewer's keys, and discovery follows it.
    """
    viewer_in_a = {"id": "p-1", "username": "pat", "roles": ["viewer"], "account_id": "acc-a"}
    viewer_in_a.update(auth_source="pat", scopes=["admin:all"])
    allowed, state = middleware_decision(PERMISSIONS_PATH, "GET", viewer_in_a, public=False)
    assert allowed
    a_payload = introspection_payload(_request(state), cast(Any, state).auth_user)
    assert a_payload["principal"]["account_id"] == "acc-a"
    assert a_payload["principal"]["permissions"] == _role_keys("viewer")

    api = _FakeApi(
        {"tok-account-a": a_payload, "tok-account-b": _introspection(_role_keys("admin"))}
    )
    middleware = api.middleware()

    in_a = _list_tools(monkeypatch, middleware, access_token=api.verify("tok-account-a"))
    in_b = _list_tools(monkeypatch, middleware, access_token=api.verify("tok-account-b"))

    viewer_keys = set(_role_keys("viewer"))
    assert in_a == sorted(t for t in ALL_TOOLS if tool_allowed_for_permissions(t, viewer_keys))
    assert in_b == ALL_TOOLS


def test_a_principal_without_role_permissions_uses_scopes_and_target_evidence(monkeypatch) -> None:
    """Service accounts are not role based: introspection carries no permission keys."""
    api = _FakeApi({"sa-token": _introspection(None)})
    middleware = api.middleware()

    listed = _list_tools(monkeypatch, middleware, access_token=api.verify("sa-token"))

    assert listed == ALL_TOOLS


def test_a_role_without_permissions_sees_no_tools(monkeypatch) -> None:
    api = _FakeApi({"tok": _introspection([])})
    middleware = McpToolDiscoveryMiddleware(auth_enabled=True)

    assert _list_tools(monkeypatch, middleware, access_token=api.verify("tok")) == []


def test_no_access_token_has_no_tools(monkeypatch) -> None:
    middleware = McpToolDiscoveryMiddleware(auth_enabled=True)

    assert _list_tools(monkeypatch, middleware, access_token=None) == []


def test_auth_disabled_lists_every_tool_without_a_lookup(monkeypatch) -> None:
    api = _FakeApi({})
    middleware = McpToolDiscoveryMiddleware(auth_enabled=False)

    listed = _list_tools(monkeypatch, middleware, access_token=None)

    assert listed == ALL_TOOLS
    assert api.calls == []


def test_other_methods_are_untouched_and_never_look_up() -> None:
    api = _FakeApi({})
    middleware = McpToolDiscoveryMiddleware(auth_enabled=True)

    async def _next(_ctx):
        return {"content": []}

    result = asyncio.run(middleware(SimpleNamespace(method="tools/call"), _next))

    assert result == {"content": []}
    assert api.calls == []


def test_introspection_names_role_permissions_only_for_role_based_principals() -> None:
    request = _request(SimpleNamespace(auth_source="pat"))
    person = {
        "id": "u-1",
        "roles": ["operator"],
        "auth_source": "pat",
        "scopes": ["read:*"],
        "permissions": ["projects.read", "jobs.read", "jobs.read"],
    }
    assert introspection_payload(request, person)["principal"]["permissions"] == [
        "jobs.read",
        "projects.read",
    ]

    machine = {"id": "sa-1", "principal_type": "service_account", "auth_source": "machine"}
    machine_request = _request(SimpleNamespace(auth_source="machine"))
    assert "permissions" not in introspection_payload(machine_request, machine)["principal"]


@pytest.mark.parametrize("legacy", [False, True])
def test_discovery_only_lists_target_tools_with_confirmed_place_permissions(monkeypatch, legacy):
    payload = _introspection(_role_keys("operator"))
    if not legacy:
        payload["mcp_target_permissions"] = {
            "project": ["projects.read", "workflows.read"],
            "workflow": ["workflows.read"],
            "launch": [],
        }
    api = _FakeApi({"acting-token": payload})
    listed = _list_tools(
        monkeypatch, api.middleware(targets=False), access_token=api.verify("acting-token")
    )

    assert api.calls == ["acting-token", "acting-token"]
    assert "project_list" in listed
    assert "workflow_definition" in listed
    assert ("workflow_contract" in listed) is not legacy
    assert "workflow_trigger" not in listed


@pytest.mark.parametrize("role", ["viewer", "operator"])
def test_discovery_uses_verified_account_role_without_forward_secret(monkeypatch, role):
    monkeypatch.delenv("FS_MCP_FORWARD_SECRET")
    payload = _introspection(_role_keys(role))
    api = _FakeApi({"acting-token": payload})

    listed = _list_tools(
        monkeypatch, api.middleware(targets=False), access_token=api.verify("acting-token")
    )

    assert "workflow_list" in listed
    assert "project_jobs" in listed
    assert ("workflow_trigger" in listed) is (role == "operator")
    assert "project_update" not in listed
    assert api.calls == ["acting-token"]


def test_discovery_without_forward_secret_requires_verified_role_permissions(monkeypatch):
    monkeypatch.delenv("FS_MCP_FORWARD_SECRET")
    api = _FakeApi({"machine-token": _introspection(None)})

    listed = _list_tools(
        monkeypatch, api.middleware(targets=False), access_token=api.verify("machine-token")
    )

    assert "project_list" in listed
    assert "workflow_list" not in listed
    assert "workflow_trigger" not in listed
    assert api.calls == ["machine-token"]


def test_discovery_without_forward_secret_still_applies_token_scopes(monkeypatch):
    monkeypatch.delenv("FS_MCP_FORWARD_SECRET")
    payload = _introspection(_role_keys("admin"))
    payload["principal"]["scopes"] = ["read:*"]
    api = _FakeApi({"acting-token": payload})

    listed = _list_tools(
        monkeypatch, api.middleware(targets=False), access_token=api.verify("acting-token")
    )

    assert "workflow_list" in listed
    assert "workflow_trigger" not in listed


def test_target_projection_matches_specific_workflow_role_and_passes_token_limits():
    project = "00000000-0000-0000-0000-000000000001"
    principal = {
        "id": "account-person",
        "account_id": "active-account",
        "principal_type": "operator",
        "roles": ["operator"],
        "permissions": ["workflows.read", "workflows.run"],
        "allowed_project_ids": [project],
        "allowed_workflow_ids": ["review"],
        "project_permissions": {project: ["workflows.read", "workflows.run"]},
        "workflow_permissions": {project: {"review": ["workflows.read"]}},
    }
    calls = []

    def find_targets(**kwargs):
        calls.append(kwargs)
        return [{"project_id": project, "workflow_id": "review", "enabled": False}]

    projection = mcp_target_permissions(
        principal, SimpleNamespace(list_mcp_discovery_targets=find_targets)
    )
    assert calls == [
        {
            "account_id": "active-account",
            "project_ids": [project],
            "workspace_ids": [],
            "workflow_ids": ["review"],
        }
    ]
    assert projection == {
        "project": ["workflows.read", "workflows.run"],
        "workflow": ["workflows.read"],
        "launch": [],
    }


def test_target_projection_requires_the_forwarding_credential_and_opt_in(monkeypatch):
    from starlette.requests import Request

    from core.entrypoints.api.auth_users_introspection import mcp_discovery_requested

    secret = "f" * 40
    headers = [
        (b"authorization", b"Bearer fixture"),
        (b"x-flow-steward-mcp-forward", secret.encode()),
    ]
    request = Request(
        {"type": "http", "headers": headers, "query_string": b"mcp_target_permissions=1"}
    )
    monkeypatch.delenv("FS_MCP_FORWARD_SECRET", raising=False)
    assert not mcp_discovery_requested(request)

    monkeypatch.setenv("FS_MCP_FORWARD_SECRET", secret)
    assert mcp_discovery_requested(request)
    assert not mcp_discovery_requested(
        Request({"type": "http", "headers": headers, "query_string": b""})
    )
    assert not mcp_discovery_requested(
        Request(
            {"type": "http", "headers": headers[:1], "query_string": b"mcp_target_permissions=1"}
        )
    )


def test_target_projection_from_a_switched_account_is_discarded(monkeypatch):
    payload = _introspection(_role_keys("operator"))
    api = _FakeApi({"session-token": payload})
    middleware = api.middleware()
    original_token = api.verify("session-token")
    payload["principal"]["account_id"] = "account-b"

    listed = _list_tools(monkeypatch, middleware, access_token=original_token)

    assert "project_list" in listed
    assert "workflow_contract" not in listed
    assert "workflow_trigger" not in listed
