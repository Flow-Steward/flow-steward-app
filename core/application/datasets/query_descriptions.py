"""The ready queries of a dataset, as the author of a workflow chooses one."""

from __future__ import annotations

from typing import Any

from core.application.datasets.query_knowledge_cards import with_card_states
from core.application.datasets.query_versions import VERSION_CONTENT_FIELDS
from core.application.datasets.saved_query_service import SavedQueries
from core.application.knowledge_base.access import holds
from core.application.management.scope import ScopeContext


def described_queries(db: Any, scope: ScopeContext, dataset_id: str) -> list[dict[str, Any]]:
    """Everyone sees what a query answers and takes; who manages datasets, also how."""
    managed = holds(scope, "registry.manage")
    rows = [
        _ready_version(db, row)
        for row in SavedQueries(db, scope).find(dataset_id=dataset_id)
        if managed or (row.get("enabled", True) and _usable_version(row))
    ]
    if managed:
        # The cards of the recommended version, which may not be those of a newer draft.
        rows = with_card_states(db, scope, rows)
    return [_described(row, managed=managed) for row in rows]


def _usable_version(row: dict[str, Any]) -> bool:
    return row["versioned_by"] == "extension" or bool(row.get("approved_version"))


def _ready_version(db: Any, row: dict[str, Any]) -> dict[str, Any]:
    """The row with the content of the version it recommends, not of a newer draft."""
    approved = row.get("approved_version")
    if row["versioned_by"] != "query" or not approved or approved == row.get("version"):
        return row
    version = db.get_dataset_query_version(str(row["query_template_id"]), approved) or {}
    return {**row, **{field: version.get(field) for field in VERSION_CONTENT_FIELDS}}


def described_schema(snapshot: Any, scope: ScopeContext) -> dict[str, Any]:
    """The columns of a dataset; how its tables are linked only for who manages datasets."""
    schema = dict(snapshot) if isinstance(snapshot, dict) else {}
    if holds(scope, "registry.manage"):
        return schema
    for name in ("resources", "tables"):
        if isinstance(schema.get(name), list):
            schema[name] = [
                {key: value for key, value in table.items() if key != "constraints"}
                if isinstance(table, dict)
                else table
                for table in schema[name]
            ]
    return schema


def _described(row: dict[str, Any], *, managed: bool) -> dict[str, Any]:
    own = row["versioned_by"] == "query"
    description = {
        "query_template_id": row.get("query_template_id"),
        "display_name": row.get("display_name"),
        "description": row.get("description") or "",
        "parameters": row.get("params_schema_jsonb") or {},
        "outputs": row.get("output_schema_jsonb") or {},
    }
    if own:
        # The version a new step names: the newest one that ordinary runs may use.
        description["query_version"] = row.get("approved_version") or row.get("version")
        # The known correct figure helps whoever checks the query; to others it reads as an answer.
        description["explanation"] = {
            field: text
            for field, text in (row.get("explanation_jsonb") or {}).items()
            if managed or field != "control_figure"
        }
    if managed:
        description.update(
            {
                "enabled": bool(row.get("enabled", True)),
                "approved": bool(row.get("approved")),
                "latest_version": row.get("version") if own else None,
                "needs_check": bool(row.get("needs_check")),
                "knowledge_cards": row.get("knowledge_cards") or [],
                "query_language": row.get("query_language"),
                "definition": row.get("query_definition_jsonb") or {},
            }
        )
    return description


__all__ = ["described_queries", "described_schema"]
