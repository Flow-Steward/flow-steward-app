"""Request-local tool discovery for the MCP transport."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from core.entrypoints.mcp.server_tool_annotations import tool_annotations
from core.entrypoints.mcp.server_tool_scopes import MCP_TOOL_SCOPES

#: Scopes nothing but an exact grant satisfies. The rule is that of
#: ``core.application.auth.scope_contracts``, which the MCP image does not ship; a test
#: pins both to the same answers.
EXACT_ONLY_SCOPES = frozenset({"secrets:bind", "secrets:write", "knowledge.publish"})


def _scope_granted(scopes: set[str], required_scope: str) -> bool:
    required = str(required_scope or "").strip().lower()
    if not required or required in scopes:
        return True
    if required in EXACT_ONLY_SCOPES:
        return False
    if "admin:all" in scopes:
        return True
    separator = ":" if ":" in required else "." if "." in required else ""
    if not separator:
        return False
    domain, _, action = required.partition(separator)
    return f"{domain}:*" in scopes or f"*:{action}" in scopes or "*:*" in scopes


def visible_mcp_tool_names(
    scopes: Iterable[str] | None,
    *,
    auth_enabled: bool,
) -> set[str]:
    """The tools these scopes can call, by the rule the application API decides with. A
    tool that needs an exact grant is not offered to a token that would be refused."""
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
        if any(_scope_granted(granted, candidate) for candidate in required)
    }


def _annotated(tool: Any) -> Any:
    """Attach the tool's MCP annotations, keeping any title it already declares, and say that
    it takes no other arguments (``server_arguments`` refuses them)."""
    name = str(tool.get("name") if isinstance(tool, dict) else getattr(tool, "name", ""))
    hints = tool_annotations(name)
    if isinstance(tool, dict):
        existing = tool.get("annotations") or {}
        schema = {**(tool.get("inputSchema") or {}), "additionalProperties": False}
        return {**tool, "inputSchema": schema, "annotations": {**dict(existing), **hints}}
    model_copy = getattr(tool, "model_copy", None)
    if not callable(model_copy):
        return tool
    from mcp.types import ToolAnnotations

    existing = getattr(tool, "annotations", None)
    title = getattr(existing, "title", None) if existing is not None else None
    return model_copy(
        update={
            "annotations": ToolAnnotations(title=title, **hints),
            "input_schema": {**tool.input_schema, "additionalProperties": False},
        }
    )


class McpToolDiscoveryMiddleware:
    """Filter only the current ``tools/list`` response."""

    def __init__(self, *, auth_enabled: bool) -> None:
        self._auth_enabled = bool(auth_enabled)

    async def __call__(self, ctx: Any, call_next: Any) -> Any:
        result = await call_next(ctx)
        if getattr(ctx, "method", "") != "tools/list":
            return result

        scopes: list[str] | None = None
        if self._auth_enabled:
            from mcp.server.auth.middleware.auth_context import get_access_token

            access_token = get_access_token()
            scopes = list(access_token.scopes) if access_token is not None else []
        visible = visible_mcp_tool_names(scopes, auth_enabled=self._auth_enabled)
        raw_tools = (
            result.get("tools") if isinstance(result, dict) else getattr(result, "tools", None)
        )
        if not isinstance(raw_tools, list):
            return result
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


__all__ = ["McpToolDiscoveryMiddleware", "visible_mcp_tool_names"]
