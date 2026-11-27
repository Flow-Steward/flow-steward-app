"""Authorize an artifact before a direct extension receives its read capability."""

from collections.abc import Callable
from typing import Any

from core.application.auth.permissions import PERMISSIONS, token_grants_permission
from core.application.management.errors import ServiceError, ServiceForbiddenError
from core.application.management.scope import ScopeContext

ArtifactInputAuthorizer = Callable[[str, dict[str, Any], ScopeContext], None]


def authorize_direct_artifact_input(
    artifact_id: str,
    metadata: dict[str, Any],
    scope: ScopeContext,
    *,
    get_job_artifact_download: Callable[..., Any],
) -> None:
    """Use trusted producer provenance and the same policy as a job download."""
    denied = "Artifact access denied"
    owner = metadata.get("owner_scope")
    if (
        metadata.get("artifact_id") != artifact_id
        or not isinstance(owner, dict)
        or owner.get("account_id") != scope.account_id
    ):
        raise ServiceForbiddenError(denied)

    scoped = bool(
        scope.allowed_project_ids
        or scope.allowed_workspace_ids
        or scope.allowed_workflow_ids
        or scope.project_permissions is not None
        or scope.workspace_permissions is not None
        or scope.workflow_permissions is not None
        or scope.project_workflow_ids is not None
    )
    person = scope.permissions is not None
    machine = scope.auth_source == "machine" and bool(scope.token_scopes)
    origin = str(metadata.get("producer_job_id") or owner.get("job_id") or "").strip()
    if not origin:
        # Legacy no-job handles have no proof of sharing within a restricted place.
        if scoped or not (person or machine):
            raise ServiceForbiddenError(denied)
        return
    if person:
        can_read_jobs = "jobs.read" in (scope.permissions or ())
    else:
        can_read_jobs = machine and token_grants_permission(
            PERMISSIONS["jobs.read"], scope.token_scopes
        )
    if not can_read_jobs:
        raise ServiceForbiddenError(denied)
    try:
        get_job_artifact_download(origin, artifact_id, scope=scope)
    except ServiceError as exc:
        if exc.status_code >= 500:
            raise
        raise ServiceForbiddenError(denied) from exc
