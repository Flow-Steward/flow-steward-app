"""The bounded effective principal that ``/api/auth/introspect`` returns to transport adapters."""

from __future__ import annotations

from typing import Any

from fastapi import Request

from core.application.auth.inbound_oauth_policy import (
    MCP_FORWARD_HEADER,
    mcp_forward_authenticated,
    oauth_introspection_fields,
)
from core.application.auth.permissions import ALL_PERMISSION_KEYS
from core.application.auth.principal import is_token_scoped_principal
from core.application.management.guards import scoped_place_permissions
from core.application.management.scope import scope_from_principal
from core.infrastructure.runtime_env import runtime_env

MCP_DISCOVERY_PARAMETER = "mcp_target_permissions"


def introspection_payload(request: Request, principal: dict[str, Any]) -> dict[str, Any]:
    """Shape the authenticated ``principal`` of ``request`` for the introspection response."""
    expires_at = principal.get("expires_at")
    expires_at_isoformat = getattr(expires_at, "isoformat", None)
    if callable(expires_at_isoformat):
        expires_at = expires_at_isoformat()
    elif expires_at is not None and not isinstance(expires_at, (int, float, str)):
        expires_at = str(expires_at)

    auth_source = str(
        getattr(request.state, "auth_source", "") or principal.get("auth_source") or ""
    ).strip()
    principal_type = str(principal.get("principal_type") or "user").strip()
    scopes = [str(item) for item in principal.get("scopes") or [] if str(item).strip()]
    token_scoped = is_token_scoped_principal(
        {"auth_source": auth_source, "principal_type": principal_type}
    )
    if not scopes and not token_scoped:
        roles = {str(item).strip().lower() for item in principal.get("roles") or []}
        if "admin" in roles:
            scopes = ["admin:all"]
        elif "operator" in roles:
            scopes = ["read:*", "command:*"]
        else:
            scopes = ["read:*"]

    # ADR 0076 §4: the auth middleware puts the permissions of the principal's role in
    # its acting account (ADR 0085) on a person and a person's token. Service accounts,
    # extension runtime and system actors have none and get no key: their callers keep
    # their own rules. The MCP server reads them to list only the tools the role allows.
    computed = principal.get("permissions")
    permissions = (
        {"permissions": sorted({str(key) for key in computed if str(key).strip()})}
        if isinstance(computed, (list, tuple, set, frozenset))
        else {}
    )

    return {
        "active": bool(principal.get("is_active", True)),
        "principal": {
            "id": str(principal.get("id") or "").strip(),
            "username": str(principal.get("username") or "").strip(),
            "principal_type": principal_type,
            "service_account_key": str(principal.get("service_account_key") or "").strip(),
            "auth_source": auth_source,
            "account_id": str(principal.get("account_id") or "").strip(),
            "roles": list(principal.get("roles") or []),
            "scopes": scopes,
            "allowed_project_ids": list(principal.get("allowed_project_ids") or []),
            "allowed_workflow_ids": list(principal.get("allowed_workflow_ids") or []),
            "expires_at": expires_at,
            **permissions,
            **oauth_introspection_fields(principal, auth_source),
        },
    }


def mcp_discovery_requested(request: Request) -> bool:
    return (
        request.query_params.get(MCP_DISCOVERY_PARAMETER) == "1"
        and request.headers.get("Authorization", "").lower().startswith("bearer ")
        and (
            mcp_forward_authenticated(
                request.headers.get(MCP_FORWARD_HEADER),
                str(runtime_env.get("FS_MCP_FORWARD_SECRET") or "").strip(),
            )
        )
    )


def mcp_target_permissions(principal: dict[str, Any], store: Any) -> dict[str, list[str]]:
    """Summarize live target availability without returning target identifiers."""
    scope = scope_from_principal(principal)
    reader = getattr(store, "list_mcp_discovery_targets", None)
    if not principal.get("account_id") or not callable(reader):
        raise RuntimeError("MCP target discovery is unavailable")
    ceiling = scope.permissions if scope.permissions is not None else ALL_PERMISSION_KEYS
    project: set[str] = set()
    workflow: set[str] = set()
    launch: set[str] = set()
    for row in reader(
        account_id=scope.account_id,
        project_ids=sorted(scope.allowed_project_ids),
        workspace_ids=sorted(scope.allowed_workspace_ids),
        workflow_ids=sorted(scope.allowed_workflow_ids),
    ):
        project_id = row["project_id"]
        workflow_id = row["workflow_id"]
        if scope.project_permissions is None:
            project.update(ceiling)
            held = ceiling
        else:
            project.update(scoped_place_permissions(scope, project_id) or ())
            held = scoped_place_permissions(scope, project_id, workflow_id) or frozenset()
        if workflow_id:
            workflow.update(held)
            if row["enabled"]:
                launch.update(held)
    return {
        "project": sorted(project & ceiling),
        "workflow": sorted(workflow & ceiling),
        "launch": sorted(launch & ceiling),
    }
