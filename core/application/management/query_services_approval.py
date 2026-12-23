# ruff: noqa: F403, F405
from __future__ import annotations

from typing import Any

from core.application.auth.principal import is_token_scoped_principal
from core.application.jobs.public_approval_serializer import (
    serialize_approval_history_entry,
    serialize_token_approval_payload,
)
from core.application.jobs.workflow_identity import resolve_job_workflow_id
from core.application.reports.ui_projection_artifacts import project_artifact_handle_values
from core.application.workflows.approval_review import REVIEW_PAYLOAD_KEY

from .approval_assignees import (
    DECIDE_PERMISSION,
    assigned_approver_of_step,
    job_workflow_ids,
    read_step_assignment,
)
from .approval_decision_service import ApprovalDecisionService
from .guards import (
    ACCESS_DENIED_MESSAGE,
    place_holds_permission,
    require_workflow_permission,
    workflow_in_scope_limit,
)
from .query_services_common import *  # NOSONAR


def job_in_section(job: dict[str, Any], *, project_id: str | None, workflow_id: str | None) -> bool:
    """Whether a job belongs to the section (project and workflow) it is opened from.

    Without a section pair the caller is not a section page and nothing is
    narrowed; with one, both must match the job's own project and workflow.
    """
    if not project_id and not workflow_id:
        return True
    return str(job.get("project_id") or "") == str(project_id or "") and (
        resolve_job_workflow_id(job) == str(workflow_id or "")
    )


def _review_decide_allowed(
    scope: ScopeContext,
    gate: Any,
    account_may_decide: bool,
    *,
    workflow_id: str | None = None,
) -> bool:
    """Whether the caller decides the review this gate holds (ADR 0076 section 8c).

    The gate's own ``can_decide`` (assigned approvers, and for a person limited to
    places the permission in the run's workflow) refuses first. A person limited to
    places then decides by ``approvals.decide`` in the gate's place, which a role of a
    place may hold above their own role, exactly as the decision check does; the most
    specific grant decides, so a grant on the gate's workflow (``workflow_id``, the
    workflow of the job holding the gate) counts. Anybody else decides by their own
    right (``account_may_decide``).
    """
    verdict = getattr(gate, "can_decide", None)
    if verdict is False:
        return False
    if scope.project_permissions is not None:
        if verdict is True:
            return True
        return place_holds_permission(
            scope,
            getattr(gate, "project_id", None),
            DECIDE_PERMISSION,
            workflow_id=workflow_id or None,
        )
    return bool(account_may_decide)


def _is_token_principal(scope: ScopeContext) -> bool:
    return is_token_scoped_principal(scope)


def _gate_assignment(
    bl: Any, scope: ScopeContext, job: dict[str, Any], payload: Any
) -> dict[str, Any] | None:
    """``can_decide`` and ``approvers`` of the gate (ADR 0082), or ``None`` if unreadable.

    The step is the one the decision check reads (the gate payload's ``step_id``),
    with the job's current step when the payload has none; the workflow ids are the
    job's own, as in the check. A failed read is logged and leaves the fields
    absent: the decision check still applies.
    """
    step_id = ""
    if isinstance(payload, dict):
        step_id = str(payload.get("step_id") or "").strip()
    step_id = step_id or str(job.get("current_step_id") or "").strip()
    try:
        return read_step_assignment(
            getattr(bl, "conn", None),
            scope,
            workflow_ids=job_workflow_ids(job),
            step_id=step_id,
            project_id=job.get("project_id"),
            account_id=job.get("account_id"),
        )
    except Exception as exc:
        logger.warning("Could not read the approvers of job %s: %s", job.get("id"), exc)
        return None


def _approver_of_waiting_step(bl: Any, scope: ScopeContext, job: dict[str, Any]) -> bool:
    """Whether the caller is an assigned approver of the step ``job`` waits on."""
    try:
        return assigned_approver_of_step(
            getattr(bl, "conn", None),
            scope,
            workflow_ids=job_workflow_ids(job),
            step_id=job.get("current_step_id"),
            account_id=job.get("account_id"),
        ) and str(job.get("account_id") or scope.account_id or "") == str(scope.account_id or "")
    except Exception as exc:
        logger.warning("Could not read the approvers of job %s: %s", job.get("id"), exc)
        return False


