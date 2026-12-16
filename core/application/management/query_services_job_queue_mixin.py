# ruff: noqa: F403, F405
# mypy: ignore-errors
"""Job queues read by operators: the pending-approvals queue and one project's jobs."""

from __future__ import annotations

from core.application.jobs.query_scope import job_row_in_scope
from core.application.observability_vocabulary import job_status_filter_statuses
from core.application.workflows.workflow_run_title import job_run_title

from .approval_assignees import (
    ApprovalAssigneeRepository,
    assignment_view,
    job_workflow_ids,
    may_decide_step,
    step_approvers,
)
from .query_models import AwaitingApprovalJobsPageView
from .query_services_common import *  # NOSONAR
from .query_services_job_core_mixin import job_page_window, job_status_filter_values

#: Page-size ceiling of the pending-approvals page.
_APPROVALS_PAGE_MAX = 200


def _review_roots(bl: Any, job_ids: list[str]) -> dict[str, dict[str, Any]]:
    """The top of each approval holder's Invoke chain; none when the store cannot say."""
    reader = getattr(bl, "read_review_roots", None)
    ids = [job_id for job_id in job_ids if job_id]
    if not callable(reader) or not ids:
        return {}
    from core.application.workflows.approval_waiting_propagation import invoke_chain_max_depth

    try:
        roots = reader(job_ids=ids, max_depth=max(1, invoke_chain_max_depth()))
    except Exception as exc:
        # The list still answers: each job then opens as itself.
        logger.warning("read_review_roots failed: %s", exc)
        return {}
    return roots if isinstance(roots, dict) else {}


def _queue_row_workflow_ids(row: dict[str, Any]) -> list[str]:
    return job_workflow_ids(
        row, meta={"selected_workflow_id": row.get("meta_selected_workflow_id")}
    )


def _queue_assignments(
    bl: Any, scope: ScopeContext, rows: list[dict[str, Any]]
) -> list[dict[str, Any] | None]:
    """``can_decide`` and ``approvers`` of each waiting approval (ADR 0082).

    One query for the whole queue, whatever its length. The step is the one the
    store reports waiting (``approval_step_id``); the workflow ids are the job's
    own, as in the decision check. When the assignments cannot be read every row
    keeps the fields absent and the decision check still applies.
    """
    conn = getattr(bl, "conn", None)
    if not rows or conn is None or not callable(getattr(conn, "cursor", None)):
        return [None] * len(rows)
    workflow_ids = [_queue_row_workflow_ids(row) for row in rows]
    try:
        grouped = ApprovalAssigneeRepository(
            conn, account_id=getattr(scope, "account_id", None)
        ).approvers_by_step({workflow for ids in workflow_ids for workflow in ids})
    except Exception as exc:
        logger.warning("Could not read the approvers of the approvals queue: %s", exc)
        return [None] * len(rows)
    restricted_workflows = {
        workflow_id for (workflow_id, _step), people in grouped.items() if people
    }
    assignments = []
    for row, ids in zip(rows, workflow_ids, strict=True):
        raw_step_id = row.get("approval_step_id")
        step_id = raw_step_id.strip() if isinstance(raw_step_id, str) else ""
        if not ids or (not step_id and restricted_workflows.intersection(ids)):
            # With no waiting step we cannot distinguish an unrestricted gate
            # from an assigned one. Match the decision check without another query.
            assignments.append({"can_decide": False, "approvers": []})
            continue
        assignments.append(
            assignment_view(
                scope,
                step_approvers(grouped, workflow_ids=ids, step_id=step_id),
                project_id=row.get("project_id"),
                workflow_id=ids[0] if ids else None,
            )
        )
    return assignments


