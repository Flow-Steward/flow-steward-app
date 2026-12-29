"""Restricted runs (ADR 0086 §4).

A run that reads or updates a base which not all employees can read is marked before it does
so, together with the runs that invoked it. From then on only administrators see it in full.
Everybody else sees its status, timing and progress, the outputs its workflow declares, the
review fields of an Approval step and a neutral word about a failure. What is not listed here
as open is withheld, so a field that is added later stays closed until somebody decides.

A run with result fields an administrator hid from operators (ADR 0075) is shown the same way,
without those fields and with what it was started with (``jobs.hidden_result``).

The rule holds where the data of a run leaves the application layer: the queries of one run
(``guard_run_queries``), rows of lists (``open_rows``), the public state of a run
(``open_state``), stored events (``open_records``) and what automations and notifications are
told (``open_event_payload``).
"""

from __future__ import annotations

import functools
import inspect
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any, TypeVar

from core.application.jobs.hidden_result import (
    HIDDEN_FIELDS_MESSAGE,
    RunView,
    hidden_results,
    hides_fields,
    open_changes,
    open_outputs,
    open_payload,
    open_result,
    open_review,
)
from core.application.knowledge_base.access import (
    READ_PERMISSION,
    Audience,
    readable_audiences,
    require_permission,
)
from core.application.knowledge_base.run_access import NamedBasesScope, WorkflowRun
from core.application.knowledge_base.storage import StorageSession
from core.application.management.errors import ServiceForbiddenError
from core.application.management.scope import ScopeContext

RESTRICTED_CODE = "run_restricted"
RESTRICTED_MESSAGE = (
    "This run worked with a knowledge base that is not open to all employees. "
    "Only an administrator can see its details"
)
#: What everybody else reads about a failure.
FAILED_MESSAGE = "The run did not finish. An administrator can see the reason"

#: Columns of a run that say nothing about what it worked with.
_OPEN_COLUMNS = frozenset(
    {
        "id",
        "job_id",
        "tenant_id",
        "account_id",
        "workspace_id",
        "project_id",
        "project_name",
        "task_source",
        "status",
        "queued_at",
        "started_at",
        "finished_at",
        "heartbeat_at",
        "updated_at",
        "duration_ms",
        "selected_workflow",
        "selected_workflow_id",
        "selected_workflow_key",
        "selected_workflow_display_name",
        "hook_storage",
        "hook_author_workflow_display_name",
        "current_step_id",
        "current_group_id",
        "acknowledged_at",
        "acknowledged_by",
        "approved_by",
        "submitted_by",
        "test_run_actor",
        "deleted_at",
        "deleted_by",
        "restricted",
    }
)
#: Parts of ``jobs.meta``: the declared result, and which runs belong together.
_OPEN_META = frozenset(
    {
        "workflow_outputs",
        "submitted_by",
        "parent_job_id",
        "invoke_parent_job_id",
        "invoke_parent_step_id",
        "invoke_children",
        "workflow_test_run",
    }
)


#: The view of a restricted run that hides nothing else.
RESTRICTED = RunView(restricted=True)
#: What a run was started with, for whoever does not see it because of a hidden field.
_START_COLUMNS = frozenset(
    {
        "task_id",
        "thread_id",
        "mode",
        "task_summary",
        "task_summary_key",
        "task_summary_params",
        "display_summary",
        "run_title",
    }
)
_START_META = frozenset({"run_title", "inputs", "invocation", "selected_workflow_id"})


class RestrictedRunError(ServiceForbiddenError):
    def __init__(self, view: RunView = RESTRICTED) -> None:
        message = RESTRICTED_MESSAGE if view.restricted else HIDDEN_FIELDS_MESSAGE
        super().__init__(message, payload={"error": message, "code": RESTRICTED_CODE})


# -- the mark ------------------------------------------------------------------------------
def enter_bases(session: StorageSession, run: WorkflowRun, base_ids: Iterable[str]) -> WorkflowRun:
    """The run as it goes on with these bases. The mark is stored before anything is read, in
    a transaction of its own: whoever looks at the run a moment later finds it."""
    with session() as storage:
        rows = [storage.base(run.account_id, str(base_id)) for base_id in base_ids]
        closed = any(
            row
            and row["audience"] != Audience.ALL_EMPLOYEES.value
            and (row["workflow_read"] or row["workflow_update"])
            for row in rows
        )
        if closed:
            storage.restrict_run(run.job_id)
    return replace(run, restricted=True) if closed else run


