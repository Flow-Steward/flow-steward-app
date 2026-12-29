"""Scoped job detail, report, event and artifact HTTP routes."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response

from core.application.knowledge_base.restricted_run import RestrictedRunError, RunView
from core.application.management import ServiceError
from core.entrypoints.api.artifact_responses import (
    artifact_download_response,
    artifact_preview_response,
)
from core.entrypoints.api.report_download import (
    REPORT_DOWNLOAD_TOKEN_PATTERN,
    report_download_response,
    valid_report_download_token,
)


def _job_report_json(payload: dict[str, Any]) -> bytes:
    """Serialize an already-redacted report with the download's native scalar policy."""
    return json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":")).encode(
        "utf-8"
    )


@dataclass(frozen=True)
class JobDetailRouteDependencies:
    """Existing scoped services and response adapters used by job detail routes."""

    api_error_response: Callable[..., JSONResponse]
    err_database_not_configured: str
    get_logger_only: Callable[[], Any]
    job_command_service: Callable[[], Any]
    job_query_service: Callable[[], Any]
    request_scope: Callable[..., Any]
    service_error_response: Callable[..., JSONResponse]


def register_job_detail_routes(router: APIRouter, dependencies: JobDetailRouteDependencies) -> None:
    """Attach detail, report and artifact routes in their existing router position."""
    api_error_response = dependencies.api_error_response
    err_database_not_configured = dependencies.err_database_not_configured
    get_logger_only = dependencies.get_logger_only
    job_command_service = dependencies.job_command_service
    job_query_service = dependencies.job_query_service
    request_scope = dependencies.request_scope
    service_error_response = dependencies.service_error_response

    @router.get("/api/jobs/{job_id}/report")
    async def api_job_diagnostic_report(
        request: Request,
        job_id: str,
        download_token: Annotated[
            str | None,
            Query(min_length=16, max_length=64, pattern=REPORT_DOWNLOAD_TOKEN_PATTERN),
        ] = None,
    ):
        """Download the complete redacted persisted diagnostic report."""
        filename = f"flow-steward-job-{quote(str(job_id or 'report'))}-report.json"
        if download_token and valid_report_download_token(download_token):
            # Access is checked before the attachment starts streaming: once the
            # headers are flushed, an authorization failure can no longer be an error.
            try:
                query_service = job_query_service()
                scope = request_scope(request)
                await asyncio.to_thread(
                    query_service.validate_job_diagnostic_report_access,
                    job_id,
                    scope=scope,
                )
            except ServiceError as e:
                return service_error_response(e)
            except Exception as e:
                return api_error_response(e)

            def _render_report() -> bytes:
                payload = asyncio.run(
                    query_service.get_job_diagnostic_report(
                        job_id,
                        scope=scope,
                    )
                )
                return _job_report_json(payload)

            return report_download_response(
                request,
                filename=filename,
                download_token=download_token,
                render=_render_report,
            )

        try:
            payload = await job_query_service().get_job_diagnostic_report(
                job_id,
                scope=request_scope(request),
            )
            return Response(
                _job_report_json(payload),
                media_type="application/json",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)

    @router.get("/api/jobs/{job_id}/result")
    async def api_job_result(
        request: Request,
        job_id: str,
        include_messages_limit: Annotated[int, Query(ge=1, le=2000)] = 100,
        include_logs_limit: Annotated[int, Query(ge=1, le=2000)] = 50,
        view: Annotated[Literal["full", "model", "model_compact"], Query()] = "full",
    ):
        """Return the canonical agent handoff bundle for one scoped job.

        ``view=model`` replaces every workflow report in the bundle with its
        bounded preview; MCP tools read this view. ``view=model_compact`` skips diagnostic evidence.
        """
        from core.application.reports.job_result_bundle import build_job_result_bundle

        try:
            return await build_job_result_bundle(
                job_query_service=job_query_service(),
                job_id=job_id,
                scope=request_scope(request),
                include_messages_limit=include_messages_limit,
                include_logs_limit=include_logs_limit,
                model_safe=view != "full",
                include_evidence=view != "model_compact",
            )
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)

    @router.get("/api/jobs/{job_id}/workflow-report")
    async def api_job_workflow_report(request: Request, job_id: str):
        """Return the report the run returned: a model-safe part and the full snapshot.

        ``model`` holds the job state and the report's bounded preview;
        ``snapshot`` is the ReportSnapshot for a report viewer, or null while
        the run is going or when it returned no report.
        """
        from core.application.jobs.workflow_run_report import workflow_run_report

        try:
            status = await job_query_service().get_job_status(
                job_id, scope=request_scope(request), include_workflow_result=True
            )
            return workflow_run_report(status)
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)

    @router.get("/api/jobs/{job_id}/trace")
    def api_job_trace(
        request: Request,
        job_id: str,
        limit: Annotated[int, Query()] = 500,
    ):
        """Return one scoped trace projection for a job."""
        try:
            payload = job_query_service().get_trace(
                job_id,
                limit=limit,
                scope=request_scope(request),
            )
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)
        return JSONResponse(payload.dump())

    @router.get("/api/jobs/{job_id}/incident")
    def api_job_incident_drilldown(
        request: Request, job_id: str, limit: Annotated[int, Query(ge=1, le=200)] = 100
    ):
        """Return one-shot incident drill-down payload to locate root cause fast."""
        try:
            payload = job_query_service().get_incident_drilldown(
                job_id,
                limit=limit,
                scope=request_scope(request),
            )
        except ServiceError as e:
            return service_error_response(e, request)
        except Exception as e:
            return api_error_response(e, request=request)
        return JSONResponse(payload.dump())

    @router.delete("/api/jobs/{job_id}")
    async def api_job_delete(request: Request, job_id: str):
        """Trash (soft-delete) one job. Logs and observability data are preserved."""
        try:
            payload = job_command_service().delete_job(
                job_id,
                scope=request_scope(request),
            )
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)
        return JSONResponse({"status": payload.status, "job_id": payload.job_id})

    @router.get("/api/jobs/{job_id}/usage-breakdown")
    def api_job_usage_breakdown(request: Request, job_id: str):
        """Return per-agent, per-model token usage breakdown for a job."""
        try:
            payload = job_query_service().get_usage_breakdown(
                job_id,
                scope=request_scope(request),
            )
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)
        return JSONResponse(payload.dump())

    @router.get("/api/jobs/{job_id}/events")
    def api_job_events(
        request: Request,
        job_id: str,
        since_id: str = "",
        limit: Annotated[int, Query(ge=1, le=2000)] = 200,
    ):
        """Return incremental semantic events for a job. Supports opaque ?since_id cursors."""
        try:
            payload = job_query_service().list_events(
                job_id,
                since_id=since_id,
                limit=limit,
                scope=request_scope(request),
            )
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)
        return JSONResponse(payload.dump())

    @router.get("/api/jobs/{job_id}/messages")
    def api_job_messages(
        request: Request,
        job_id: str,
        since_id: str = "",
        before_id: str = "",
        newest: bool = False,
        step_id: str = "",
        producer: str = "",
        skill: str = "",
        status: str = "",
        limit: int = 25,
    ):
        """Return AgentMessageV1 rows for a job with incremental + attribute filters."""
        try:
            payload = job_query_service().list_messages(
                job_id,
                since_id=since_id,
                before_id=before_id,
                newest=newest,
                step_id=step_id,
                producer=producer,
                skill=skill,
                status=status,
                limit=limit,
                scope=request_scope(request),
            )
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)
        return JSONResponse(payload.dump())

    @router.get("/api/jobs/{job_id}/messages/{message_id}/output-value")
    def api_job_step_output_value(request: Request, job_id: str, message_id: str, field: str = ""):
        """Return the full value of one step output that Job Details shows cut short."""
        try:
            payload = job_query_service().get_step_output_value(
                job_id,
                message_id,
                field,
                scope=request_scope(request),
            )
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)
        return JSONResponse(payload)

    @router.get("/api/jobs/{job_id}/attachments/{attachment_id}")
    async def api_job_attachment_download(request: Request, job_id: str, attachment_id: str):
        """Download a persisted job attachment after normal job read authorization."""
        try:
            status = await job_query_service().get_job_status(
                job_id,
                scope=request_scope(request),
            )
            if status.restricted:
                raise RestrictedRunError(
                    RunView(restricted=status.restricted_by == "knowledge_base")
                )
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)

        bl = get_logger_only()
        if not bl or not hasattr(bl, "get_attachments"):
            return JSONResponse({"error": err_database_not_configured}, status_code=503)

        try:
            attachments = bl.get_attachments(job_id)
        except Exception as e:
            return api_error_response(e)

        selected = None
        normalized_attachment_id = str(attachment_id or "").strip()
        for attachment in attachments or []:
            row_id = str((attachment or {}).get("id") or "").strip()
            if row_id == normalized_attachment_id:
                selected = dict(attachment)
                break
        if selected is None:
            return JSONResponse({"error": "Attachment not found"}, status_code=404)

        content = selected.get("content")
        if content is None:
            return JSONResponse({"error": "Attachment content is unavailable"}, status_code=404)
        if not isinstance(content, bytes):
            content = bytes(content)

        filename = str(selected.get("filename") or "attachment.bin").strip() or "attachment.bin"
        media_type = (
            str(selected.get("mime_type") or "application/octet-stream").strip()
            or "application/octet-stream"
        )
        disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
        return Response(
            content=content,
            media_type=media_type,
            headers={"Content-Disposition": disposition},
        )

    @router.get("/api/jobs/{job_id}/artifacts/{artifact_id}")
    def api_job_artifact_download(request: Request, job_id: str, artifact_id: str):
        """Authorize an artifact, then redirect to storage or stream it back.

        Authorization always runs first. A backend that can grant a browser URL
        keeps the redirect, so S3 downloads never travel through this process.
        ``local_fs`` has no such URL, and streaming the authorized object is the
        only way its artifacts can be downloaded at all.
        """
        try:
            download = job_query_service().get_job_artifact_download(
                job_id,
                artifact_id,
                scope=request_scope(request),
            )
            return artifact_download_response(download)
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)

    @router.get("/api/jobs/{job_id}/artifacts/{artifact_id}/preview")
    async def api_job_artifact_preview(request: Request, job_id: str, artifact_id: str):
        """Serve a generated file the run view can show: image, PDF, text or document.

        Same authorization as a download. Only types a browser renders without
        running anything are served inline (no SVG, no HTML), within a size
        bound (``FS_FILE_PREVIEW_MAX_BYTES``), and from any storage backend: the body is read here rather than
        redirected, because a storage URL is another origin the page's image
        and connect policies do not allow. TXT, Markdown and JSON come back as UTF-8
        ``text/plain`` for the page to show as characters. XLSX, XLS, CSV and
        DOCX come back as opaque bytes that the page's own previewer reads
        (ADR 0080); nothing is converted here.
        """
        try:
            download = job_query_service().get_job_artifact_download(
                job_id,
                artifact_id,
                scope=request_scope(request),
            )
            return await artifact_preview_response(download)
        except ServiceError as e:
            return service_error_response(e)
        except Exception as e:
            return api_error_response(e)
