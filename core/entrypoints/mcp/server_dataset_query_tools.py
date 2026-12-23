"""Saved dataset queries for an assistant: check, try and save (ADR 0086 §16).

The queries are the ones the dataset page manages, through the same routes, rights and
limits. Approving a version is deliberately no tool: a person does it in the application.
"""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import quote
from uuid import uuid4

from pydantic import ConfigDict, Field
from typing_extensions import TypedDict

from core.entrypoints.mcp.server_api_client import MCP_TOOL_ROUTES, AppApiClient, AppApiError
from core.entrypoints.mcp.server_api_tool import (
    McpToolResult,
    _project_id_from_name,
    api_tool_envelope,
    api_tool_error,
    api_tool_result,
)
from core.entrypoints.mcp.server_caller_identity import current_caller_bearer
from core.entrypoints.mcp.server_runtime import mcp
from mcp.types import CallToolResult

_ROOT = MCP_TOOL_ROUTES["dataset_query_save"].path
_ID = Annotated[str, Field(max_length=300)]
_SQL = Annotated[
    str,
    Field(max_length=100_000, description="One SELECT over the tables of the dataset."),
]
_DEFINITION = Annotated[
    dict[str, Any],
    Field(description="The query of a dataset whose query language is json, instead of sql."),
]
_PARAMETERS = Annotated[
    dict[str, Any],
    Field(
        description="JSON Schema of the :name parameters in the query, for example "
        '{"type": "object", "properties": {"from_date": {"type": "string", "format": "date"}}, '
        '"required": ["from_date"]}.'
    ),
]
_VALUES = Annotated[dict[str, Any], Field(description="Values of the parameters for this trial.")]
_VERSION = Annotated[int, Field(ge=1)]


class QueryExplanation(TypedDict, total=False):
    """What the figures mean, in words a manager understands."""

    __pydantic_config__ = ConfigDict(extra="forbid")  # type: ignore[misc]

    #: What is counted, and when one thing counts once.
    measure: str
    period: str
    time_zone: str
    exclusions: str
    #: Where the figures come from.
    system: str
    #: A figure known to be right, to compare with.
    control_figure: str


class QueryKnowledgeCard(TypedDict):
    __pydantic_config__ = ConfigDict(extra="forbid")  # type: ignore[misc]

    base_id: str
    card_id: str


def _dataset_page(dataset_id: str) -> str:
    return f"/registry/datasets/{quote(dataset_id, safe='')}?tab=saved-queries"


def _definition(sql: str, definition: dict[str, Any] | None) -> dict[str, Any]:
    if bool(sql.strip()) == bool(definition):
        raise AppApiError(422, {"error": "Give either sql or definition", "code": "query_missing"})
    return {
        "query_language": "json" if definition else "sql",
        "query_definition_jsonb": definition or {"sql": sql.strip()},
    }


def _post(path: str, body: dict[str, Any], *, method: str = "POST", project_name: str = ""):
    client, bearer, correlation_id = AppApiClient(), current_caller_bearer(), uuid4().hex
    if project_name.strip():
        project_id = _project_id_from_name(client, bearer=bearer, project_name=project_name.strip())
        body = {**body, "project_id": project_id}
    payload = client.request(
        method, path, bearer=bearer, json_body=body, correlation_id=correlation_id
    )
    if not isinstance(payload, dict):
        raise AppApiError(502, {"error": "Unexpected dataset query answer"})
    return payload, correlation_id


def _try(
    tool: str,
    action: str,
    *,
    saved: tuple[str, int | None],
    draft: tuple[str, str, dict[str, Any] | None, dict[str, Any] | None],
    trial: dict[str, Any],
    project_name: str,
) -> CallToolResult:
    query_id, version = saved[0].strip(), saved[1]
    dataset_id, sql, definition, parameters = draft
    try:
        if query_id:
            if sql.strip() or definition or parameters:
                raise AppApiError(
                    422, {"error": "Give either query_template_id or the text of a new query"}
                )
            path = f"{_ROOT}/{quote(query_id, safe='')}/{action}"
            body: dict[str, Any] = {"version": version}
        else:
            path = f"{_ROOT}/{action}"
            body = {
                "dataset_id": dataset_id.strip(),
                "params_schema_jsonb": parameters or {},
                **_definition(sql, definition),
            }
        payload, correlation_id = _post(path, {**body, **trial}, project_name=project_name)
    except AppApiError as exc:
        raise api_tool_error(tool, exc) from exc
    return api_tool_result(api_tool_envelope(tool, payload, correlation_id))


