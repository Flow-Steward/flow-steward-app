"""Versions of saved dataset queries: their content, approval and choice for a run.

A version never changes. A workflow step keeps the query ID and the version, so an edit
of the query leaves the workflows that use an earlier version as they are. Only a person
with ``queries.approve``, signed in interactively, approves a version (ADR 0086 section 16).
Queries installed with an extension are versioned by its release and approved by installing it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from core.application.auth.permissions import ADMIN_ROLE
from core.application.datasets.saved_query_errors import SavedQueryContractError
from core.application.extensions.projected_dataset_bridge import projection_bridge_owner
from core.application.management.errors import ServiceForbiddenError
from core.application.secrets.authority import is_interactive_human

QUERY_APPROVE_PERMISSION = "queries.approve"
#: Job meta written by the test-run routes of the browser; see :func:`unapproved_query_allowed`.
UNAPPROVED_QUERIES_META_KEY = "unapproved_queries_allowed"

#: What a version's figures mean, in the words the administrator reads before approving.
EXPLANATION_FIELDS = (
    "measure",
    "period",
    "time_zone",
    "exclusions",
    "system",
    "control_figure",
)
_EXPLANATION_MAX_CHARS = 2000
_MAX_KNOWLEDGE_CARDS = 20

#: Everything that makes one version differ from another.
VERSION_CONTENT_FIELDS = (
    "query_language",
    "query_definition_jsonb",
    "params_schema_jsonb",
    "output_schema_jsonb",
    "explanation_jsonb",
    "knowledge_cards_jsonb",
)


class QueryVersionError(ValueError):
    """The version a step asks for cannot run."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def query_owned_by_extension(template: dict[str, Any] | None) -> bool:
    row = dict(template or {})
    return bool(projection_bridge_owner(row) or str(row.get("source_install_id") or "").strip())


def normalize_explanation(raw: Any) -> dict[str, str]:
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise SavedQueryContractError(
            "saved_query_explanation_invalid", "explanation", "explanation must be an object"
        )
    unknown = sorted(set(raw) - set(EXPLANATION_FIELDS))
    if unknown:
        raise SavedQueryContractError(
            "saved_query_explanation_invalid",
            f"explanation.{unknown[0]}",
            f"Unknown explanation field '{unknown[0]}'; use {', '.join(EXPLANATION_FIELDS)}",
        )
    values = {key: str(raw.get(key) or "").strip() for key in EXPLANATION_FIELDS}
    for key, value in values.items():
        if len(value) > _EXPLANATION_MAX_CHARS:
            raise SavedQueryContractError(
                "saved_query_explanation_invalid",
                f"explanation.{key}",
                f"explanation.{key} is longer than {_EXPLANATION_MAX_CHARS} characters",
            )
    return {key: value for key, value in values.items() if value}


