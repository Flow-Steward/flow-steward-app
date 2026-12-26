"""HTTP routes for the scoped approval queue."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from core.application.management import ServiceError


def register_job_approval_queue_routes(
    router: APIRouter,
    *,
    job_query_service: Callable[[], Any],
    request_scope: Callable[..., Any],
    service_error_response: Callable[[ServiceError], JSONResponse],
    api_error_response: Callable[..., JSONResponse],
) -> None:
    @router.get("/api/jobs/awaiting-approval/count", response_model=dict[str, int])
    def api_jobs_awaiting_approval_count(request: Request) -> JSONResponse:
        """Count approvals visible to the caller without resolving individual jobs."""
        try:
            total = job_query_service().count_awaiting_approval_jobs(scope=request_scope(request))
            return JSONResponse({"total": total})
        except ServiceError as exc:
            return service_error_response(exc)

    @router.get("/api/jobs/awaiting-approval")
    def api_jobs_awaiting_approval(
        request: Request,
        page: Annotated[
            int | None,
            Query(ge=1, description="Return one page with its total instead of the whole list."),
        ] = None,
        per_page: Annotated[
            int | None,
            Query(ge=1, le=200, description="Page size; implies page=1 when page is absent."),
        ] = None,
    ):
        """Return all jobs currently awaiting user approval across all projects.

        Without ``page``/``per_page`` the answer stays the whole scoped list.
        With either, it is one bounded page: ``{jobs, total, page, per_page,
        total_pages, has_more}``.

        Declared `def`, not `async def`: `list_awaiting_approval_jobs` is
        synchronous, and a blocking call in an async handler runs on the event
        loop and stalls the whole application (RD-002).
        """
        try:
            if page is not None or per_page is not None:
                page_payload = job_query_service().page_awaiting_approval_jobs(
                    page=page or 1,
                    per_page=per_page or 25,
                    scope=request_scope(request),
                )
                return JSONResponse(page_payload.dump())
            payload = job_query_service().list_awaiting_approval_jobs(
                scope=request_scope(request),
            )
        except Exception as exc:
            # Never answer an empty list on failure. The approvals drawer renders
            # an empty result as "No approvals are waiting", so swallowing the
            # error told operators there was nothing to decide while a run sat
            # blocked on a gate (AUDIT-038 symptom d). An error the UI can
            # distinguish is the whole point.
            return api_error_response(
                exc,
                request=request,
                fallback_message="Could not load jobs awaiting approval.",
            )
        return JSONResponse([row.dump() for row in payload])
