"""Browser-only ordinary Builder launch through shared durable admission."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from core.application.jobs.workflow_definition_snapshot_repository import (
    WorkflowDefinitionPinError,
    WorkflowRevisionChangedError,
)
from core.application.management import ServiceError
from core.application.management.command_models import WorkflowRunAcceptedView
from core.application.management.command_models_api_inputs import BuilderWorkflowRunInput
from core.application.management.guards import place_holds_permission
from core.entrypoints.api.idempotency_headers import validate_idempotency_key

_BROWSER_SESSION_REQUIRED = "An administrator or operator browser session is required"
#: A person limited to places starts a run where their role there holds it.
_RUN_PERMISSION = "workflows.run"


def create_builder_workflow_run_router(
    *,
    project_command_service: Callable[[], Any],
    request_scope: Callable[..., Any],
    service_error_response: Callable[..., Any],
    api_error_response: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["workflows-definition"])

    @router.post(
        "/api/workflows/{workflow_id}/run",
        response_model=WorkflowRunAcceptedView,
        operation_id="startBuilderWorkflowRun",
        responses={
            403: {"description": "An administrator or operator browser session is required"},
            409: {"description": "The workflow revision changed or the workflow is not runnable"},
        },
    )
    async def run_workflow(request: Request, workflow_id: str, command: BuilderWorkflowRunInput):
        # Middleware keeps session CSRF. Starting a run is operator work (ADR 0066
        # amendment, ADR 0075), so an admin or operator browser session may launch;
        # tokens use /api/workflow-runs and never acquire UI-channel authority here.
        # A person limited to places launches too when their role in the run's
        # project (or workflow) holds workflows.run (ADR 0076 section 8c); the
        # service checks the project again with every other rule.
        user = getattr(request.state, "auth_user", None)
        source = str(getattr(request.state, "auth_source", "") or "")
        principal_type = str(user.get("principal_type") or "") if isinstance(user, dict) else ""
        if (
            not isinstance(user, dict)
            or source not in {"local", "external"}
            or principal_type not in {"admin", "operator", "viewer"}
            or principal_type not in user.get("roles", [])
            or request.headers.get("authorization")
        ):
            raise HTTPException(status_code=403, detail=_BROWSER_SESSION_REQUIRED)
        scope = request_scope(
            request,
            project_id=command.project_id,
            workflow_id=workflow_id,
            default_actor="system",
        )
        if principal_type not in {"admin", "operator"} and not place_holds_permission(
            scope, command.project_id, _RUN_PERMISSION, workflow_id=workflow_id
        ):
            raise HTTPException(status_code=403, detail=_BROWSER_SESSION_REQUIRED)
        try:
            result = await run_in_threadpool(
                project_command_service().start_builder_workflow_run,
                workflow_id,
                command,
                idempotency_key=validate_idempotency_key(request.headers.get("Idempotency-Key")),
                scope=scope,
            )
            return result.dump()
        except WorkflowRevisionChangedError as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "workflow_revision_conflict",
                    "message": str(exc),
                },
            ) from exc
        except WorkflowDefinitionPinError as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "workflow_not_runnable",
                    "message": str(exc),
                    "issues": list(exc.issues),
                },
            ) from exc
        except ServiceError as exc:
            response = service_error_response(exc)
            if str((exc.payload or {}).get("code") or "") == "idempotency_in_progress":
                response.headers["Retry-After"] = str((exc.payload or {}).get("retry_after") or 2)
            return response
        except Exception as exc:
            return api_error_response(exc)

    return router