# -- who sees what -------------------------------------------------------------------------
def sees_whole_runs(scope: ScopeContext | None) -> bool:
    """Whoever may read the most closed base: an administrator, and with a token only when it
    gives access to knowledge. A service account never."""
    if scope is None or isinstance(scope, NamedBasesScope):
        return False
    try:
        require_permission(scope, READ_PERMISSION)
    except ServiceForbiddenError:
        return False
    return Audience.ADMINISTRATORS.value in readable_audiences(scope)


def restricted_among(store: Any, job_ids: Iterable[Any]) -> frozenset[str]:
    ids = [str(job_id) for job_id in job_ids if job_id]
    read = getattr(store, "restricted_job_ids", None)
    if not ids or not callable(read):
        return frozenset()
    found = read(ids)
    return found if isinstance(found, frozenset) else frozenset()


def run_views(store: Any, scope: ScopeContext | None, job_ids: Iterable[Any]) -> dict[str, RunView]:
    """The runs this caller does not see in full, and what is kept back. Ask after the data was
    read: a run may have been marked, or a field hidden, in between."""
    ids = [job_id for job_id in job_ids if job_id]
    if not ids:
        return {}
    views = hidden_results(store, ids) if hides_fields(scope) else {}
    for job_id in frozenset() if sees_whole_runs(scope) else restricted_among(store, ids):
        views[job_id] = replace(views.get(job_id, RESTRICTED), restricted=True)
    return views


def run_view(store: Any, scope: ScopeContext | None, job_id: Any) -> RunView | None:
    """``None``: the caller sees all of it."""
    return run_views(store, scope, [job_id]).get(str(job_id))


def hidden_among(store: Any, scope: ScopeContext | None, job_ids: Iterable[Any]) -> frozenset[str]:
    return frozenset(run_views(store, scope, job_ids))


def is_hidden(store: Any, scope: ScopeContext | None, job_id: Any) -> bool:
    return run_view(store, scope, job_id) is not None


def closed_to_search(scope: ScopeContext | None) -> frozenset[str]:
    """Which runs a search of this caller must not find by what they hold."""
    rules = {"restricted": not sees_whole_runs(scope), "hidden_fields": hides_fields(scope)}
    return frozenset(rule for rule, applies in rules.items() if applies)


# -- what stays open -----------------------------------------------------------------------
def run_name(row: Mapping[str, Any]) -> str:
    """What a restricted run is called: its workflow, not the text it was started with."""
    name = row.get("selected_workflow_display_name") or row.get("selected_workflow")
    return str(name or "Workflow run")


def open_row(row: Mapping[str, Any], view: RunView = RESTRICTED) -> dict[str, Any]:
    """The row of a run for whoever does not see it in full."""
    columns = _OPEN_COLUMNS | _START_COLUMNS if view.start_is_open else _OPEN_COLUMNS
    shown = {key: value for key, value in row.items() if key in columns}
    if not view.start_is_open:
        shown["task_summary"] = run_name(row)
    failed = row.get("error") or row.get("last_error")
    if failed:
        shown["error"] = shown["last_error"] = FAILED_MESSAGE
    meta = _meta(row)
    parts = _OPEN_META | _START_META if view.start_is_open else _OPEN_META
    shown["meta"] = {key: value for key, value in meta.items() if key in parts}
    if "workflow_outputs" in meta:
        shown["meta"]["workflow_outputs"] = open_outputs(meta["workflow_outputs"], view)
    if meta.get("approvals"):
        # That somebody decided. What they decided is read from the approvals themselves.
        shown["meta"]["approvals"] = [{} for _entry in meta["approvals"]]
    shown["restricted"], shown["restricted_by"] = True, view.reason
    return shown


def open_run_meta(store: Any, row: Mapping[str, Any], keep: str) -> dict[str, Any]:
    """``jobs.meta`` for an outside worker: of a restricted run only its own part."""
    meta = _meta(row)
    if not restricted_among(store, [row.get("id")]):
        return meta
    return {key: value for key, value in meta.items() if key == keep}