@mcp.tool()
def dataset_query_validate(
    dataset_id: _ID = "",
    sql: _SQL = "",
    parameters: _PARAMETERS | None = None,
    values: _VALUES | None = None,
    project_name: str = "",
    query_template_id: _ID = "",
    version: _VERSION | None = None,
    definition: _DEFINITION | None = None,
) -> McpToolResult:
    """Check a dataset query against its database without saving or running it.

    Give dataset_id with sql and parameters for a query you are writing, or
    query_template_id (and version) for a saved one. Only a single reading query over the
    dataset's own tables is accepted. project_name is needed when the dataset takes its
    connection from the project. ok false with errors is the database's answer, not a result.
    """
    return _try(
        "dataset_query_validate",
        "validate",
        saved=(query_template_id, version),
        draft=(dataset_id, sql, definition, parameters),
        trial={"params": values or {}},
        project_name=project_name,
    )


@mcp.tool()
def dataset_query_preview(
    dataset_id: _ID = "",
    sql: _SQL = "",
    parameters: _PARAMETERS | None = None,
    values: _VALUES | None = None,
    row_limit: Annotated[int, Field(ge=1, le=100)] = 100,
    project_name: str = "",
    query_template_id: _ID = "",
    version: _VERSION | None = None,
    definition: _DEFINITION | None = None,
) -> McpToolResult:
    """Run a dataset query once, unsaved or saved, and see its columns and size.

    Takes the same arguments as dataset_query_validate. The rows themselves are hidden
    (rows_hidden) unless an administrator allowed sample rows for this dataset. returned_rows
    is what came back; total_rows is set only when that is the whole answer. complete false
    means there may be more rows: total or group in the query. query_limit
    means the query's own LIMIT cut the answer. Never present a preview as the answer to a
    business question: figures come from a workflow run.
    """
    return _try(
        "dataset_query_preview",
        "preview",
        saved=(query_template_id, version),
        draft=(dataset_id, sql, definition, parameters),
        trial={"params": values or {}, "row_limit": row_limit},
        project_name=project_name,
    )


@mcp.tool()
def dataset_query_save(
    dataset_id: _ID,
    display_name: Annotated[str, Field(min_length=1, max_length=200)],
    description: Annotated[str, Field(max_length=2000)],
    explanation: QueryExplanation,
    sql: _SQL = "",
    parameters: _PARAMETERS | None = None,
    output_schema: Annotated[
        dict[str, Any], Field(description="The output_schema the preview returned.")
    ]
    | None = None,
    knowledge_cards: Annotated[list[QueryKnowledgeCard], Field(max_length=20)] | None = None,
    query_template_id: _ID = "",
    definition: _DEFINITION | None = None,
) -> McpToolResult:
    """Save a checked query in its dataset, or a new version of it with query_template_id.

    explanation says in plain words what is counted, for which period, in which time zone,
    what is left out and which system it comes from; the administrator reads it before
    approving. knowledge_cards are the cards with the definitions the query follows. Send the
    whole query each time. A changed query becomes the next version, and workflows that use an
    earlier version keep it. The saved version is not approved: give the user approval_url,
    where an administrator tries and approves it. A workflow step names query_template_id and
    query_version from this answer.
    """
    tool = "dataset_query_save"
    query_id = query_template_id.strip()
    try:
        body = {
            "dataset_id": dataset_id.strip(),
            "display_name": display_name,
            "description": description,
            "explanation": explanation,
            "params_schema_jsonb": parameters or {},
            "output_schema_jsonb": output_schema or {},
            "knowledge_cards": knowledge_cards,
            **_definition(sql, definition),
        }
        payload, correlation_id = _post(
            f"{_ROOT}/{quote(query_id, safe='')}" if query_id else _ROOT,
            body,
            method="PUT" if query_id else "POST",
        )
    except AppApiError as exc:
        raise api_tool_error(tool, exc) from exc
    row = payload.get("query_template") or {}
    data = {
        "query_template_id": payload.get("query_template_id"),
        "query_version": row.get("version"),
        "approved": bool(row.get("approved")),
        "approved_version": row.get("approved_version"),
        "approval_url": _dataset_page(str(row.get("dataset_id") or dataset_id.strip())),
    }
    return api_tool_result(api_tool_envelope(tool, data, correlation_id))


__all__ = ["dataset_query_preview", "dataset_query_save", "dataset_query_validate"]
