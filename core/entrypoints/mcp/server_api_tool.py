"""Shared protocol mapping for API-backed MCP tool functions."""

from __future__ import annotations

import json
import re
from typing import Annotated, Any, TypedDict
from uuid import uuid4

from core.entrypoints.mcp.server_api_client import (
    MCP_TOOL_ROUTES,
    AppApiClient,
    AppApiError,
)
from core.entrypoints.mcp.server_caller_identity import current_caller_bearer
from core.entrypoints.mcp.server_ui_links import with_ui_links
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

_AUTHORING_TOOLS = frozenset(
    {
        "capability_search",
        "capability_describe",
        "workflow_examples_search",
        "workflow_authoring_schema",
        "workflow_draft_validate",
        "workflow_draft_save",
        "workflow_definition",
        "workflow_apply_changes",
        "workflow_convert_group",
    }
)
_AUTHORING_ISSUE_KEYS = frozenset(
    {"code", "path", "message", "severity", "blocking", "repair_guidance"}
)
_AUTHORING_CODE_RE = re.compile(r"^[a-z][a-z0-9_.]{0,99}$")
_PROJECT_ID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
_NAME_CONFLICT_CODE = "registry_name_conflict"
_NAME_CONFLICT_DETAIL_KEYS = (
    "code",
    "message",
    "entity_type",
    "field",
    "display_name",
    "matches",
    "matches_truncated",
    "suggested_display_name",
)
#: Agent, skill, enablement and model-option tools: their writes send only the
#: arguments the caller passed.
_REGISTRY_TOOLS = frozenset(
    {
        "agent_authoring_schema",
        "skill_authoring_schema",
        "agent_list",
        "agent_get",
        "agent_create",
        "agent_update",
        "agent_validate",
        "agent_set_enabled",
        "agent_skill_assign",
        "agent_skill_unassign",
        "agent_skill_set_instructions",
        "skill_list",
        "skill_get",
        "skill_create",
        "skill_update",
        "skill_inputs_set",
        "skill_outputs_set",
        "skill_validate",
        "skill_set_enabled",
        "workflow_set_enabled",
        "model_options",
    }
)
#: The tool argument that is the whole request body, sent as given.
_BODY_ARGUMENTS = {
    "project_create": "project",
    "project_update": "changes",
    "agent_create": "agent",
    "agent_update": "changes",
    "skill_create": "skill",
    "skill_update": "changes",
    "skill_inputs_set": "inputs",
    "skill_outputs_set": "outputs",
}


def _request_headers(ctx: object | None) -> dict[str, str]:
    if ctx is None:
        return {}
    try:
        request_context = getattr(ctx, "request_context", None)
        request = getattr(request_context, "request", None)
        headers = getattr(request, "headers", None)
        return {str(key).lower(): str(value) for key, value in dict(headers or {}).items()}
    except (AttributeError, TypeError, ValueError):
        return {}


def _caller_bearer() -> str:
    return current_caller_bearer()


def _payload_data(payload: object) -> object:
    if not isinstance(payload, dict):
        return payload
    if "data" in payload:
        return payload["data"]
    return payload


class _ProjectNameAmbiguous(AppApiError):
    """A project name more than one project the caller may see answers to."""

    def __init__(self, project_name: str, rows: list[dict[str, Any]]) -> None:
        message = (
            f"Project name '{project_name}' is ambiguous: {len(rows)} projects you can "
            "access have this name. None was chosen and nothing was run or changed. "
            "Ask the user which project they mean, then repeat the call with that "
            "match's project_id as project_name."
        )
        matches = [
            {
                "project_id": str(row["id"]),
                "workspace_id": str(row.get("workspace_id") or ""),
                "workspace_name": str(row.get("workspace_name") or ""),
            }
            for row in rows
        ]
        detail = {"code": "project_name_ambiguous", "message": message, "matches": matches}
        super().__init__(409, {"detail": detail})