def _approver_only_rows(bl: Any, scope: ScopeContext, rows: list[dict[str, Any]]) -> set[int]:
    """Indexes of the out-of-reach rows whose waiting step lists the caller as approver.

    An assigned approver receives the approval even where their places do not reach
    the run (ADR 0076 section 8c, 2026-12-16). Only a signed-in person of the same
    account; a token-scoped caller never. A failed read adds nothing.
    """
    from core.application.auth.principal import is_token_scoped_principal

    conn = getattr(bl, "conn", None)
    if not rows or conn is None or is_token_scoped_principal(scope):
        return set()
    candidates = [
        (index, row)
        for index, row in enumerate(rows)
        if str(row.get("account_id") or "") == str(scope.account_id or "")
        and str(row.get("approval_step_id") or "").strip()
    ]
    if not candidates:
        return set()
    workflow_ids = {index: _queue_row_workflow_ids(row) for index, row in candidates}
    try:
        grouped = ApprovalAssigneeRepository(
            conn, account_id=getattr(scope, "account_id", None)
        ).approver_ids_by_step({workflow for ids in workflow_ids.values() for workflow in ids})
    except Exception as exc:
        logger.warning("Could not read the approvers of the approvals queue: %s", exc)
        return set()
    found: set[int] = set()
    for index, row in candidates:
        step = str(row.get("approval_step_id") or "").strip()
        listed: set[str] = set()
        for workflow in workflow_ids[index]:
            listed.update(grouped.get((workflow, step), ()))
        if listed and may_decide_step(scope, listed):
            found.add(index)
    return found


