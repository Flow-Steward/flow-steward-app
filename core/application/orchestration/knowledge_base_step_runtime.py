"""Run the ``knowledge_base`` step: Search, Get, List, Save Draft and Publish.

The settings are described in ``workflow_knowledge_step``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any

from core.application.knowledge_base.run_access import WorkflowRun, run_scope
from core.application.knowledge_base.run_actions import run_action
from core.application.knowledge_base.run_cards import record_run_cards
from core.application.knowledge_base.run_original import keep_original, with_original
from core.application.management.errors import ServiceError
from core.application.orchestration.step_templating import _render_value, _resolve_path
from core.application.workflows.workflow_knowledge_step import (
    GET,
    LIST,
    PUBLISH,
    SAVE_DRAFT,
    SEARCH,
    validate_knowledge_base_config,
)
from core.infrastructure.tabular_feed.storage import plane_from_state_or_env

logger = logging.getLogger(__name__)

_VALUES = {
    SEARCH: ("query", "filters", "limit"),
    GET: ("card_id", "card_key"),
    LIST: ("filters", "sort", "limit"),
    SAVE_DRAFT: ("cards",),
    PUBLISH: ("draft",),
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _value(raw: Any, state: dict[str, Any]) -> Any:
    """A value of the config with what it names in the run. A path that leads nowhere is
    an error of the step and not an empty value."""
    if isinstance(raw, Mapping):
        return {str(key): _value(item, state) for key, item in raw.items()}
    if isinstance(raw, list):
        return [_value(item, state) for item in raw]
    if isinstance(raw, str) and raw.strip().startswith("state."):
        found = _resolve_path(state, raw.strip())
        if found is None:
            raise LookupError(raw.strip())
        return found
    return _render_value(raw, state) if isinstance(raw, str) else raw


def _labels(value: Any) -> list[str]:
    items = value if isinstance(value, list) else str(value).split(",")
    return [text for item in items if (text := str(item).strip())]


def _card(row: Any, columns: Mapping[str, Any], entity_type: str) -> Any:
    """The card of one table row. An empty cell is no value."""
    if not isinstance(row, Mapping):
        return row
    if not columns:
        return {**row, "entity_type": entity_type} if entity_type else dict(row)

    def cell(column: Any) -> Any:
        value = row.get(str(column))
        return None if value is None or (isinstance(value, str) and not value.strip()) else value

    card: dict[str, Any] = {}
    for part, column in columns.items():
        if part == "fields" or (value := cell(column)) is None:
            continue
        card[part] = _labels(value) if part in {"categories", "tags"} else str(value)
    fields = {key: cell(column) for key, column in (columns.get("fields") or {}).items()}
    card["fields"] = {key: value for key, value in fields.items() if value is not None}
    if entity_type:
        card["entity_type"] = entity_type
    return card


def _places(rows: list[Any], original: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Where in the file each card comes from, as far as the step knows it."""
    places = []
    first, column = original.get("first_row"), _text(original.get("row"))
    for index, row in enumerate(rows):
        number = row.get(column) if column and isinstance(row, Mapping) else None
        if number is None and not column and first not in (None, ""):
            number = int(first) + index
        place = {"row": number, "sheet": _text(original.get("sheet"))}
        places.append({name: value for name, value in place.items() if value not in (None, "")})
    return places


def _store() -> Any:
    from core.infrastructure.db.platform_logger_common import resolve_observability_dsn
    from core.infrastructure.db.platform_stores import PlatformWorkerStore

    return PlatformWorkerStore.get_shared_instance(resolve_observability_dsn())


def _run_of(state: Mapping[str, Any], store: Any) -> WorkflowRun | None:
    """The run by its stored record. The state says only which record it is."""
    job_id = _text(state.get("job_id"))
    job = store.get_job(job_id) if job_id else None
    if not job:
        return None
    meta = job.get("meta") if isinstance(job.get("meta"), Mapping) else {}
    return WorkflowRun(
        job_id=str(job["id"]),
        account_id=str(job["account_id"]),
        project_id=str(job["project_id"]),
        workflow_id=_text(job.get("selected_workflow")) or _text(meta.get("workflow_id")),
        invoked_by=tuple(str(item) for item in meta.get("invoke_workflow_ancestry") or ()),
        test_run=bool(meta.get("workflow_test_run") or meta.get("step_test_run"))
        or bool(meta.get("test_mode")),
    )