def _project_id_from_name(client: AppApiClient, *, bearer: str, project_name: str) -> str:
    """The project a ``project_name`` argument selects: an ID, or one exact name.

    A project ID in its canonical form is always an ID, so a project named like
    another one's ID cannot take its calls; the API route checks access to it.

    A name is unique within a workspace only and the caller names no workspace,
    so every page of the caller's projects is read before one is trusted.
    """
    if _PROJECT_ID_RE.fullmatch(project_name):
        return project_name.lower()
    matches: dict[str, dict[str, Any]] = {}
    page = total_pages = 1
    while page <= total_pages:
        payload = _payload_data(
            client.request(
                "GET",
                "/api/projects",
                bearer=bearer,
                params={"page": page, "per_page": 200, "search": project_name},
            )
        )
        rows: object = payload
        if isinstance(payload, dict):
            rows = payload.get("projects") or payload.get("items") or []
            if page == 1:
                total_pages = int(payload.get("total_pages") or 1)
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or str(row.get("name") or "") != project_name:
                continue
            if project_id := str(row.get("id") or "").strip():
                matches[project_id] = row
        page += 1
    if len(matches) > 1:
        raise _ProjectNameAmbiguous(project_name, list(matches.values()))
    if not matches:
        raise AppApiError(404, {"error": "Project was not found or is not available"})
    return next(iter(matches))


def _delegation_parts(
    tool: str,
    *,
    route_method: str,
    route_path: str,
    arguments: dict[str, Any],
    project_id: str,
) -> tuple[str, str, dict[str, Any] | None, object | None, dict[str, str] | None]:
    method = route_method
    path = route_path
    params: dict[str, Any] | None = arguments if method == "GET" else None
    body: object | None = arguments if method != "GET" else None
    additional_headers: dict[str, str] | None = None

    if (tool in _AUTHORING_TOOLS or tool in _REGISTRY_TOOLS) and params is not None:
        # httpx encodes None as an empty query value, not an absent optional field.
        params = {key: value for key, value in params.items() if value is not None}
    if body is not None and (body_argument := _BODY_ARGUMENTS.get(tool)) is not None:
        body = arguments.get(body_argument)
    elif tool == "agent_skill_unassign":
        body = None
    elif tool in _REGISTRY_TOOLS and body is not None:
        body = {key: value for key, value in arguments.items() if value is not None}
    elif tool == "project_list":
        params = {"page": 1, "per_page": 200}
    elif tool == "project_jobs":
        params = {
            "page": max(1, int(arguments.get("page") or 1)),
            "per_page": max(1, min(int(arguments.get("limit") or 10), 50)),
        }
        status = str(arguments.get("status") or "").strip()
        if status:
            params["status"] = status
    elif tool == "job_result":
        # A model reads this bundle: every report in it arrives as its preview.
        params = dict(params or {})
        params["view"] = "model_compact" if params.pop("compact", False) else "model"
    elif tool == "job_cancel":
        # Only the reason is the body; the idempotency key travels as a header.
        body = {"comment": str(arguments.get("comment") or "")}
    elif tool == "job_acknowledge":
        actor = str(arguments.get("actor") or "").strip()
        body = {"actor": actor} if actor else None
    elif tool in {"job_unacknowledge", "job_restart"}:
        body = None
    elif tool == "job_approval_decide":
        body = {
            key: value
            for key, value in arguments.items()
            if key != "idempotency_key" and value is not None
        }
    elif (tool.startswith("workflow_hook_") or tool == "workflow_import") and body is not None:
        # Absent optional fields stay absent; the shared DTO owns their defaults.
        body = {key: value for key, value in arguments.items() if value is not None}
    elif tool == "workflow_trigger":
        body = {
            "project_id": project_id,
            "workflow_id": str(arguments["workflow_id"]).strip(),
            "inputs": dict(arguments.get("payload") or {}),
            "client_context": dict(arguments.get("client_context") or {}),
            "test_mode": bool(arguments.get("test_mode")),
            **({"files": list(arguments["files"])} if arguments.get("files") else {}),
        }

    return method, path, params, body, additional_headers


def _error_code(status_code: int) -> str:
    return {
        400: "invalid_request",
        401: "unauthenticated",
        403: "forbidden",
        404: "not_found",
        409: "conflict",
        422: "validation_failed",
        429: "rate_limited",
        503: "dependency_unavailable",
    }.get(int(status_code), "app_api_error")


#: The generic code the application's error envelope uses for each status
#: (``serve_request_runtime.error_code_for_status``): not a domain code.
_APP_STATUS_CODES = {
    400: "invalid_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    422: "validation_error",
    429: "rate_limited",
    503: "service_unavailable",
}


