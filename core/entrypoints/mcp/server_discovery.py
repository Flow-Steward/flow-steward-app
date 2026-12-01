"""Request-local tool discovery for the MCP transport.

``tools/list`` shows a caller the tools they can use, through presentation filters:

1. **Token scopes** (:data:`MCP_TOOL_SCOPES`): what the access token may reach at all.
2. **Role permissions** (ADR 0076 §4, :data:`MCP_TOOL_PERMISSIONS`): of those, only the
   tools whose catalogue permission the caller's role holds in the company (account)
   the token is bound to. Roles are per account (ADR 0085): a person who is an admin in
   one account and a viewer in another sees the viewer's list through a token for the
   second one. The permission keys come from ``/api/auth/introspect``, called with the
   caller's own bearer; it returns them for a person and a person's token (PAT, agent
   access, OAuth client). Discovery uses the verified permissions of the current request.

3. **Target availability** for tools that require a project or a project-linked
   workflow. The app can confirm at least one reachable target with that permission.
   Account-wide and registry inventory remain available through their own rules.
   This check does not indicate that a workflow is configured or ready to run.

Every tool call forwards the caller's bearer to the app and is authorized there.
Without a configured forwarding credential, discovery uses the verified account
role and token scopes without checking live target availability. When forwarding
is configured but the projection is unavailable, discovery keeps inventory tools.

With authentication disabled (development) every tool is listed, as before.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from core.entrypoints.mcp.server_api_auth import mcp_forward_headers
from core.entrypoints.mcp.server_tool_annotations import tool_annotations
from core.entrypoints.mcp.server_tool_scopes import (
    MCP_TOOL_SCOPES,
    required_permission_for_tool,
    tool_allowed_for_permissions,
)

logger = logging.getLogger(__name__)

# Only tools whose public contract requires these targets. Registry operations and
# optional project qualification retain their existing discovery semantics.
_PROJECT_TARGET_TOOLS = frozenset(
    {
        "capability_describe",
        "capability_search",
        "project_connections",
        "project_jobs",
        "project_update",
        "workflow_draft_save",
        "workflow_draft_validate",
        "workflow_examples_search",
        "workflow_import",
        "workflow_list",
    }
)
_WORKFLOW_TARGET_TOOLS = frozenset(
    {
        "workflow_contract",
        "workflow_export",
        "workflow_hook_bind",
        "workflow_hook_create_and_bind",
        "workflow_hook_get",
        "workflow_hook_preview",
        "workflow_hook_unbind",
        "workflow_hooks_list",
        "workflow_stats",
        "workflow_where_used",
    }
)
_LAUNCH_TARGET_TOOLS = frozenset({"workflow_trigger"})
_TARGET_TOOLS = _PROJECT_TARGET_TOOLS | _WORKFLOW_TARGET_TOOLS | _LAUNCH_TARGET_TOOLS
TargetPermissionsLoader = Callable[[str, str], Awaitable[dict[str, frozenset[str]] | None]]


def _presentation_scope_granted(scopes: set[str], required_scope: str) -> bool:
    """Match discovery metadata only; the application API still authorizes calls."""
    required = str(required_scope or "").strip().lower()
    if not required:
        return True
    if required in scopes or "admin:all" in scopes:
        return True
    separator = ":" if ":" in required else ""
    if not separator and "." in required:
        separator = "."
    if not separator:
        return required in scopes
    domain, _, action = required.partition(separator)
    return f"{domain}:*" in scopes or f"*:{action}" in scopes or "*:*" in scopes


def visible_mcp_tool_names(
    scopes: Iterable[str] | None,
    *,
    auth_enabled: bool,
) -> set[str]:
    """Return presentation-visible tools; the app API remains authoritative."""
    if not auth_enabled:
        return set(MCP_TOOL_SCOPES)
    granted = {
        str(scope or "").strip().lower() for scope in (scopes or ()) if str(scope or "").strip()
    }
    if not granted:
        return set()
    return {
        tool
        for tool, required in MCP_TOOL_SCOPES.items()
        if any(_presentation_scope_granted(granted, candidate) for candidate in required)
    }


def role_visible_tool_names(tools: Iterable[str], permissions: Iterable[str]) -> set[str]:
    """Keep the tools whose ADR 0076 permission is among ``permissions``."""
    held = frozenset(str(key) for key in permissions)
    return {tool for tool in tools if tool_allowed_for_permissions(tool, held)}


def _annotated(tool: Any) -> Any:
    """Attach the tool's MCP annotations, keeping any title it already declares."""
    name = str(tool.get("name") if isinstance(tool, dict) else getattr(tool, "name", ""))
    hints = tool_annotations(name)
    if isinstance(tool, dict):
        existing = tool.get("annotations") or {}
        return {**tool, "annotations": {**dict(existing), **hints}}
    model_copy = getattr(tool, "model_copy", None)
    if not callable(model_copy):
        return tool
    from mcp.types import ToolAnnotations

    existing = getattr(tool, "annotations", None)
    title = getattr(existing, "title", None) if existing is not None else None
    return model_copy(update={"annotations": ToolAnnotations(title=title, **hints)})