def _meta(row: Mapping[str, Any]) -> dict[str, Any]:
    meta = row.get("meta")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            return {}
    return dict(meta) if isinstance(meta, Mapping) else {}


def _names_file(value: Any, artifact_id: str) -> bool:
    """Whether a file is named in it, by its id or as ``artifact:<id>``, the way a run
    declares a file it returns."""
    if isinstance(value, Mapping):
        return any(_names_file(item, artifact_id) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_names_file(item, artifact_id) for item in value)
    return isinstance(value, str) and value.strip().removeprefix("artifact:") == artifact_id


def file_is_open(
    row: Mapping[str, Any], state: Any, artifact_id: str, view: RunView = RESTRICTED
) -> bool:
    """Whether a file belongs to what is open: the declared result, the review that waits now,
    a review that was decided or, with a hidden field, what the run was started with."""
    meta = _meta(row)
    reviews = [
        open_review(entry.get("review"), view) for entry in meta.get("approvals") or [] if entry
    ]
    waiting = state.approval.review if state is not None and state.approval else None
    open_parts = [open_outputs(meta.get("workflow_outputs"), view), reviews, waiting]
    if view.start_is_open:
        open_parts += [meta.get("inputs"), meta.get("invocation")]
    return _names_file(open_parts, artifact_id)


#: Fields of a runtime event that say what happened to a run, and not with which data.
_OPEN_EVENT = frozenset(
    {
        "status",
        "task_source",
        "step_id",
        "step_execution_id",
        "attempt",
        "outcome",
        "group_id",
        "group_execution_id",
        "for_each_id",
        "step_label",
        "group_label",
        "for_each_label",
        "approval_id",
        "wait_id",
        "reason",
        "allowed_actions",
        "expires_at",
        "due_at",
        "duration_ms",
        "propagated",
        "origin_job_id",
        "origin_workflow_id",
        "origin_step_id",
        "origin_step_execution_id",
        "child_job_id",
        "approval_job_id",
        "source_event_type",
        "reaction_source",
        "route_keys",
        "severity",
    }
)


def open_event_payload(
    store: Any, job_id: Any, payload: Mapping[str, Any], *, for_people: bool = False
) -> dict[str, Any]:
    """What automations and notifications learn about an event of a run. Nobody knows who
    reads them, so a restricted run is reduced for everyone. ``for_people``: a notification,
    which must not tell a hidden result field either."""
    restricted = bool(restricted_among(store, [job_id]))
    if not restricted and not (for_people and hidden_results(store, [job_id])):
        return dict(payload)
    shown = {key: value for key, value in payload.items() if key in _OPEN_EVENT}
    if payload.get("error"):
        shown["error"] = FAILED_MESSAGE
    if payload.get("approval_id"):
        # What the author of an Approval step asks is no value of the run.
        asked = "" if restricted or payload.get("reason") != "authored" else payload.get("message")
        shown["message"] = asked or "Approval required"
    return shown


#: Columns of a stored event, log or delivery without its text and its data.
_OPEN_RECORD = frozenset(
    {
        "id",
        "event_id",
        "event_type",
        "occurred_at",
        "timestamp",
        "created_at",
        "updated_at",
        "tenant_id",
        "account_id",
        "project_id",
        "workflow_id",
        "job_id",
        "group_id",
        "for_each_id",
        "step_id",
        "step_execution_id",
        "severity",
        "phase",
        "status",
        "source",
        "aggregate_type",
        "dispatch_count",
        "last_dispatch_at",
    }
)