def _error_message(payload: object, status_code: int) -> str:
    if isinstance(payload, dict):
        for key in ("error", "message", "detail"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return f"Flow Steward app API returned HTTP {status_code}"


def _route_error(payload: object, status_code: int) -> dict[str, Any]:
    """Keep the route's domain code and its own error payload whole.

    Admin routes answer ``{"detail": {...}}`` (conflicts, readiness) or
    ``{"detail": "text"}``; the service envelope answers ``{"code", "message",
    "details": {...}}`` with the domain code (``job_restart_active``) as its
    ``code``, or, for a legacy domain error, the generic status code with the
    domain code as ``error``. The caller is the one the route answered, so
    nothing is filtered out of the payload it already may read.
    """
    data = payload if isinstance(payload, dict) else {}
    detail = data.get("detail")
    error: dict[str, Any] = {
        "code": _error_code(status_code),
        "message": _error_message(data, status_code),
        "status_code": status_code,
    }
    if isinstance(detail, dict):
        # Conflict payloads put the code under "error" and the sentence under "message".
        message = detail.get("message")
        error["message"] = (
            message.strip()
            if isinstance(message, str) and message.strip()
            else _error_message(detail, status_code)
        )
        error["details"] = detail
        candidate = detail.get("code")
    else:
        if isinstance(data.get("details"), dict) and data["details"]:
            error["details"] = data["details"]
        candidate = data.get("code")
        legacy = data.get("error")
        if (
            candidate == _APP_STATUS_CODES.get(int(status_code))
            and isinstance(legacy, str)
            and legacy != candidate
            and _AUTHORING_CODE_RE.fullmatch(legacy)
        ):
            # The API helper adds a generic status code around legacy domain errors.
            candidate = legacy
    if isinstance(candidate, str) and _AUTHORING_CODE_RE.fullmatch(candidate):
        error["code"] = candidate
    return error


def _authoring_error(payload: object, status_code: int) -> dict[str, Any]:
    """Keep the authoring API's safe repair contract, never arbitrary error context."""
    data = payload if isinstance(payload, dict) else {}
    nested = data.get("error")
    if not isinstance(nested, dict) and isinstance(data.get("detail"), dict):
        # Registry routes answer with the validation detail under ``detail``.
        nested = data["detail"]
    error_data = nested if isinstance(nested, dict) else data
    error: dict[str, Any] = {
        "code": _error_code(status_code),
        "message": _error_message(error_data, status_code),
        "status_code": status_code,
    }
    candidate = str(error_data.get("code") or data.get("code") or nested or "")
    if (
        candidate == _error_code(status_code)
        and isinstance(nested, str)
        and _AUTHORING_CODE_RE.fullmatch(nested)
    ):
        # The API helper adds a generic status code around legacy domain errors.
        candidate = nested
    if _AUTHORING_CODE_RE.fullmatch(candidate):
        error["code"] = candidate
    issues = error_data.get("issues")
    if isinstance(issues, list):
        error["issues"] = [
            {
                key: value
                for key, value in issue.items()
                if key in _AUTHORING_ISSUE_KEYS and isinstance(value, (str, bool))
            }
            for issue in issues[:200]
            if isinstance(issue, dict)
        ]
    workflow_id = error_data.get("workflow_id")
    if isinstance(workflow_id, str):
        error["workflow_id"] = workflow_id
    for key in ("expected_revision", "revision"):
        value = error_data.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            error[key] = value
    if error["code"] == _NAME_CONFLICT_CODE:
        # The same visibility-filtered conflict the registry tools return in
        # full: the matches and the suggested name are what the caller acts on.
        error["details"] = {
            key: error_data[key] for key in _NAME_CONFLICT_DETAIL_KEYS if key in error_data
        }
    return error


_DEPENDENCY_KEYS = ("dependency_key", "dependency_type", "ref", "status", "message")


def _blocking_dependencies(payload: object) -> list[dict[str, Any]]:
    """What a blocked import must resolve, and the actions each one allows.

    Only these fixed fields leave the API error: the caller needs them to send
    resolutions, and nothing else of the preflight context is exposed.
    """
    details = payload.get("details") if isinstance(payload, dict) else None
    context = details.get("context") if isinstance(details, dict) else None
    errors = context.get("errors") if isinstance(context, dict) else None
    rows: list[dict[str, Any]] = []
    for item in errors[:200] if isinstance(errors, list) else []:
        if not isinstance(item, dict) or not item.get("blocking"):
            continue
        row: dict[str, Any] = {
            key: item[key] for key in _DEPENDENCY_KEYS if isinstance(item.get(key), str)
        }
        actions = item.get("resolution_actions")
        if isinstance(actions, list):
            row["resolution_actions"] = [action for action in actions if isinstance(action, str)]
        rows.append(row)
    return rows


def api_tool_response(
    tool: str, raw_arguments: dict[str, Any], *, timeout_seconds: float | None = None
) -> CallToolResult:
    """Map one registered MCP call to one authenticated application API call."""
    route = MCP_TOOL_ROUTES[tool]
    arguments = dict(raw_arguments)
    ctx = arguments.pop("ctx", None)
    bearer = _caller_bearer()
    client = AppApiClient(timeout_seconds=timeout_seconds) if timeout_seconds else AppApiClient()
    try:
        project_name = str(arguments.pop("project_name", "") or "").strip()
        if tool in {"workflow_trigger", "workflow_contract"}:
            if tool == "workflow_trigger" and "entry_key" in arguments:
                raise AppApiError(422, {"error": "MCP workflow_trigger accepts workflow_id only"})
            if not project_name or not str(arguments.get("workflow_id") or "").strip():
                raise AppApiError(422, {"error": "project_name and workflow_id are required"})
        route_path = route.path
        if tool in {"workflow_validate", "workflow_suggestions"} and not project_name:
            route_path = route.path.replace("/api/projects/{project_id}", "/api")
        needs_workflow_project = tool == "workflow_trigger"
        project_id = ""
        if "{project_id}" in route_path:
            project_id = str(arguments.pop("project_id", "") or "").strip()
            if not project_id:
                project_id = _project_id_from_name(
                    client,
                    bearer=bearer,
                    project_name=project_name,
                )
            arguments["project_id"] = project_id
        elif needs_workflow_project:
            project_id = _project_id_from_name(
                client,
                bearer=bearer,
                project_name=project_name,
            )

        path_values = {
            key: str(arguments.pop(key, "") or "").strip()
            for key in (
                "project_id",
                "workflow_id",
                "group_id",
                "hook_id",
                "job_id",
                "thread_id",
                "report_id",
                "agent_id",
                "skill_id",
            )
            if f"{{{key}}}" in route_path
        }
        path = route_path.format(**path_values)
        headers = _request_headers(ctx)
        correlation_id = str(
            headers.get("x-fs-correlation-id")
            or headers.get("x-correlation-id")
            or arguments.pop("correlation_id", "")
            or uuid4().hex
        ).strip()
        idempotency_key = str(arguments.get("idempotency_key") or "").strip()
        method, path, params, body, additional_headers = _delegation_parts(
            tool,
            route_method=route.method,
            route_path=path,
            arguments=arguments,
            project_id=project_id,
        )
        request_kwargs: dict[str, Any] = {
            "bearer": bearer,
            "params": params,
            "json_body": body,
            "correlation_id": correlation_id,
            "idempotency_key": idempotency_key,
        }
        if additional_headers is not None:
            request_kwargs["additional_headers"] = additional_headers
        payload = client.request(method, path, **request_kwargs)
    except AppApiError as exc:
        raise api_tool_error(tool, exc) from exc

    return api_tool_result(api_tool_envelope(tool, _payload_data(payload), correlation_id))


def _absolute_ui_links(data: object, origin: str) -> object:
    """Make product UI links absolute for the AI client.

    The application API returns UI paths such as ``/registry/workflows/x/builder``
    for its own browser; an AI client in another app cannot open a bare path.
    Only the fields the product itself fills with UI paths are rewritten
    (``_UI_LINK_KEYS``, ``_LINK_COLLECTION_KEYS``): any other ``*_url`` value may be
    user data, such as a workflow default or a report row, and must reach the
    client exactly as stored. API paths stay as they are, and nothing changes
    without a public origin.
    """
    if not origin:
        return data
    if isinstance(data, dict):
        return {
            key: (
                _absolute_link(value, origin)
                if key in _UI_LINK_KEYS
                else _all_links_absolute(value, origin)
                if key in _LINK_COLLECTION_KEYS
                else _absolute_ui_links(value, origin)
            )
            for key, value in data.items()
        }
    if isinstance(data, list):
        return [_absolute_ui_links(item, origin) for item in data]
    return data


#: Fields that hold one product UI path: the workflow editor, a run page
#: (``detail_url`` from queue deliveries; ``job_url``/``new_job_url`` added by
#: ``server_ui_links``) and a project's connections tab (authoring setup hints).
_UI_LINK_KEYS = frozenset(
    {"editor_url", "detail_url", "setup_url", "job_url", "new_job_url", "approval_url"}
)

#: Keys whose every string value is a product UI link (report ``deep_links``).
_LINK_COLLECTION_KEYS = frozenset({"deep_links", "deep_link"})


def _absolute_link(value: object, origin: str) -> object:
    if isinstance(value, str) and value.startswith("/") and not value.startswith(("//", "/api/")):
        return f"{origin}{value}"
    return value


def _all_links_absolute(value: object, origin: str) -> object:
    if isinstance(value, dict):
        return {key: _all_links_absolute(item, origin) for key, item in value.items()}
    if isinstance(value, list):
        return [_all_links_absolute(item, origin) for item in value]
    return _absolute_link(value, origin)


def _public_origin() -> str:
    from core.infrastructure.public_identity import public_origin
    from core.infrastructure.runtime_env import runtime_env

    return public_origin(runtime_env)


class McpToolEnvelope(TypedDict):
    """The success envelope of a Flow Steward tool: ``data`` holds the answer.

    A refusal is a tool error whose text is ``{ok: false, tool, error}``.
    """

    ok: bool
    tool: str
    data: Any
    meta: dict[str, Any]


#: The return annotation of every tool: the SDK publishes the envelope as the
#: tool's ``outputSchema`` (an object, not ``{result: string}``) and checks the
#: ``structuredContent`` the tool returns against it.
McpToolResult = Annotated[CallToolResult, McpToolEnvelope]


def api_tool_result(
    envelope: dict[str, Any], *, meta: dict[str, Any] | None = None
) -> CallToolResult:
    """One answer, twice: the envelope as structured content and as its JSON text.

    Structured content is the object itself, never JSON inside a string; the
    text block carries the same compact JSON for clients that read text only.
    Both are built from one serialization, so they cannot disagree. ``meta``
    is the result's ``_meta`` (data for an app view, not for the model).
    """
    text = json.dumps(envelope, ensure_ascii=False, sort_keys=True, default=str)
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content=json.loads(text),
        _meta=meta,
    )