class McpToolDiscoveryMiddleware:
    """Filter only the current ``tools/list`` response."""

    def __init__(
        self, *, auth_enabled: bool, load_target_permissions: TargetPermissionsLoader | None = None
    ) -> None:
        self._auth_enabled = bool(auth_enabled)
        self._load_target_permissions = load_target_permissions

    def _visible_tools(self) -> set[str]:
        if not self._auth_enabled:
            return visible_mcp_tool_names(None, auth_enabled=False)
        from mcp.server.auth.middleware.auth_context import get_access_token

        access_token = get_access_token()
        scopes = list(access_token.scopes) if access_token is not None else []
        visible = visible_mcp_tool_names(scopes, auth_enabled=True)
        permissions = getattr(access_token, "permissions", None)
        if permissions is None:
            return visible
        return role_visible_tool_names(visible, permissions)

    async def _available_tools(self, visible: set[str]) -> set[str]:
        if not self._auth_enabled:
            return visible
        inventory = visible - _TARGET_TOOLS
        # Except update by ID, target-bound tools resolve the project name first.
        eligible = visible & (_TARGET_TOOLS if "project_list" in visible else {"project_update"})
        if not eligible:
            return inventory
        from mcp.server.auth.middleware.auth_context import get_access_token

        access_token = get_access_token()
        if not mcp_forward_headers():
            if (
                getattr(access_token, "account_id", "")
                and getattr(access_token, "permissions", None) is not None
            ):
                return inventory | eligible
            return inventory
        targets = (
            await self._load_target_permissions(
                access_token.token, getattr(access_token, "account_id", "")
            )
            if self._load_target_permissions is not None and access_token is not None
            else None
        )
        if targets is None:
            logger.info("MCP discovery has no target verification; showing inventory only")
            return inventory
        for kind, tools in (
            ("project", _PROJECT_TARGET_TOOLS),
            ("workflow", _WORKFLOW_TARGET_TOOLS),
            ("launch", _LAUNCH_TARGET_TOOLS),
        ):
            inventory.update(
                tool
                for tool in eligible & tools
                if required_permission_for_tool(tool) in targets[kind]
            )
        return inventory

    async def __call__(self, ctx: Any, call_next: Any) -> Any:
        result = await call_next(ctx)
        if getattr(ctx, "method", "") != "tools/list":
            return result

        raw_tools = (
            result.get("tools") if isinstance(result, dict) else getattr(result, "tools", None)
        )
        if not isinstance(raw_tools, list):
            return result
        visible = await self._available_tools(self._visible_tools())
        filtered_tools = [
            _annotated(tool)
            for tool in raw_tools
            if str(tool.get("name") if isinstance(tool, dict) else getattr(tool, "name", ""))
            in visible
        ]
        if isinstance(result, dict):
            filtered = dict(result)
            filtered["tools"] = filtered_tools
            return filtered
        model_copy = getattr(result, "model_copy", None)
        if callable(model_copy):
            return model_copy(update={"tools": filtered_tools})
        return result


__all__ = [
    "McpToolDiscoveryMiddleware",
    "role_visible_tool_names",
    "visible_mcp_tool_names",
]