def _failure(code: str, message: str, **more: Any) -> dict[str, Any]:
    return {
        "ok": False,
        "detail": message,
        "errors": [{"code": code, "reason": code, "message": message, **more}],
    }


def execute_knowledge_base_step(
    config: Mapping[str, Any], state: dict[str, Any], *, step_id: str, step_execution_id: str
) -> dict[str, Any]:
    issues = validate_knowledge_base_config(config, path_prefix="override.knowledge_base")
    if issues:
        first = issues[0]
        return _failure(first["code"], first["message"], path=first["path"])
    action = _text(config["action"])
    try:
        request = {
            name: _value(config[name], state)
            for name in _VALUES[action]
            if config.get(name) not in (None, "", {})
        }
    except LookupError as missing:
        name = missing.args[0]
        return _failure("state_reference_missing", f"The run has no value {name}", selector=name)
    places: list[dict[str, Any]] = []
    original = config.get("original") if action == SAVE_DRAFT else None
    if action == SAVE_DRAFT:
        if not isinstance(request["cards"], list):
            return _failure("rows_not_array", "The cards to save are not a list")
        columns = config.get("card") or {}
        entity_type = _text(config.get("entity_type"))
        places = _places(request["cards"], original or {})
        request["cards"] = [_card(row, columns, entity_type) for row in request["cards"]]

    from core.application.knowledge_base.postgres import postgres_session
    from core.application.knowledge_base.semantic import SemanticIndex

    try:
        run = _run_of(state, _store())
        if run is None:
            return _failure("knowledge_run_unknown", "The record of this run was not found")
        session = postgres_session(_store)
        scope = run_scope(run, config["base_ids"])
        if original and config["base_ids"]:
            kept = keep_original(
                session,
                plane_from_state_or_env(state),
                scope,
                config["base_ids"][0],
                _value(original["file"], state),
            )
            request["cards"] = (
                with_original(request["cards"], kept, places) if kept else request["cards"]
            )
        result = run_action(
            session,
            scope,
            action,
            request,
            embed=SemanticIndex(_store).query,
            # A step that is tried again finds the draft it made before.
            idempotency_key=f"run:{run.job_id}:{step_execution_id}"[:200],
        )
        record_run_cards(session, run, step_id, action, config["base_ids"][0], result)
    except LookupError as missing:
        name = missing.args[0] if missing.args else ""
        return _failure("state_reference_missing", f"The run has no value {name}", selector=name)
    except ServiceError as refused:
        payload = refused.payload if isinstance(refused.payload, Mapping) else {}
        errors = payload.get("errors")
        failure = _failure(_text(payload.get("code")) or "knowledge_step_failed", str(refused))
        if isinstance(errors, list):
            failure["errors"][0]["details"] = errors[:50]
        return failure
    except Exception:
        logger.exception("knowledge_base step failed")
        return _failure("knowledge_step_failed", "The knowledge base could not be used")
    # Dates become text here, as they do in the interface and in MCP.
    plain = json.loads(json.dumps(result, default=lambda value: value.isoformat()))
    return {"ok": True, "action": action, "result": plain}


def step_summary(result: Mapping[str, Any]) -> str:
    """One line for the run page, without the text of any card."""
    if not result.get("ok"):
        return f"Knowledge base: {result.get('detail')}"
    action, value = result["action"], result["result"]
    if action == SEARCH:
        return f"Found {len(value['results'])} cards"
    if action == GET:
        return "Read 1 card"
    if action == LIST:
        return f"Listed {len(value['cards'])} of {value['total']} cards"
    counts = value["counts"]
    done = "Saved a draft" if action == SAVE_DRAFT else "Published"
    if value.get("test_run"):
        done = "Would save a draft" if action == SAVE_DRAFT else "Would publish"
    return (
        f"{done}: {counts['new']} new, {counts['changed']} changed, {counts['unchanged']} unchanged"
    )


__all__ = ["execute_knowledge_base_step", "step_summary"]