def api_tool_envelope(tool: str, data: object, correlation_id: str) -> dict[str, Any]:
    """The success envelope every API-backed tool returns."""
    return {
        "ok": True,
        "tool": tool,
        "data": _absolute_ui_links(with_ui_links(tool, data), _public_origin()),
        "meta": {"schema_version": "v1", "correlation_id": correlation_id},
    }


def api_tool_error(tool: str, exc: AppApiError) -> ToolError:
    """The tool error for an application API refusal, in the shared envelope."""
    # The adapter's own refusal carries only safe fields, so no tool filters it.
    ambiguous_project = isinstance(exc, _ProjectNameAmbiguous)
    error = (
        _authoring_error(exc.payload, exc.status_code)
        if tool in _AUTHORING_TOOLS and not ambiguous_project
        else _route_error(exc.payload, exc.status_code)
    )
    if tool == "workflow_import" and not ambiguous_project:
        # Only the fixed resolution fields leave the import preflight context.
        error.pop("details", None)
        blocking = _blocking_dependencies(exc.payload)
        if blocking:
            error["blocking_dependencies"] = blocking
    envelope = {"ok": False, "tool": tool, "error": error}
    return ToolError(json.dumps(envelope, ensure_ascii=False, sort_keys=True))


__all__ = [
    "McpToolEnvelope",
    "McpToolResult",
    "api_tool_envelope",
    "api_tool_error",
    "api_tool_response",
    "api_tool_result",
]
