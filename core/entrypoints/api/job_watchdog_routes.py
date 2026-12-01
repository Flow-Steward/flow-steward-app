"""Watchdog scan and recovery routes of the jobs API.

Split out of ``core.entrypoints.api.jobs`` unchanged. ``create_api_jobs_router``
calls ``register_job_watchdog_routes`` at the point where these routes used to
be declared, so the router's route order is the same as before.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from core.application.auth.enforce import require_roles
from core.application.auth.installation_admin import (
    INSTALLATION_ADMIN_REQUIRED_MESSAGE,
    is_installation_admin,
)
from core.application.jobs.terminal_persistence import cancel_job_terminally
from core.application.jobs.workflow_wait_projection import DURABLE_WAIT_STATUSES
from core.application.management import ServiceError, ServiceUnavailableError
from core.application.management.requests import RecoveryActionRequest

logger = logging.getLogger(__name__)

_MESSAGE_ADMIN_ROLE_REQUIRED = "Admin role required"


#: Statuses of a run that is still active: running, queued, or paused on a
#: durable wait (approval, timer, child). Retrying one needs an explicit force.
_RETRY_REQUIRES_FORCE_STATUSES = frozenset(
    {"pending", "resume_pending", "in_progress", *DURABLE_WAIT_STATUSES}
)


def register_job_watchdog_routes(
    router: APIRouter,
    *,
    job_query_service: Callable[[], Any],
    job_command_service: Callable[[], Any],
    request_scope: Callable[..., Any],
    optional_actor_username: Callable[..., str],
    service_error_response: Callable[..., JSONResponse],
    api_error_response: Callable[..., JSONResponse],
    get_logger_only: Callable[[], Any],
    watchdog_scan: Callable[..., dict],
    parse_worker_pid: Callable[[str | None], int | None],
    terminate_worker_pid: Callable[..., dict],
    append_runtime_journal: Callable[..., Any],
    build_rerun_workflow_selection: Callable[..., tuple[dict, dict]],
    load_replay_snapshot: Callable[[dict], dict[str, Any]],
    enqueue_task: Callable[..., int],
    retryable_interrupted_step_status: str,
    err_database_not_configured: str,
) -> None:
    """Register the watchdog scan, apply and recover routes on ``router``."""

    async def _filter_watchdog_payload_for_scope(
        payload: dict[str, Any],
        *,
        scope: Any,
    ) -> dict[str, Any]:
        visible: dict[str, Any] = dict(payload)
        query = job_query_service()
        for key, count_key in (
            ("detections", "detection_count"),
            ("applied", "applied_count"),
            ("recoveries", "recovery_count"),
            ("recoveries_applied", "recovery_applied_count"),
        ):
            rows = payload.get(key)
            if not isinstance(rows, list):
                visible[key] = []
                visible[count_key] = 0
                continue
            if not rows:
                visible[key] = []
                visible[count_key] = int(payload.get(count_key) or 0)
                continue
            scoped_rows: list[dict[str, Any]] = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                candidate_job_id = str(row.get("job_id") or "").strip()
                if not candidate_job_id:
                    continue
                try:
                    await query.get_job_status(candidate_job_id, scope=scope)
                except ServiceUnavailableError:
                    scoped_rows.append(dict(row))
                    continue
                except Exception:
                    continue
                scoped_rows.append(dict(row))
            visible[key] = scoped_rows
            visible[count_key] = len(scoped_rows)
        return visible

    @router.get(
        "/api/watchdog/jobs/scan",
        responses={405: {"description": "Use POST to apply watchdog actions"}},
    )
    async def api_watchdog_scan(request: Request, apply: bool = False):
        """Scan active jobs for stuck/orphaned conditions; optionally apply marks."""
        if apply:
            raise HTTPException(status_code=405, detail="Use POST to apply watchdog actions")
        bl = get_logger_only()
        if not bl:
            return JSONResponse({"error": err_database_not_configured}, status_code=503)
        try:
            payload = watchdog_scan(bl, apply=bool(apply))
            scope = request_scope(request)
            return JSONResponse(await _filter_watchdog_payload_for_scope(payload, scope=scope))
        except Exception as e:
            return api_error_response(e)

    @router.post(
        "/api/watchdog/jobs/scan",
        responses={403: {"description": "Administrator access required"}},
    )
    async def api_watchdog_scan_apply(request: Request):
        """Apply watchdog marks for stuck/orphaned jobs."""
        auth_user = getattr(request.state, "auth_user", None)
        if not isinstance(auth_user, dict):
            raise HTTPException(status_code=403, detail=_MESSAGE_ADMIN_ROLE_REQUIRED)
        try:
            require_roles(auth_user, {"admin"})
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=_MESSAGE_ADMIN_ROLE_REQUIRED) from exc
        # The scan marks stuck jobs of every account: an installation-wide action.
        if not is_installation_admin(auth_user):
            raise HTTPException(status_code=403, detail=INSTALLATION_ADMIN_REQUIRED_MESSAGE)
        bl = get_logger_only()
        if not bl:
            return JSONResponse({"error": err_database_not_configured}, status_code=503)
        try:
            payload = watchdog_scan(bl, apply=True)
            scope = request_scope(request)
            return JSONResponse(await _filter_watchdog_payload_for_scope(payload, scope=scope))
        except Exception as e:
            return api_error_response(e)

    @router.post(
        "/api/watchdog/jobs/{job_id}/recover",
        responses={403: {"description": "Administrator access required"}},
    )
    async def api_watchdog_recover(job_id: str, req: RecoveryActionRequest, request: Request):
        """Execute deterministic recovery action for stuck/orphaned jobs."""
        # Destructive watchdog recovery (kill/retry) is admin-only, mirroring the
        # adjacent POST /api/watchdog/jobs/scan apply route. Operator/write roles
        # alone must not be able to terminate workers or re-enqueue jobs.
        auth_user = getattr(request.state, "auth_user", None)
        if not isinstance(auth_user, dict):
            raise HTTPException(status_code=403, detail=_MESSAGE_ADMIN_ROLE_REQUIRED)
        try:
            require_roles(auth_user, {"admin"})
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=_MESSAGE_ADMIN_ROLE_REQUIRED) from exc
        scope = request_scope(request)
        bl = get_logger_only()
        try:
            await job_query_service().get_job_status(job_id, scope=scope)
        except ServiceUnavailableError:
            pass
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)
        if not bl:
            return JSONResponse({"error": err_database_not_configured}, status_code=503)
        job = bl.get_job(job_id)
        if not job:
            return JSONResponse({"error": "Job not found"}, status_code=404)

        action = str(req.action or "").strip().lower()
        reason = str(req.reason or "").strip() or "watchdog recovery action"
        actor_username = optional_actor_username(request)
        status = str(job.get("status") or "").strip().lower()
        terminal = {
            "completed",
            "failed",
            "cancelled",
            "max_iterations",
            retryable_interrupted_step_status,
        }

        if action == "kill":
            kill_result = {"attempted": False}
            worker_pid = parse_worker_pid(job.get("worker_id"))
            try:
                if worker_pid:
                    kill_result = terminate_worker_pid(worker_pid)
            except Exception:
                logger.exception(
                    "Watchdog kill of worker pid=%s failed job_id=%s", worker_pid, job_id
                )
                kill_result = {"attempted": True, "error": "worker_kill_failed", "pid": worker_pid}

            if status not in terminal:
                cancel_job_terminally(
                    bl,
                    job_id,
                    reason=f"Killed by watchdog action: {reason}"[:2000],
                    error_code="watchdog_killed",
                )

            append_runtime_journal(
                bl,
                job_id,
                event="watchdog_kill",
                reason=reason,
                detail={
                    "previous_status": status,
                    "worker_id": job.get("worker_id"),
                    "worker_pid": worker_pid,
                    "kill_result": kill_result,
                    "requested_by": actor_username,
                },
            )
            return JSONResponse(
                {
                    "status": "ok",
                    "action": "kill",
                    "job_id": job_id,
                    "kill_result": kill_result,
                }
            )

        if action != "retry":
            return JSONResponse({"error": f"Unsupported action '{action}'"}, status_code=400)

        if status in _RETRY_REQUIRES_FORCE_STATUSES and not req.force:
            return JSONResponse(
                {
                    "error": (
                        "Active job must be killed/cancelled before retry. Set force=true to override."
                    )
                },
                status_code=409,
            )

        project_id = job.get("project_id")
        if not project_id:
            return JSONResponse({"error": "Job has no project_id"}, status_code=400)
        run_cfg = job_command_service().load_project_run_config(str(project_id))
        project_name = run_cfg.get("project_name", "")
        try:
            replay_snapshot = load_replay_snapshot(job)
            rerun_extra_state, rerun_meta = build_rerun_workflow_selection(
                job,
                replay_snapshot=replay_snapshot,
            )
        except Exception as exc:
            from core.application.jobs.job_invocation_artifacts import JobReplaySnapshotError
            from core.application.workflows.serve_workflow_helpers import (
                WorkflowRerunSecretInputRequired,
            )

            if isinstance(exc, JobReplaySnapshotError):
                return JSONResponse(
                    {"error": exc.code, "code": exc.code},
                    status_code=400,
                )
            if isinstance(exc, WorkflowRerunSecretInputRequired):
                return JSONResponse({"error": str(exc)}, status_code=409)
            raise
        if status not in terminal:
            cancel_job_terminally(
                bl,
                job_id,
                reason=f"Retried by watchdog action: {reason}"[:2000],
                error_code="watchdog_retried",
            )
        enqueue_kwargs: dict[str, Any] = {
            "task_id": job["task_id"],
            "task_summary": job["task_summary"],
            "task_source": job.get("task_source", "manual"),
            "project_id": project_id,
            "project_name": project_name,
            "project_config": run_cfg,
            "mode": job.get("mode"),
            "extra_state": rerun_extra_state or None,
            "meta": rerun_meta or None,
        }
        enqueue_kwargs["test_mode"] = bool(replay_snapshot.get("test_mode"))
        enqueue_kwargs["replay_snapshot"] = replay_snapshot
        try:
            new_job_id = enqueue_task(**enqueue_kwargs)
        except ServiceError as exc:
            return service_error_response(exc)
        append_runtime_journal(
            bl,
            job_id,
            event="watchdog_retry",
            reason=reason,
            detail={
                "previous_status": status,
                "new_job_id": new_job_id,
                "force": bool(req.force),
                "requested_by": actor_username,
            },
        )
        return JSONResponse(
            {
                "status": "ok",
                "action": "retry",
                "job_id": job_id,
                "new_job_id": str(new_job_id),
            }
        )