def open_records(
    store: Any, scope: ScopeContext | None, rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Events as the caller may see them: of a restricted run only that they happened."""
    return _reduced(store, scope, rows, _OPEN_RECORD)


def _reduced(
    store: Any,
    scope: ScopeContext | None,
    rows: Sequence[Mapping[str, Any]],
    keep: frozenset[str],
) -> list[dict[str, Any]]:
    hidden = hidden_among(store, scope, [row.get("job_id") for row in rows])
    return [
        {key: value for key, value in row.items() if key in keep}
        if str(row.get("job_id")) in hidden
        else dict(row)
        for row in rows
    ]


#: A delivery without what was sent, what came back and why it failed.
_OPEN_DELIVERY = _OPEN_RECORD | {
    "delivery_id",
    "route_id",
    "provider_id",
    "provider_key",
    "external_effect_id",
}


def open_deliveries(
    store: Any, scope: ScopeContext | None, rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Sent notifications as the caller may see them."""
    return _reduced(store, scope, rows, _OPEN_DELIVERY)


def open_rows(
    store: Any, scope: ScopeContext | None, rows: Sequence[Mapping[str, Any]], key: str = "id"
) -> list[dict[str, Any]]:
    """Rows of runs as the caller may see them."""
    views = run_views(store, scope, [row.get(key) for row in rows])
    return [
        open_row(row, views[str(row.get(key))]) if str(row.get(key)) in views else dict(row)
        for row in rows
    ]


#: What the workflow wrote for the person who decides, outside its review fields.
_AUTHORED = frozenset({"message", "content", "summary"})
#: A decision without what was asked and written around the review fields.
_OPEN_DECISION = frozenset(
    {
        "access",
        "job_id",
        "approval_id",
        "step_execution_id",
        "stage",
        "action",
        "approved",
        "actor",
        "actor_type",
        "external_actor",
        "timestamp",
        "retry_ordinal",
        "review",
        "review_changes",
        "fields",
        "values",
        "changes",
    }
)
#: What the list and the job page of a section show of a run.
_OPEN_VALUES = frozenset(
    {"status", "submitted_by", "created_at", "finished_at", "duration_ms", "outputs"}
)


def open_approval(payload: Mapping[str, Any], view: RunView = RESTRICTED) -> dict[str, Any]:
    """The public payload of an approval without the text the run wrote. What the author of the
    step asks is his own text and stays where only fields are hidden."""
    asked = not view.restricted and payload.get("gate_kind") == "approval"
    closed = _AUTHORED - {"message"} if asked else _AUTHORED
    return {key: value for key, value in payload.items() if key not in closed}


def open_decision(decision: Mapping[str, Any], view: RunView = RESTRICTED) -> dict[str, Any]:
    """Who decided what about the review fields, without the text around it. A hidden field does
    not take the comment of the person who decided."""
    keys = _OPEN_DECISION if view.restricted else _OPEN_DECISION | {"comment"}
    shown = {key: value for key, value in decision.items() if key in keys}
    if not view.fields:
        return shown
    if "review" in shown:
        shown["review"] = open_review(shown["review"], view)
    if "fields" in shown:
        shown |= open_review({key: shown.get(key) for key in ("fields", "values")}, view)
    for key in ("review_changes", "changes"):
        if key in shown:
            shown[key] = open_changes(shown[key], view)
    return shown


def open_values(values: Mapping[str, Any], view: RunView = RESTRICTED) -> dict[str, Any]:
    """What a run returned and when, without what it was started with."""
    if view.start_is_open:
        return dict(values)
    return {key: value for key, value in values.items() if key in _OPEN_VALUES} | {"inputs": {}}


def open_state(state: Any, view: RunView = RESTRICTED) -> Any:
    """The public state of a run (``WorkflowRunStateV1``) without the authored message and
    content of an approval, the text of an error and the way it took through its steps."""
    change: dict[str, Any] = {"run_trace": None, "container_progress": None}
    if state.approval is not None:
        asked = not view.restricted and state.approval.reason == "authored"
        change["approval"] = state.approval.model_copy(
            update={
                "message": state.approval.message if asked else "",
                "content": {},
                "review": open_review(state.approval.review, view),
            }
        )
    if state.result is not None:
        change["result"] = open_result(state.result, view)
    if state.error is not None:
        change["error"] = type(state.error)(
            code=RESTRICTED_CODE,
            message=FAILED_MESSAGE,
            category=RESTRICTED_CODE,
            retryable=False,
        )
    return state.model_copy(update=change)


class OpenStore:
    """The store as a query of a restricted run gets it: what is not named here is refused."""

    _PASSED = frozenset(
        {"get_project", "get_project_workflows", "restricted_job_ids", "hidden_result_fields"}
    )

    def __init__(self, store: Any, view: RunView = RESTRICTED) -> None:
        self._store = store
        self.view = view

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        job = self._store.get_job(job_id)
        return open_row(job, self.view) if job else None

    def get_job_usage_summary(self, _job_id: str) -> dict[str, Any]:
        return {}

    def __getattr__(self, name: str) -> Any:
        if name in self._PASSED:
            return getattr(self._store, name)
        raise RestrictedRunError(self.view)


# -- queries of one run --------------------------------------------------------------------
#: Queries that answer about a restricted run with what is open. All others refuse it.
OPEN_QUERIES = frozenset(
    {
        "get_job_status",
        # The status and the numbers of its versions, nothing the run worked with.
        "get_job_refresh_state",
        "get_job_detail_contract",
        "get_workflow_run",
        "get_child_invocations",
        "get_job_definition",
        "get_job_artifact_download",
    }
)
Service = TypeVar("Service", bound=type)


def _guarded(name: str, method: Callable[..., Any]) -> Callable[..., Any]:
    signature = inspect.signature(method)

    def hidden(service: Any, call: inspect.BoundArguments) -> RunView | None:
        store = service._get_logger()
        return run_view(store, call.arguments.get("scope"), call.arguments["job_id"])

    def ask_again(service: Any, call: inspect.BoundArguments, before: RunView | None) -> bool:
        # The access checks of the query itself came first: whoever may not see the run at
        # all is told so, and not that it is restricted.
        view = hidden(service, call)
        if view is None:
            return False
        if name not in OPEN_QUERIES:
            raise RestrictedRunError(view)
        return view != before

    if inspect.iscoroutinefunction(method):

        @functools.wraps(method)
        async def asynchronous(self: Any, *args: Any, **kwargs: Any) -> Any:
            call = signature.bind(self, *args, **kwargs)
            before = hidden(self, call)
            result = await method(self, *args, **kwargs)
            if ask_again(self, call, before):
                result = await method(self, *args, **kwargs)
            return result

        return asynchronous

    @functools.wraps(method)
    def synchronous(self: Any, *args: Any, **kwargs: Any) -> Any:
        call = signature.bind(self, *args, **kwargs)
        before = hidden(self, call)
        result = method(self, *args, **kwargs)
        if ask_again(self, call, before):
            result = method(self, *args, **kwargs)
        return result

    return synchronous


def guard_run_queries(service: Service) -> Service:
    """Every public query of one run (it takes ``job_id`` and ``scope``) is checked after it
    has read: an open one is asked again when the run was marked meanwhile, any other refuses
    a restricted run. The query takes its store and row from ``for_viewer``, which closes a
    restricted run from the start."""
    for name, method in inspect.getmembers(service, inspect.isfunction):
        if name.startswith("_") or not {"job_id", "scope"} <= set(
            inspect.signature(method).parameters
        ):
            continue
        setattr(service, name, _guarded(name, method))
    return service


class OpenRunQueries:
    """What the job detail may ask about a restricted run: the rest of it stays empty."""

    def __init__(self, service: Any) -> None:
        self.get_job_status = service.get_job_status
        self.get_workflow_run = service.get_workflow_run
        self.extension_display_names = service.extension_display_names


def for_viewer(
    store: Any, job: dict[str, Any], scope: ScopeContext | None
) -> tuple[Any, dict[str, Any]]:
    """The store and the row a query of this run may go on with."""
    view = run_view(store, scope, job.get("id"))
    return (store, job) if view is None else (OpenStore(store, view), open_row(job, view))


__all__ = [
    "FAILED_MESSAGE",
    "OPEN_QUERIES",
    "RESTRICTED",
    "RESTRICTED_CODE",
    "RESTRICTED_MESSAGE",
    "OpenRunQueries",
    "OpenStore",
    "RestrictedRunError",
    "RunView",
    "closed_to_search",
    "enter_bases",
    "file_is_open",
    "for_viewer",
    "guard_run_queries",
    "hidden_among",
    "is_hidden",
    "open_approval",
    "open_decision",
    "open_deliveries",
    "open_event_payload",
    "open_payload",
    "open_records",
    "open_review",
    "open_row",
    "open_rows",
    "open_run_meta",
    "open_state",
    "open_values",
    "restricted_among",
    "run_name",
    "run_view",
    "run_views",
    "sees_whole_runs",
]