class ApprovalQueryService:
    def __init__(
        self,
        *,
        get_logger: Callable[[], Any],
        get_thread_state_snapshot: Callable[[str], Any],
        approval_fallback_payload: Callable[[dict[str, Any]], dict[str, Any]],
        to_json_obj: Callable[[Any], Any] | None = None,
        get_project_by_id: Callable[[Any], dict[str, Any] | None] | None = None,
        resolve_artifact: Callable[[str], dict[str, Any] | None] | None = None,
    ):
        self._get_logger = get_logger
        self._get_thread_state_snapshot = get_thread_state_snapshot
        self._approval_fallback_payload = approval_fallback_payload
        self._to_json_obj = to_json_obj or (lambda value: value)
        self._get_project_by_id = get_project_by_id
        self._resolve_artifact = resolve_artifact

    def _public_review(self, job: dict[str, Any], review: Any) -> dict[str, Any] | None:
        """The review a caller who may see the job is shown, original files included."""
        from core.application.jobs.workflow_run_projection import public_review_projection

        return public_review_projection(review, job=job, resolve_artifact=self._resolve_artifact)

    def _project(self, bl: Any, project_id: Any) -> dict[str, Any] | None:
        if project_id in (None, ""):
            return None
        if self._get_project_by_id is not None:
            return self._get_project_by_id(str(project_id))
        return bl.get_project(str(project_id))

    @staticmethod
    def _scope(scope: ScopeContext | None, *, project_id: Any = None) -> ScopeContext:
        return _service_scope(scope, project_id=project_id)

    @staticmethod
    def _require_job(bl: Any, job_id: str) -> dict[str, Any]:
        job = bl.get_job(job_id) if hasattr(bl, "get_job") else None
        if not job:
            raise ServiceNotFoundError("Job not found")
        return dict(job) if isinstance(job, dict) else job

    @staticmethod
    def _require_job_workflow_access(scope: ScopeContext, job: dict[str, Any]) -> None:
        if "account_id" in job or not job.get("project_id"):
            require_account_access(scope, job)
        workflow_id = resolve_job_workflow_id(job)
        require_workflow_access(scope, workflow_id)
        project_id = job.get("project_id")
        if not workflow_in_scope_limit(scope, project_id, workflow_id):
            raise ServiceForbiddenError(ACCESS_DENIED_MESSAGE)
        if scope.project_permissions is not None:
            require_workflow_permission(scope, project_id, workflow_id, "jobs.read")

    def get_current_gate(
        self, job_id: str, *, scope: ScopeContext | None = None
    ) -> ApprovalGateView:
        bl = self._get_logger()
        if not bl:
            raise ServiceUnavailableError(DATABASE_NOT_CONFIGURED_MESSAGE)
        job = self._require_job(bl, str(job_id))
        resolved = self._scope(scope, project_id=job.get("project_id"))
        project = self._project(bl, job.get("project_id"))
        approver_only = False
        try:
            if project:
                require_project_access(resolved, project)
            self._require_job_workflow_access(resolved, job)
        except ServiceForbiddenError:
            # An assigned approver of the step the job waits on reads this gate, and
            # only it, even where their places do not reach the run.
            if not _approver_of_waiting_step(bl, resolved, job):
                raise
            approver_only = True

        if str(job.get("status") or "").strip() != "awaiting_approval":
            raise ServiceConflictError(
                "Job is not awaiting approval",
                payload={
                    "error": "Job is not awaiting approval",
                    "code": "approval_not_awaiting",
                },
            )

        thread_id = str(job.get("thread_id") or "").strip()
        if not thread_id:
            raise ServiceError("No thread_id for job", status_code=500)

        payload: dict[str, Any] = {}
        try:
            from core.application.jobs.workflow_run_projection import (
                MultipleApprovalGatesUnsupported,
                ensure_single_approval_interrupt,
            )

            state = self._get_thread_state_snapshot(thread_id)
            if not state:
                raise RuntimeError("state unavailable")
            interrupt = ensure_single_approval_interrupt(state)
            if interrupt is None:
                from core.application.orchestration.approval_payload import (
                    state_based_approval_payload,
                )

                payload_value = state_based_approval_payload(getattr(state, "values", {}) or {})
            else:
                payload_value = getattr(interrupt, "value", {})
            payload = self._to_json_obj(payload_value) or {}
            raw_interrupt_id = getattr(interrupt, "id", None) or getattr(
                interrupt, "interrupt_id", None
            )
            interrupt_id = (
                str(raw_interrupt_id).strip()
                if isinstance(raw_interrupt_id, (str, int, uuid.UUID))
                else ""
            )
            if isinstance(payload, dict) and interrupt_id and not payload.get("interrupt_id"):
                payload["interrupt_id"] = interrupt_id
        except MultipleApprovalGatesUnsupported as exc:
            raise ServiceConflictError(
                str(exc),
                payload={"error": str(exc), "code": exc.code},
            ) from exc
        except Exception as exc:
            logger.warning("Could not read interrupt payload: %s", exc)
            payload = {}

        if not isinstance(payload, dict) or not payload:
            payload = self._approval_fallback_payload(job)
        state_approval_id = ApprovalDecisionService.state_based_approval_id(job)
        if state_approval_id and isinstance(payload, dict) and not payload.get("approval_id"):
            # A Test Run parks at a phase completion gate by state, so there is no
            # interrupt to read the gate identity from. Without this the surface
            # answered `approval_id: null` and `allowed_actions: []`, leaving the
            # operator a visible approval with no way to act on it (AUDIT-038
            # symptom b). The id is a server-side fact from the job row.
            payload["approval_id"] = state_approval_id
        if isinstance(payload, dict):
            payload["allowed_actions"] = ApprovalDecisionService.normalized_allowed_actions(payload)
        # The captured review leaves the raw payload and is shown in its public
        # shape only, to browser and token callers alike.
        review = (
            self._public_review(job, payload.pop(REVIEW_PAYLOAD_KEY, None))
            if isinstance(payload, dict)
            else None
        )
        # Read before the token serializer narrows the payload: the gate's step id.
        assignment = _gate_assignment(bl, resolved, job, payload)
        if approver_only:
            gate_step = (
                str((payload or {}).get("step_id") or "").strip()
                if isinstance(payload, dict)
                else ""
            )
            # A gate of another step than the one the person is listed on is not theirs.
            if (
                gate_step
                and gate_step != str(job.get("current_step_id") or "").strip()
                and not assigned_approver_of_step(
                    getattr(bl, "conn", None),
                    resolved,
                    workflow_ids=job_workflow_ids(job),
                    step_id=gate_step,
                    account_id=job.get("account_id"),
                )
            ):
                raise ServiceForbiddenError(ACCESS_DENIED_MESSAGE)
            assignment = {**(assignment or {}), "can_decide": True}
        if _is_token_principal(resolved):
            payload = serialize_token_approval_payload(payload)

        approval_id = (
            str(
                (payload or {}).get("approval_id") or (payload or {}).get("interrupt_id") or ""
            ).strip()
            or None
        )
        if _is_token_principal(resolved) and not approval_id:
            # Token callers cannot submit a decision without the immutable
            # gate identity; a browser fallback is not a usable public result.
            raise ServiceUnavailableError("Current approval gate is unavailable")
        allowed_actions = payload.get("allowed_actions") if isinstance(payload, dict) else []
        if not isinstance(allowed_actions, list):
            allowed_actions = []
        expires_at = str((payload or {}).get("expires_at") or "").strip() or None
        return ApprovalGateView(
            job_id=str(job_id),
            thread_id=thread_id,
            task_summary=str(job.get("task_summary") or ""),
            project_id=str(job.get("project_id") or "").strip() or None,
            approval_id=approval_id,
            expires_at=expires_at,
            allowed_actions=[str(item) for item in allowed_actions if str(item).strip()],
            payload=payload if isinstance(payload, dict) else {},
            review=review,
            **(assignment or {}),
        )

    def get_review(
        self,
        job_id: str,
        *,
        scope: ScopeContext | None = None,
        can_decide: bool = False,
        project_id: str | None = None,
        workflow_id: str | None = None,
    ) -> JobReviewView:
        """The review this job waits for (ADR 0075), with the caller's access to it.

        A job ``awaiting_approval`` holds its own; an ``awaiting_child`` job waits
        on the approval of a descendant down its Invoke chain. That approval is
        read with the descendant's own access checks: a caller who may not read
        it learns only that a decision is pending, never its fields, values,
        files or job id. ``can_decide`` is the caller's own right to decide
        approvals; a person limited to places decides by ``approvals.decide`` in
        the place of the job holding the approval instead. Otherwise the review is
        read-only.

        ``project_id`` and ``workflow_id`` name the section the job is opened
        from: a job of another project or workflow is not found, so a section
        page never reads a job of another section (nor, through it, the deep
        approval of a chain that section does not own).
        """
        from core.application.workflows.approval_waiting_propagation import (
            STATUS_AWAITING_APPROVAL,
            STATUS_AWAITING_CHILD,
            awaiting_review_targets,
        )

        bl = self._get_logger()
        if not bl:
            raise ServiceUnavailableError(DATABASE_NOT_CONFIGURED_MESSAGE)
        job = self._require_job(bl, str(job_id))
        resolved = self._scope(scope, project_id=job.get("project_id"))
        project = self._project(bl, job.get("project_id"))
        if project:
            require_project_access(resolved, project)
        self._require_job_workflow_access(resolved, job)
        if not job_in_section(job, project_id=project_id, workflow_id=workflow_id):
            raise ServiceNotFoundError("Job not found")
        status = str(job.get("status") or "").strip().lower()
        view = JobReviewView(
            job_id=str(job_id),
            status=status,
            job_values=self._operator_job_values(bl, resolved, job, str(job_id)),
            decision=self._last_review_decision(bl, scope, job, str(job_id)),
        )
        if status == STATUS_AWAITING_APPROVAL:
            target_id = str(job_id)
        elif status == STATUS_AWAITING_CHILD:
            target = awaiting_review_targets(bl, [str(job_id)]).get(str(job_id)) or {}
            target_id = str(target.get("review_job_id") or "")
        else:
            target_id = ""
        if not target_id:
            return view
        view.waiting = True
        try:
            gate = self.get_current_gate(target_id, scope=scope)
        except ServiceForbiddenError:
            view.access = "none"
            return view
        except (ServiceNotFoundError, ServiceConflictError):
            # Decided or gone since the chain was read: nothing waits any more.
            view.waiting = False
            return view
        view.review_job_id = target_id
        # The workflow of the job holding the gate: a grant on it decides there.
        get_job = getattr(bl, "get_job", None)
        gate_job = job if target_id == str(job_id) else (get_job(target_id) if get_job else None)
        gate_workflow_id = resolve_job_workflow_id(gate_job) if gate_job else None
        view.access = (
            "decide"
            if _review_decide_allowed(
                self._scope(scope, project_id=gate.project_id),
                gate,
                can_decide,
                workflow_id=gate_workflow_id,
            )
            else "read"
        )
        view.gate = gate
        if gate.review:
            fields = gate.review["fields"]
            values = gate.review["values"]
            read_only = {
                field["name"]: values[field["name"]]
                for field in fields
                if not field.get("editable") and field["name"] in values
            }
            gate.review["values"] = {
                **values,
                **self._file_values(
                    read_only, project_id=gate.project_id, job_id=gate.job_id, role="review"
                ),
            }
        return view

    def _file_values(
        self, values: dict[str, Any], *, project_id: Any, job_id: str, role: str
    ) -> dict[str, Any]:
        return project_artifact_handle_values(
            values,
            project_id=str(project_id or ""),
            job_id=job_id,
            role=role,
            resolve_artifact=self._resolve_artifact,
        )

    def _operator_job_values(
        self, bl: Any, resolved: ScopeContext, job: dict[str, Any], job_id: str
    ) -> dict[str, Any]:
        """What the job submitted and returned, read and shown as the operator list does."""
        from core.application.registry.workflow_operator_list import operator_job_values
        from core.application.security.credential_redaction import redact

        reader = getattr(bl, "read_job_operator_payloads", None)
        payloads = (
            reader(job_ids=[job_id], account_id=resolved.account_id) if callable(reader) else {}
        )
        payload = payloads.get(job_id) if isinstance(payloads, dict) else None
        redacted = redact(operator_job_values(job, payload if isinstance(payload, dict) else None))
        if not isinstance(redacted, dict):
            return {}
        # Whether a person acknowledged the failed run: the section job page offers
        # Acknowledge or Unacknowledge as the full job page does.
        redacted["acknowledged"] = bool(job.get("acknowledged_at"))
        project_id = job.get("project_id")
        inputs = redacted.get("inputs")
        if isinstance(inputs, dict):
            projected = self._file_values(
                inputs, project_id=project_id, job_id=job_id, role="input"
            )
            files = {name: value for name, value in projected.items() if value != inputs[name]}
            if files:
                # The form uses the original submitted values when sending the job again.
                redacted["input_artifacts"] = files
        outputs = redacted.get("outputs")
        if isinstance(outputs, dict):
            redacted["outputs"] = self._file_values(
                outputs, project_id=project_id, job_id=job_id, role="output"
            )
        return redacted

    def _can_read_job(self, bl: Any, scope: ScopeContext | None, row: dict[str, Any]) -> bool:
        """The review endpoint's access rule for a job of the chain: project and workflow."""
        resolved = self._scope(scope, project_id=row.get("project_id"))
        try:
            project = self._project(bl, row.get("project_id"))
            if project:
                require_project_access(resolved, project)
            self._require_job_workflow_access(resolved, row)
        except (ServiceForbiddenError, ServiceNotFoundError):
            return False
        return True

    def _last_review_decision(
        self, bl: Any, scope: ScopeContext | None, job: dict[str, Any], job_id: str
    ) -> dict[str, Any] | None:
        from core.application.workflows.approval_review_history import last_review_decision
        from core.application.workflows.approval_waiting_propagation import (
            invoke_chain_max_depth,
        )

        decision = last_review_decision(
            bl,
            job_id,
            job,
            can_read=lambda row: self._can_read_job(bl, scope, dict(row)),
            max_depth=invoke_chain_max_depth(),
        )
        if decision and decision.get("access") == "read":
            decision["values"] = self._file_values(
                decision["values"],
                project_id=job.get("project_id"),
                job_id=decision["job_id"],
                role="review",
            )
        return decision

    def list_history(
        self,
        job_id: str,
        *,
        limit: int = 100,
        scope: ScopeContext | None = None,
    ) -> ApprovalHistoryView:
        bl = self._get_logger()
        if not bl:
            raise ServiceUnavailableError(DATABASE_NOT_CONFIGURED_MESSAGE)
        job = self._require_job(bl, str(job_id))
        resolved = self._scope(scope, project_id=job.get("project_id"))
        project = self._project(bl, job.get("project_id"))
        if project:
            require_project_access(resolved, project)
        self._require_job_workflow_access(resolved, job)

        meta = job.get("meta") or {}
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except Exception:
                meta = {}
        if not isinstance(meta, dict):
            meta = {}
        approvals = meta.get("approvals")
        if not isinstance(approvals, list):
            approvals = []
        safe_limit = max(1, min(int(limit or 100), 500))
        return ApprovalHistoryView(
            job_id=str(job_id),
            approvals=[
                serialize_approval_history_entry(item)
                for item in approvals
                if isinstance(item, dict)
            ][-safe_limit:],
        )


__all__ = [
    "ApprovalQueryService",
    "job_in_section",
]
