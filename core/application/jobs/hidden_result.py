"""Result fields an administrator hid from operators (ADR 0075).

A hidden field of ``settings.operator.result`` never leaves the server for an operator or a
viewer. They get the rest of the result, what the run was started with and the review without
that field. The steps, messages and logs of such a run hold every value a field was made from,
so those are refused as for a restricted run (``knowledge_base.restricted_run`` applies both
rules in the same places). Service accounts and internal calls keep their own rights.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

HIDDEN_FIELDS_MESSAGE = (
    "An administrator hid a part of this result. Only an administrator can see its details"
)


@dataclass(frozen=True)
class RunView:
    """What somebody who does not see a run in full is not told."""

    #: The run worked with a knowledge base that is not open to all employees.
    restricted: bool = False
    #: A run above it hides a field, and this one works for it: its result says too much.
    invoked: bool = False
    #: The names of the hidden result fields.
    fields: frozenset[str] = frozenset()

    @property
    def start_is_open(self) -> bool:
        """Whether what the run was started with may be shown."""
        return not (self.restricted or self.invoked)

    @property
    def reason(self) -> str:
        return "knowledge_base" if self.restricted else "hidden_fields"


def hides_fields(scope: Any) -> bool:
    """Whether hidden fields are kept from this caller: an operator or a viewer, in the
    browser or with a token of their own."""
    from core.application.projects.operator_sections import is_operator_person

    return scope is not None and is_operator_person(scope)


def hidden_results(store: Any, job_ids: Iterable[Any]) -> dict[str, RunView]:
    """The runs that hold a hidden field, whoever asks."""
    ids = [str(job_id) for job_id in job_ids if job_id]
    read = getattr(store, "hidden_result_fields", None)
    if not ids or not callable(read):
        return {}
    found = read(ids)
    if not isinstance(found, dict):
        return {}
    return {
        str(job_id): RunView(invoked=invoked, fields=fields)
        for job_id, (fields, invoked) in found.items()
    }


def _without(values: Any, view: RunView) -> dict[str, Any]:
    if view.invoked or not isinstance(values, Mapping):
        return {}
    return {str(name): value for name, value in values.items() if name not in view.fields}


def open_outputs(declared: Any, view: RunView) -> dict[str, Any]:
    """``meta.workflow_outputs`` without the hidden fields and their files."""
    declared = declared if isinstance(declared, Mapping) else {}
    if not (view.fields or view.invoked):
        return dict(declared)
    shown: dict[str, Any] = {
        "outputs": _without(declared.get("outputs"), view),
        "artifacts": _without(declared.get("artifacts"), view),
    }
    interface = declared.get("interface")
    report = interface.get("report_output") if isinstance(interface, Mapping) else None
    if report and report in shown["outputs"]:
        shown["interface"] = {"report_output": report}
    return shown


def open_result(result: Any, view: RunView) -> Any:
    """The public result (``PublicWorkflowResultV1``) without the hidden fields."""
    if result is None or not (view.fields or view.invoked):
        return result
    outputs = _without(result.outputs, view)
    return result.model_copy(
        update={
            "outputs": outputs,
            "artifacts": _without(result.artifacts, view),
            "report_output": result.report_output if result.report_output in outputs else None,
        }
    )


def open_payload(payload: Mapping[str, Any] | None, view: RunView) -> dict[str, Any]:
    """What the operator list and the job page read of a run."""
    payload = payload or {}
    shown: dict[str, Any] = {"submitted_by": payload.get("submitted_by")}
    if view.start_is_open:
        shown |= {key: payload.get(key) for key in ("inputs", "input_files")}
    shown |= {key: _without(payload.get(key), view) for key in ("outputs", "output_files")}
    return shown


def workflow_hides_fields(workflow: Mapping[str, Any]) -> bool:
    """Whether the workflow, as it is configured now, hides a field of its result."""
    found: Any = workflow.get("settings")
    for key in ("operator", "result", "fields"):
        found = found.get(key) if isinstance(found, Mapping) else None
    fields = found.values() if isinstance(found, Mapping) else ()
    return any(isinstance(field, Mapping) and field.get("hidden") is True for field in fields)


def open_settings(settings: Any) -> Any:
    """The operator settings (``OperatorSettings``) without the columns and filters of hidden
    result fields: neither a value nor the answer to a filter may tell what they hold."""
    if settings is None:
        return None
    hidden = {name for name, field in settings.result.fields.items() if field.hidden}

    def shown(row: Any) -> bool:
        return row.source != "output" or row.path.split(".", 1)[0].removesuffix("[]") not in hidden

    listed = settings.list.model_copy(
        update={
            "columns": [row for row in settings.list.columns if shown(row)],
            "filters": [row for row in settings.list.filters if shown(row)],
        }
    )
    return settings.model_copy(update={"list": listed})


def check_decision(store: Any, scope: Any, job_id: Any, decision: Any) -> frozenset[str]:
    """Refuse a decision that would change a hidden field, and name the hidden fields.

    The person deciding does not see them, so the captured value stays as it is. A result of
    their own in place of the reviewed one (``override``) would replace it unseen.
    """
    from core.application.management.errors import ServiceError

    view = hidden_results(store, [job_id]).get(str(job_id)) if hides_fields(scope) else None
    if view is None:
        return frozenset()
    sent = sorted(name for name in decision.values or {} if name in view.fields)
    if sent:
        message = f"An administrator hid the field '{sent[0]}', so only an administrator changes it"
        raise ServiceError(
            message,
            status_code=422,
            payload={"error": message, "code": "approval_review_field_hidden", "field": sent[0]},
        )
    if decision.override_content or str(decision.action or "").strip().lower() == "override":
        raise ServiceError(
            HIDDEN_FIELDS_MESSAGE,
            status_code=403,
            payload={"error": HIDDEN_FIELDS_MESSAGE, "code": "run_restricted"},
        )
    return view.fields


def _file_ids(value: Any) -> set[str]:
    if isinstance(value, Mapping):
        own = {str(value["artifact_id"])} if value.get("artifact_id") else set()
        return own.union(*(_file_ids(item) for item in value.values()))
    if isinstance(value, (list, tuple)):
        return set().union(*(_file_ids(item) for item in value))
    return {value.removeprefix("artifact:")} if isinstance(value, str) and value else set()


def open_review(review: Any, view: RunView) -> Any:
    """A review, waiting or decided, without its hidden fields. ``hidden_fields`` says that
    something is missing, so that nobody decides without knowing it."""
    if not isinstance(review, Mapping) or not view.fields:
        return review
    shown = dict(review)
    fields = [row for row in review.get("fields") or [] if row.get("name") not in view.fields]
    if len(fields) < len(review.get("fields") or []):
        shown["hidden_fields"] = True
    shown["fields"] = fields
    values = review.get("values")
    values = values if isinstance(values, Mapping) else {}
    for key in ("values", "invalid"):
        if isinstance(review.get(key), Mapping):
            shown[key] = {k: v for k, v in review[key].items() if k not in view.fields}
    if review.get("original"):
        # A file only a hidden field names is not shown under another heading either.
        kept = _file_ids([value for name, value in values.items() if name not in view.fields])
        gone = _file_ids([values.get(name) for name in view.fields]) - kept
        shown["original"] = [
            file
            for file in review["original"]
            if not (isinstance(file, Mapping) and str(file.get("artifact_id")) in gone)
        ]
    return shown


def open_changes(changes: Any, view: RunView) -> list[Any]:
    """What a person corrected in a review, without the hidden fields."""
    return [
        change
        for change in (changes if isinstance(changes, list) else [])
        if not (isinstance(change, Mapping) and change.get("field") in view.fields)
    ]


__all__ = [
    "HIDDEN_FIELDS_MESSAGE",
    "RunView",
    "check_decision",
    "hidden_results",
    "hides_fields",
    "open_changes",
    "open_outputs",
    "open_payload",
    "open_result",
    "open_review",
    "open_settings",
    "workflow_hides_fields",
]
