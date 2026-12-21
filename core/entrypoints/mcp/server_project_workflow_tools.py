"""API-backed project, workflow, and task MCP tools."""

from __future__ import annotations

from uuid import UUID

from core.entrypoints.mcp.server_api_tool import McpToolResult, api_tool_response
from core.entrypoints.mcp.server_runtime import mcp


@mcp.tool()
def project_list() -> McpToolResult:
    """List projects visible to the caller.

    Workspaces may hold projects of the same name. Tools that take `project_name`
    refuse such a name; pass the project's `id` as `project_name` instead.
    """
    return api_tool_response("project_list", locals())


@mcp.tool()
def project_create(project: dict[str, object]) -> McpToolResult:
    """Create a project in a workspace the caller can manage.

    Provide `name` and `workspace_id` in `project`. Optional project settings
    include `description`, `project_rules`, `default_provider`, `default_model`,
    `workflow_ids`, `operator_default_workflow_id` and `data_connection_ids`.
    Returns the new project ID. Report a name conflict to the user.
    """
    return api_tool_response("project_create", locals())


@mcp.tool()
def project_update(project_id: UUID, changes: dict[str, object]) -> McpToolResult:
    """Edit an existing project by its ID from project_list or project_create.

    In `changes`, send only the project fields you want to edit, such as `name`
    or `description`. An empty `description` clears it. The project API applies
    its usual field permissions and validation.
    """
    return api_tool_response("project_update", locals())


@mcp.tool()
def project_jobs(
    project_name: str, limit: int = 10, page: int = 1, status: str = ""
) -> McpToolResult:
    """List a project's jobs you may see, newest first, one page of `limit` (at most 50).

    status takes one status or a comma list; a status group key (failed, stuck,
    waiting, ...) selects its whole group. `total` and `total_pages` tell whether
    more pages exist.
    """
    return api_tool_response("project_jobs", locals())


@mcp.tool()
def project_connections(project_name: str) -> McpToolResult:
    """List the connections a project's steps can use, without secrets.

    Each row has `connection_id`, `display_name`, `extension_id`, `connection_type`
    and its health. A connector step names its connection by this id in
    `connection_binding_jsonb.connection_id`; a connection that was deleted and
    created again has a new id, so move the steps to the new one.
    """
    return api_tool_response("project_connections", locals())


@mcp.tool()
def workflow_list(
    project_name: str,
    enabled_only: bool = True,
    include_validation: bool = False,
) -> McpToolResult:
    """List workflows linked to a project."""
    return api_tool_response("workflow_list", locals())


@mcp.tool()
def workflow_validate(workflow_id: str, project_name: str = "") -> McpToolResult:
    """Validate workflow readiness and contract issues of the stored definition.

    Static only: `execution_verified` is always false and `unperformed_checks`
    lists what it did not prove. A valid result is not a successful run.
    """
    return api_tool_response("workflow_validate", locals())


@mcp.tool()
def workflow_contract(workflow_id: str, project_name: str) -> McpToolResult:
    """Return the normalized public workflow contract.

    `interface.input_schema` lists exactly the inputs a caller may send to
    workflow_trigger. An input with a configured default is fixed for this
    workflow revision: it is left out of input_schema and shown in
    `interface.expected_inputs` with `default_configured: true` and
    `caller_may_supply: false`; sending it is refused.
    """
    return api_tool_response("workflow_contract", locals())


@mcp.tool()
def workflow_suggestions(workflow_id: str, project_name: str = "") -> McpToolResult:
    """Return repair suggestions for one workflow."""
    return api_tool_response("workflow_suggestions", locals())


@mcp.tool()
def workflow_trigger(
    project_name: str,
    workflow_id: str,
    payload: dict[str, object] | None = None,
    client_context: dict[str, object] | None = None,
    test_mode: bool = False,
    files: list[dict[str, object]] | None = None,
) -> McpToolResult:
    """Start the selected workflow in a concrete project.

    Discover workflows, read workflow_contract, and ask for missing required inputs
    before calling. For file inputs, send files with input_name, filename, mime_type,
    and content_base64 (strict base64, up to 10 files). The configured workflow
    upload limit applies to the combined decoded bytes. A list-of-files input
    takes one entry per file with the same input_name, in order.
    Never send server paths, URLs or invented artifact IDs as files.
    Pass declared inputs in payload. Inputs with a configured default are fixed
    (`caller_may_supply: false` in workflow_contract) and must not be sent: the
    workflow runs with the configured value and a supplied value is refused with
    workflow.input.override_forbidden. Returns job_id for status and approval polling,
    and job_url, the run's page, to give the user.
    """
    return api_tool_response("workflow_trigger", locals())


__all__ = [
    "project_connections",
    "project_create",
    "project_jobs",
    "project_list",
    "project_update",
    "workflow_contract",
    "workflow_list",
    "workflow_suggestions",
    "workflow_trigger",
    "workflow_validate",
]
