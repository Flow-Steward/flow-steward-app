"""Run the ``knowledge_base`` step: Search, Get, List, Compare, Save Draft, Publish and Save
Links.

The settings are described in ``workflow_knowledge_step``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any

from core.application.knowledge_base.restricted_run import enter_bases
from core.application.knowledge_base.run_access import WorkflowRun, run_scope
from core.application.knowledge_base.run_actions import run_action
from core.application.knowledge_base.run_cards import record_run_cards
from core.application.knowledge_base.run_original import keep_original, with_original
from core.application.knowledge_base.sync import ROW_NUMBER
from core.application.management.errors import ServiceError
from core.application.orchestration.step_templating import _render_value, _resolve_path
from core.application.workflows.workflow_knowledge_step import (
    COMPARE,
    GET,
    LINK_PARTS,
    LIST,
    PUBLISH,
    SAVE_DRAFT,
    SAVE_LINKS,
    SEARCH,
    TEXT_PARTS,
    validate_knowledge_base_config,
)
from core.infrastructure.tabular_feed.storage import plane_from_state_or_env

logger = logging.getLogger(__name__)

_VALUES = {
    SEARCH: ("query", "filters", "limit"),
    GET: ("card_id", "card_key"),
    LIST: ("filters", "sort", "limit"),
    COMPARE: (
        "records",
        "sync_set",
        "record_key",
        "full_list",
        "compare_by",
        "seen",
        "earlier",
        "as_of",
        "source_version",
        "replace_waiting",
    ),
    SAVE_DRAFT: ("cards", "comparison", "texts", "completes"),
    PUBLISH: ("draft",),
    SAVE_LINKS: ("links", "link_kind", "min_strength"),
}


#: Where a query, a table, a folder and a drive keep their list, and how they say that it
#: goes on.
_LISTS = ("rows", "files", "items")
_MORE = ("next_offset", "next_cursor")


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
        values = {name: value for name, value in row.items() if name != ROW_NUMBER}
        return {**values, "entity_type": entity_type} if entity_type else values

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


class _WrongText(ValueError):
    """What a model wrote for a record is not a title and a description."""


def _all_records(records: Any, selector: Any, state: dict[str, Any]) -> tuple[Any, str]:
    """The rows of a query, a table or a folder, and what of the source is not among them:
    ``cut`` when the source left rows out, ``more`` when it says where to read on."""
    answer: Any = records
    if isinstance(records, list):
        # `state.listing.files`: whether the list was cut stands beside it.
        above = _text(selector).rpartition(".")[0]
        answer = _resolve_path(state, above) if above.count(".") else {}
    elif isinstance(records, Mapping):
        records = next((records[name] for name in _LISTS if name in records), None)
    if not isinstance(answer, Mapping):
        return records, ""
    if answer.get("truncated"):
        return records, "cut"
    more = any(answer.get(name) for name in _MORE) or answer.get("complete") is False
    return records, "more" if more else ""


def _all_links(links: Any, selector: Any, state: dict[str, Any]) -> tuple[Any, str]:
    """The rows of one result, or of all parts when a workflow collected them."""
    parts = links if isinstance(links, list) else []
    if not any(isinstance(part, Mapping) and set(part) & set(_LISTS) for part in parts):
        return _all_records(links, selector, state)
    rows: list[Any] = []
    incomplete = ""
    for part in parts:
        found, missing = _all_records(part, "", state)
        rows += found if isinstance(found, list) else [found]
        # A part that says where to read on was followed by the next one.
        incomplete = incomplete or (missing if missing == "cut" or part is parts[-1] else "")
    return rows, incomplete


def _link(row: Any, columns: Mapping[str, Any]) -> Any:
    return (
        {name: row.get(str(columns[name])) for name in LINK_PARTS}
        if isinstance(row, Mapping)
        else row
    )


def _written(key: str, value: Any) -> dict[str, Any]:
    """What the model wrote for one record. It cannot touch the values of the source."""
    if not isinstance(value, Mapping) or set(value) - TEXT_PARTS:
        parts = ", ".join(sorted(TEXT_PARTS))
        raise _WrongText(f"The text for “{key}” may have only: {parts}")
    return dict(value)


def _of_comparison(
    comparison: Any, texts: Any, columns: Mapping[str, Any], entity_type: str
) -> tuple[list[dict[str, Any]], list[str]]:
    """The records to write, each with its card, and the keys of those without a text. What
    the source has empty now is emptied in the card."""
    records = comparison.get("to_write") if isinstance(comparison, Mapping) else None
    if not isinstance(records, list):
        raise _WrongText("Give the result of Compare")
    items, skipped = [], []
    for item in records:
        text = texts.get(item["key"]) if isinstance(texts, Mapping) else None
        if texts is not None and not text:
            skipped.append(str(item["key"]))
            continue
        card = _card(item["record"], columns, entity_type)
        if columns:
            row = item["record"]
            for part, column in columns.items():
                if part != "fields" and part not in card and column in row:
                    card[part] = [] if part in {"categories", "tags"} else ""
            fields = columns.get("fields") or {}
            card["fields"] = {
                **{key: None for key, column in fields.items() if column in row},
                **card["fields"],
            }
        written = _written(item["key"], text) if texts is not None else {}
        items.append(
            {
                "key": str(item["key"]),
                "hash": str(item["hash"]),
                "index": int(item.get("index") or 0),
                "record": item["record"],
                "card": {**card, **written},
                # Without columns the record is a card that a model wrote.
                "authored": written if columns else {**card, **written},
            }
        )
    return items, skipped


def _places(
    rows: Sequence[Any], original: Mapping[str, Any], order: Sequence[int] | None = None
) -> list[dict[str, Any]]:
    """Where in the file each card comes from, as far as the step knows it. ``order`` says
    where the rows were in the list, when only some of them are saved."""
    places = []
    first, column = original.get("first_row"), _text(original.get("row"))
    for index, row in zip(order or range(len(rows)), rows, strict=True):
        number = row.get(column or ROW_NUMBER) if isinstance(row, Mapping) else None
        if number is None and not column and first not in (None, ""):
            number = int(first) + index
        page = row.get(_text(original.get("page"))) if isinstance(row, Mapping) else None
        place = {"row": number, "page": page, "sheet": _text(original.get("sheet"))}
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
        original = _value(config.get("original") or {}, state) if action == SAVE_DRAFT else {}
    except LookupError as missing:
        name = missing.args[0]
        return _failure("state_reference_missing", f"The run has no value {name}", selector=name)
    places: list[dict[str, Any]] = []
    columns = config.get("card") or {}
    entity_type = _text(config.get("entity_type"))
    try:
        if action == COMPARE:
            request["records"], request["incomplete"] = _all_records(
                request["records"], config["records"], state
            )
            if "earlier" in request:
                request["earlier"], _cut = _all_records(
                    request["earlier"], config["earlier"], state
                )
        elif action == SAVE_LINKS:
            rows, request["incomplete"] = _all_links(request["links"], config["links"], state)
            if not isinstance(rows, list):
                return _failure("rows_not_array", "The links to save are not a list")
            request["links"] = [_link(row, config["link"]) for row in rows]
            request["bases"] = list(config["base_ids"])
        elif "comparison" in request:
            items, request["skipped"] = _of_comparison(
                request["comparison"], request.get("texts"), columns, entity_type
            )
            request["items"] = items
            places = _places(
                [item["record"] for item in items], original, [item["index"] for item in items]
            )
            same = [item for item in request["comparison"].get("unchanged") or () if original]
            same_places = _places(
                [item["record"] for item in same], original, [item["index"] for item in same]
            )
        elif action == SAVE_DRAFT:
            if not isinstance(request["cards"], list):
                return _failure("rows_not_array", "The cards to save are not a list")
            places = _places(request["cards"], original)
            request["cards"] = [_card(row, columns, entity_type) for row in request["cards"]]
    except _WrongText as wrong:
        return _failure("knowledge_step_invalid", str(wrong))
    except (AttributeError, KeyError, TypeError, ValueError):
        # A value of the run that is not what the step before should have given.
        return _failure(
            "knowledge_step_invalid", "The step got a value of another form than it expects"
        )

    from core.application.knowledge_base.postgres import postgres_session
    from core.application.knowledge_base.semantic import SemanticIndex

    try:
        run = _run_of(state, _store())
        if run is None:
            return _failure("knowledge_run_unknown", "The record of this run was not found")
        session = postgres_session(_store)
        run = enter_bases(session, run, config["base_ids"])
        scope = run_scope(run, config["base_ids"])
        if original and config["base_ids"]:
            kept = keep_original(
                session,
                plane_from_state_or_env(state),
                scope,
                config["base_ids"][0],
                original["file"],
                name=_text(original.get("name")),
            )
            if kept and "items" in request:
                cards = with_original([item["card"] for item in items], kept, places)
                for item, card in zip(items, cards, strict=True):
                    # Given by the workflow and not by the row: the only source it names.
                    item["original"] = not item["card"].get("sources")
                    item["card"] = card
                request["moved"] = {
                    item["key"]: {**kept, **place}
                    for item, place in zip(same, same_places, strict=True)
                }
            elif kept:
                request["cards"] = with_original(request["cards"], kept, places)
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


_LATE = "Nothing to do: a newer state of the source was handled before"
_CONFLICT = "Nothing was saved: another state of the source with the same time was handled before"


def _unknown_labels(labels: Sequence[str]) -> str:
    if not labels:
        return ""
    named = ", ".join(f"“{label}”" for label in labels[:5])
    more = f" and {len(labels) - 5} more" if len(labels) > 5 else ""
    return f". Categories or tags this base does not have were left out: {named}{more}"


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
    if action == SAVE_LINKS:
        done = "Would save" if value.get("test_run") else "Saved"
        left = counts["unknown"] + counts["wrong_type"] + counts["weaker"]
        links, cards = counts["links"], counts["cards"]
        return (
            f"{done} {links} {'link' if links == 1 else 'links'} for {cards} "
            f"{'card' if cards == 1 else 'cards'}" + (f", {left} left out" if left else "")
        )
    if action == COMPARE:
        if value["late"]:
            return _LATE
        if value["conflict"]:
            return _CONFLICT
        waiting = f", {counts['waiting']} wait in a draft" if counts["waiting"] else ""
        return (
            f"{len(value['to_write'])} records to write ({counts['new']} new, "
            f"{counts['changed']} changed), {counts['unchanged']} unchanged, "
            f"{counts['gone']} gone{waiting}"
            + (f", {counts['unfinished']} still being written" if counts["unfinished"] else "")
            + (f", {counts['taken_back']} taken back" if counts["taken_back"] else "")
        )
    if value.get("status") in {"late", "conflict"}:
        return _LATE if value["status"] == "late" else _CONFLICT
    if value.get("status") == "nothing":
        return "Nothing to do: the source has not changed"
    if value.get("status") == "held" and action == PUBLISH:
        return (
            f"Not published: {counts['unpublished']} records are gone at once. "
            "The draft waits for an administrator"
        )
    done = "Saved a draft" if action == SAVE_DRAFT else "Published"
    if value.get("test_run"):
        done = "Would save a draft" if action == SAVE_DRAFT else "Would publish"
    return (
        f"{done}: {counts['new']} new, {counts['changed']} changed, {counts['unchanged']} unchanged"
        + (f", {counts['unpublished']} unpublished" if counts.get("unpublished") else "")
        + (f", {counts['skipped']} left for the next run" if counts.get("skipped") else "")
        + _unknown_labels(value.get("unknown_labels") or ())
    )


__all__ = ["execute_knowledge_base_step", "step_summary"]