def _card(raw: Any, path: str) -> dict[str, Any]:
    try:
        source = dict(raw)
        card = {
            "base_id": str(UUID(str(source["base_id"]))),
            "card_id": str(UUID(str(source["card_id"]))),
            "revision": int(source["revision"]),
        }
        if source.get("checked_revision"):
            card["checked_revision"] = int(source["checked_revision"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SavedQueryContractError(
            "saved_query_knowledge_cards_invalid",
            path,
            "Every knowledge card needs base_id, card_id and revision",
        ) from exc
    return card


def normalize_knowledge_cards(raw: Any) -> list[dict[str, Any]]:
    if not raw:
        return []
    if not isinstance(raw, list) or len(raw) > _MAX_KNOWLEDGE_CARDS:
        raise SavedQueryContractError(
            "saved_query_knowledge_cards_invalid",
            "knowledge_cards",
            f"knowledge_cards must be a list of at most {_MAX_KNOWLEDGE_CARDS} cards",
        )
    cards = [_card(item, f"knowledge_cards.{index}") for index, item in enumerate(raw)]
    return list({card["card_id"]: card for card in cards}.values())


def _content(row: dict[str, Any], *, card_checks: bool) -> list[Any]:
    values = [row.get(field) or None for field in VERSION_CONTENT_FIELDS]
    if not card_checks and isinstance(values[-1], list):
        values[-1] = [{k: v for k, v in c.items() if k != "checked_revision"} for c in values[-1]]
    return values


def same_version_content(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Whether two rows describe one version; a later check of its cards is not content."""
    return _content(left, card_checks=False) == _content(right, card_checks=False)


def may_approve_queries(scope: Any) -> bool:
    """A person signed in interactively whose role approves queries. Never a token."""
    if not is_interactive_human(scope):
        return False
    granted = getattr(scope, "permissions", None)
    if granted is not None:
        return QUERY_APPROVE_PERMISSION in granted
    return str(getattr(scope, "principal_type", "") or "").strip().lower() == ADMIN_ROLE


def require_query_approval(scope: Any) -> None:
    if not may_approve_queries(scope):
        raise ServiceForbiddenError(
            "Approving a saved query requires an administrator signed in to the application"
        )


def unapproved_query_allowed(job: dict[str, Any] | None, *, workflow_id: str) -> bool:
    """A test run an administrator started in the browser, for its own workflow only.

    The answer comes from the job row, which a workflow's state cannot change. A child
    workflow, a restart and every other run have a job without this mark.
    """
    meta = (job or {}).get("meta")
    if not isinstance(meta, dict) or meta.get("test_mode") is not True:
        return False
    return (
        meta.get(UNAPPROVED_QUERIES_META_KEY) is True
        and bool(workflow_id)
        and str(meta.get("workflow_id") or "") == workflow_id
    )


def requested_version(raw: Any) -> int | None:
    """The version a step names, or None when it names none."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not str(raw).strip().isdigit() or int(str(raw)) < 1:
        raise QueryVersionError(
            "query_version_invalid", "query_version must be the number of a saved version"
        )
    return int(str(raw))


def resolve_query_version(
    store: Any,
    template: dict[str, Any],
    raw_version: Any,
    *,
    unapproved_allowed: Callable[[], bool],
) -> dict[str, Any]:
    """The query as the step's version says it, or a :class:`QueryVersionError`."""
    if query_owned_by_extension(template):
        return template
    version = requested_version(raw_version) or requested_version(template.get("legacy_version"))
    name = str(template.get("display_name") or template.get("query_template_id") or "").strip()
    if version is None:
        raise QueryVersionError(
            "query_version_missing",
            f"The step does not say which version of the saved query '{name}' it uses. "
            "Choose a version in the step and save the workflow.",
        )
    row = store.get_dataset_query_version(str(template.get("query_template_id") or ""), version)
    if not row:
        raise QueryVersionError(
            "query_version_not_found",
            f"Version {version} of the saved query '{name}' was not found.",
        )
    if not row.get("approved_at") and not unapproved_allowed():
        raise QueryVersionError(
            "query_version_not_approved",
            f"Version {version} of the saved query '{name}' is not approved yet. "
            "An administrator checks and approves it on the page of its dataset.",
        )
    content = {field: row.get(field) for field in VERSION_CONTENT_FIELDS}
    content["param_schema_jsonb"] = content["params_schema_jsonb"]
    return {
        **template,
        **content,
        "version": version,
        "version_approved": bool(row.get("approved_at")),
    }


_QUERY_LIMIT_RE = re.compile(r"\blimit\s+(\d+)(?:\s+offset\s+\d+)?\s*;?\s*$", re.IGNORECASE)


def query_own_limit(query: dict[str, Any]) -> int | None:
    """The LIMIT the author wrote in the query itself: a deliberate "top 10"."""
    definition = query.get("query_definition_jsonb")
    sql = str(definition.get("sql") or "") if isinstance(definition, dict) else ""
    match = _QUERY_LIMIT_RE.search(sql)
    return int(match.group(1)) if match else None


def rows_may_be_missing(query: dict[str, Any], result: dict[str, Any], row_limit: int) -> bool:
    """Whether ``row_limit`` may have cut the answer.

    A SQL connector puts the limit into the statement, so it cannot see that rows were left
    behind and reports ``truncated: false``. Only its ``true`` is taken as said; an answer that
    reaches the limit counts as cut unless the query's own LIMIT explains its size.
    """
    if result.get("truncated"):
        return True
    rows = result.get("rows")
    returned = len(rows) if isinstance(rows, list) else int(result.get("row_count") or 0)
    if returned < row_limit:
        return False
    own_limit = query_own_limit(query)
    return own_limit is None or own_limit > row_limit


def query_result_about(query: dict[str, Any]) -> dict[str, Any]:
    """What the figures of one run mean, for a report to show beside them.

    The words are those of the version that ran, not what a report's author remembers.
    Every field is there, so a report may bind any of them.
    """
    explanation = query.get("explanation_jsonb")
    explanation = explanation if isinstance(explanation, dict) else {}
    return {
        # The known correct figure belongs to one checked period. Beside the figures of a run
        # an assistant would read it as their total.
        **{
            field: str(explanation.get(field) or "")
            for field in EXPLANATION_FIELDS
            if field != "control_figure"
        },
        "query_version": query.get("version"),
        "calculated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def step_query(step: dict[str, Any]) -> tuple[str, Any]:
    """The saved query a dataset_query step names, and its version as written."""
    override = step.get("override")
    config = override.get("dataset_query") if isinstance(override, dict) else None
    config = config if isinstance(config, dict) else {}
    query_id = str(config.get("query_template_id") or step.get("query_template_id") or "").strip()
    return query_id, config.get("query_version")


def query_needs_version(store: Any, query_template_id: str) -> bool:
    """Whether a new step must name the version of this query."""
    getter = getattr(store, "get_dataset_query_template", None)
    row = getter(query_template_id) if callable(getter) else None
    return isinstance(row, dict) and not query_owned_by_extension(row)


__all__ = [
    "EXPLANATION_FIELDS",
    "QUERY_APPROVE_PERMISSION",
    "UNAPPROVED_QUERIES_META_KEY",
    "VERSION_CONTENT_FIELDS",
    "QueryVersionError",
    "may_approve_queries",
    "normalize_explanation",
    "normalize_knowledge_cards",
    "query_needs_version",
    "query_owned_by_extension",
    "query_result_about",
    "requested_version",
    "require_query_approval",
    "resolve_query_version",
    "same_version_content",
    "step_query",
    "unapproved_query_allowed",
]