class JobQueryServiceQueueMixin:
    def list_awaiting_approval_jobs(
        self, *, scope: ScopeContext | None = None
    ) -> list[AwaitingApprovalJobView]:
        resolved = self._scope(scope)
        bl = self._get_logger()
        if not bl:
            raise ServiceUnavailableError(DATABASE_NOT_CONFIGURED_MESSAGE)
        try:
            jobs = bl.get_awaiting_approval_jobs(account_id=resolved.account_id)
        except Exception as exc:
            # An empty list renders as "No approvals are waiting", so returning
            # one on failure tells the operator there is nothing to decide.
            # That is the worst possible failure mode for this surface: someone
            # shown an error goes looking, someone told the queue is empty does
            # not. Fail loudly instead (AUDIT-038 symptom d).
            logger.warning("list_awaiting_approval_jobs failed: %s", exc)
            raise ServiceUnavailableError("Approvals queue unavailable") from exc
        every_row = [dict(job) for job in (jobs or []) if isinstance(job, dict)]
        reached = [job_row_in_scope(resolved, job) for job in every_row]
        approver_only = _approver_only_rows(
            bl,
            resolved,
            [job if not ok else {} for job, ok in zip(every_row, reached, strict=True)],
        )
        raw_rows = [
            job
            for index, (job, ok) in enumerate(zip(every_row, reached, strict=True))
            if ok or index in approver_only
        ]
        only_ids = {id(every_row[index]) for index in approver_only}
        rows = [self._serialize_awaiting_approval_job_row(dict(job)) for job in raw_rows]
        for raw, row, assignment in zip(
            raw_rows, rows, _queue_assignments(bl, resolved, raw_rows), strict=True
        ):
            if assignment is not None:
                row.update(assignment)
            if id(raw) in only_ids:
                # The approval itself, and nothing else of the run, is theirs.
                row["can_decide"] = True
        roots = _review_roots(bl, [str(row.get("id") or "") for row in rows])
        for row in rows:
            root = roots.get(str(row.get("id") or ""))
            # A chain stays inside one project; anything else is its own root.
            if root and str(root.get("root_project_id") or "") == str(row.get("project_id") or ""):
                row["root_job_id"] = str(root.get("root_job_id") or "") or row.get("id")
                row["root_workflow"] = root.get("root_workflow") or row.get("selected_workflow")
            else:
                row["root_job_id"] = row.get("id")
                row["root_workflow"] = row.get("selected_workflow")
        return [AwaitingApprovalJobView.model_validate(row) for row in rows]

    def page_awaiting_approval_jobs(
        self,
        *,
        page: int = 1,
        per_page: int = 25,
        scope: ScopeContext | None = None,
    ) -> AwaitingApprovalJobsPageView:
        """One bounded page of the scoped approvals queue, newest first, with its total.

        The page is cut from the queue after the scope filter, so ``total`` and
        ``has_more`` describe exactly what this caller may decide.
        """
        normalized_page, normalized_per_page, offset = job_page_window(
            page=page, per_page=per_page or 25, offset=0, cap=_APPROVALS_PAGE_MAX
        )
        jobs = self.list_awaiting_approval_jobs(scope=scope)
        total = len(jobs)
        page_jobs = jobs[offset : offset + normalized_per_page]
        return AwaitingApprovalJobsPageView(
            jobs=page_jobs,
            total=total,
            page=normalized_page,
            per_page=normalized_per_page,
            total_pages=max(1, -(-total // normalized_per_page)),
            has_more=offset + len(page_jobs) < total,
        )

    def list_project_jobs(
        self,
        project_id: Any,
        *,
        page: int = 1,
        per_page: int = 25,
        status: str = "",
        scope: ScopeContext | None = None,
    ) -> ProjectJobsListView:
        resolved = self._scope(scope, project_id=project_id)
        bl = self._get_logger()
        if not bl:
            raise ServiceUnavailableError(DATABASE_NOT_CONFIGURED_MESSAGE)
        normalized_project_id = coerce_optional_project_id(project_id)
        if normalized_project_id is None:
            raise ServiceNotFoundError(PROJECT_NOT_FOUND_MESSAGE)
        project = bl.get_project(normalized_project_id)
        if not project:
            raise ServiceNotFoundError(PROJECT_NOT_FOUND_MESSAGE)
        require_project_access(resolved, project)

        normalized_per_page = max(1, min(int(per_page or 25), 500))
        normalized_page = max(1, int(page or 1))
        offset = (normalized_page - 1) * normalized_per_page
        # Status (group keys select their whole group) and the caller's workflow
        # restrictions filter in the store, before the page and the total.
        filters: dict[str, Any] = {}
        statuses = job_status_filter_statuses(job_status_filter_values(status))
        if statuses:
            filters["status"] = statuses
        if resolved.workflow_id:
            filters["workflow_id"] = str(resolved.workflow_id)
        if resolved.allowed_workflow_ids:
            filters["workflow_ids"] = sorted(resolved.allowed_workflow_ids)
        limited_workflows = (resolved.project_workflow_ids or {}).get(str(normalized_project_id))
        if limited_workflows is not None:
            # A project reached only through workflow grants lists only their runs.
            allowed_here = set(limited_workflows)
            if resolved.allowed_workflow_ids:
                allowed_here &= set(resolved.allowed_workflow_ids)
            filters["workflow_ids"] = sorted(allowed_here) or [""]
        rows = (
            bl.get_jobs(normalized_project_id, limit=normalized_per_page, offset=offset, **filters)
            if hasattr(bl, "get_jobs")
            else []
        )
        total = (
            bl.count_jobs(normalized_project_id, **filters)
            if hasattr(bl, "count_jobs")
            else len(rows)
        )

        serialized_rows: list[ProjectJobRowView] = []
        for row in rows or []:
            payload = {
                key: self._serialize_project_job_value(value)
                for key, value in self._project_job_row_payload(row).items()
            }
            run_title = job_run_title(payload)
            display_summary = run_title or self._build_display_summary(payload.get("task_summary"))
            payload["display_summary"] = display_summary or str(payload.get("task_summary") or "")
            payload["run_title"] = run_title or None
            serialized_rows.append(ProjectJobRowView.model_validate(payload))

        return ProjectJobsListView(
            jobs=serialized_rows,
            total=int(total or 0),
            page=normalized_page,
            per_page=normalized_per_page,
            total_pages=max(1, -(-int(total or 0) // normalized_per_page)),
        )


__all__ = ["JobQueryServiceQueueMixin"]
