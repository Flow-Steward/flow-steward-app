"""Saved dataset queries: find, check, try, save and approve them.

The browser, the API and the assistant's tools share these rules. A query stays inside its
dataset's connection, tables and limits; :mod:`saved_query_contract` refuses anything but
one bounded read.
"""

from __future__ import annotations

import time
from typing import Any

from core.application.datasets import query_knowledge_cards
from core.application.datasets.catalog_scope import (
    _dataset_visible_to_project_restricted_scope,
    _scope_matches_row,
    _template_declares_scope,
    _template_matches_dataset,
)
from core.application.datasets.identifier_repository import _query_template_id
from core.application.datasets.query_error_reasons import reasons_without_data
from core.application.datasets.query_versions import (
    VERSION_CONTENT_FIELDS,
    may_approve_queries,
    query_own_limit,
    query_owned_by_extension,
    query_with_own_limit_at_most,
    require_query_approval,
    rows_may_be_missing,
)
from core.application.datasets.saved_query_execution import run_saved_query_action
from core.application.management.errors import (
    ServiceNotFoundError,
    ServiceUnavailableError,
    ServiceValidationError,
)
from core.application.management.scope import ScopeContext
from core.application.registry.projected_artifact_rows import (
    projection_aware_catalog_row,
    projection_aware_catalog_rows,
)
from core.application.registry.saved_query_contract import validate_saved_query_contract
from core.application.secrets.authority import is_interactive_human

DATASET_NOT_FOUND = "Dataset not found"
QUERY_NOT_FOUND = "Saved query not found"
#: Dataset metadata: an administrator lets assistants see sample rows of this dataset.
SAMPLE_ROWS_METADATA_KEY = "assistant_sample_rows"

#: SQL connectors return no more for a short look, whatever is asked for.
MAX_PREVIEW_ROWS = 100

#: What an answer may tell a caller who does not see rows. Anything a connector adds is
#: left out until it is known to carry no data.
_ROWLESS_RESULT_FIELDS = (
    "output_schema",
    "row_count",
    "truncated",
    "valid",
    "bytes_processed",
)


def sample_rows_allowed(dataset: dict[str, Any] | None) -> bool:
    metadata = (dataset or {}).get("metadata_jsonb")
    return isinstance(metadata, dict) and metadata.get(SAMPLE_ROWS_METADATA_KEY) is True


def keep_sample_rows_choice(
    payload: dict[str, Any], existing: dict[str, Any] | None, scope: ScopeContext
) -> dict[str, Any]:
    """Only a person in the browser decides whether assistants see sample rows."""
    if is_interactive_human(scope):
        return payload
    metadata = {**(payload.get("metadata_jsonb") or {})}
    metadata.pop(SAMPLE_ROWS_METADATA_KEY, None)
    if sample_rows_allowed(existing):
        metadata[SAMPLE_ROWS_METADATA_KEY] = True
    return {**payload, "metadata_jsonb": metadata}


class SavedQueries:
    def __init__(self, db: Any, scope: ScopeContext) -> None:
        self._db = db
        self._scope = scope

    def _storage(self, method: str) -> Any:
        found = getattr(self._db, method, None)
        if not callable(found):
            raise ServiceUnavailableError("Saved query storage is not available")
        return found

    # --- what the caller may use -------------------------------------------------

    def dataset(self, dataset_id: str) -> dict[str, Any]:
        """The dataset, inside the caller's account and, for a limited token, its projects."""
        row = projection_aware_catalog_row(
            self._db,
            "dataset",
            "dataset_id",
            dataset_id,
            self._db.get_dataset(dataset_id),
            account_id=self._scope.account_id,
        )
        if (
            not isinstance(row, dict)
            or not _scope_matches_row(row, self._scope)
            or not _dataset_visible_to_project_restricted_scope(row, self._scope)
        ):
            raise ServiceNotFoundError(DATASET_NOT_FOUND)
        return row

    def query(self, query_template_id: str, version: int | None = None) -> dict[str, Any]:
        fetch = getattr(self._db, "get_dataset_query_template", None)
        row = projection_aware_catalog_row(
            self._db,
            "saved_query",
            "query_template_id",
            query_template_id,
            fetch(query_template_id) if callable(fetch) else None,
            account_id=self._scope.account_id,
        )
        dataset_id = str((row or {}).get("dataset_id") or "").strip()
        if not isinstance(row, dict) or not dataset_id:
            raise ServiceNotFoundError(QUERY_NOT_FOUND)
        self.dataset(dataset_id)
        if _template_declares_scope(row) and not _scope_matches_row(row, self._scope):
            raise ServiceNotFoundError(QUERY_NOT_FOUND)
        if version is None or query_owned_by_extension(row):
            return row
        stored = self._version_row(query_template_id, version)
        content = {field: stored.get(field) for field in VERSION_CONTENT_FIELDS}
        content["param_schema_jsonb"] = content["params_schema_jsonb"]
        return {**row, **content, "version": version}

    def _version_row(self, query_template_id: str, version: int) -> dict[str, Any]:
        stored = self._storage("get_dataset_query_version")(query_template_id, version)
        if not stored:
            raise ServiceNotFoundError(f"Version {version} of this query was not found")
        return stored

    def _dataset_visible(self, dataset_id: str) -> bool:
        try:
            self.dataset(dataset_id)
        except ServiceNotFoundError:
            return False
        return True

    def find(self, *, dataset_id: str = "", project_id: str = "") -> list[dict[str, Any]]:
        list_templates = getattr(self._db, "list_dataset_query_templates", None)
        rows = list_templates(dataset_id=dataset_id or None) if callable(list_templates) else []
        rows = projection_aware_catalog_rows(
            self._db,
            "saved_query",
            "query_template_id",
            rows,
            account_id=self._scope.account_id,
        )
        rows = [
            row
            for row in rows
            if _template_matches_dataset(row, dataset_id)
            and (not _template_declares_scope(row) or _scope_matches_row(row, self._scope))
            and self._dataset_visible(str(row.get("dataset_id") or ""))
        ]
        if project_id:
            assigned = {
                str(row.get("dataset_id") or "").strip()
                for row in self._db.list_datasets(enabled_only=False, project_id=project_id)
            } - {""}
            rows = [row for row in rows if str(row.get("dataset_id") or "").strip() in assigned]
        return [self._with_status(row) for row in self._with_cards(rows)]

    def _with_cards(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return query_knowledge_cards.with_card_states(self._db, self._scope, rows)

    @staticmethod
    def _with_status(row: dict[str, Any]) -> dict[str, Any]:
        owned = query_owned_by_extension(row)
        return {
            **row,
            "versioned_by": "extension" if owned else "query",
            "approved": owned or bool(row.get("approved_at")),
        }

    # --- saving and approving ----------------------------------------------------

    def save(self, payload: dict[str, Any], query_template_id: str = "") -> dict[str, Any]:
        """Save a query; a changed one becomes a new version.

        What a person with the right to approve saves in the browser is approved by that.
        What a token saves waits for such a person.
        """
        if query_template_id:
            existing = self.query(query_template_id)
            payload = {**payload, "query_template_id": query_template_id}
            if str(existing.get("dataset_id")) != str(payload.get("dataset_id")):
                raise ServiceValidationError("A saved query cannot be moved to another dataset")
        dataset = self.dataset(str(payload.get("dataset_id") or ""))
        validate_saved_query_contract(payload, dataset=dataset)
        requested = str(payload.get("query_template_id") or "").strip()
        values = {**payload, "query_template_id": requested or _query_template_id()}
        if values.get("knowledge_cards") is not None:
            values["knowledge_cards"] = query_knowledge_cards.chosen_cards(
                self._db, self._scope, values["knowledge_cards"]
            )
        approves = may_approve_queries(self._scope)
        row = self._storage("save_dataset_query_template")(
            values,
            author=self._scope.actor_name,
            approved_by=self._scope.actor_name if approves else "",
            origin="browser" if is_interactive_human(self._scope) else "token",
        )
        # The written row does not know the approvals of the versions; the stored query does.
        saved = self._storage("get_dataset_query_template")(row["query_template_id"]) or row
        return self._with_status(self._with_cards([saved])[0])

    def versions(self, query_template_id: str) -> list[dict[str, Any]]:
        row = self.query(query_template_id)
        if query_owned_by_extension(row):
            return []
        rows = self._storage("list_dataset_query_versions")(query_template_id)
        return [
            {**version, "approved": bool(version.get("approved_at"))}
            for version in self._with_cards(rows)
        ]

    def approve(self, query_template_id: str, version: int) -> dict[str, Any]:
        """Approve a version, or confirm it again after its knowledge cards changed."""
        require_query_approval(self._scope)
        row = self.query(query_template_id)
        if query_owned_by_extension(row):
            raise ServiceValidationError("Installing the extension approves its queries")
        cards = self._version_row(query_template_id, version).get("knowledge_cards_jsonb") or []
        stored = self._storage("approve_dataset_query_version")(
            query_template_id,
            version,
            approved_by=self._scope.actor_name,
            knowledge_cards=query_knowledge_cards.checked_cards(self._db, self._scope, cards),
        )
        return {**self._with_cards([stored])[0], "approved": True}

    def toggle(self, query_template_id: str) -> bool:
        self.query(query_template_id)
        return bool(self._storage("toggle_dataset_query_template")(query_template_id))

    def delete(self, query_template_id: str) -> None:
        self.query(query_template_id)
        self._storage("delete_dataset_query_template")(query_template_id)

    # --- checking and trying -------------------------------------------------------

    def unsaved(self, payload: dict[str, Any]) -> dict[str, Any]:
        """A query that is only being written; nothing is stored."""
        dataset = self.dataset(str(payload.get("dataset_id") or ""))
        validate_saved_query_contract(payload, dataset=dataset)
        return {**payload, "query_template_id": "", "display_name": "Unsaved query"}

    def run(
        self,
        query: dict[str, Any],
        action_id: str,
        *,
        params: dict[str, Any] | None = None,
        project_id: str | None = None,
        row_limit: int = MAX_PREVIEW_ROWS,
    ) -> dict[str, Any]:
        """Check or try a query in its database and say how much of the answer came back."""
        limit = max(1, min(int(row_limit or MAX_PREVIEW_ROWS), MAX_PREVIEW_ROWS))
        started = time.monotonic()
        response = run_saved_query_action(
            self._db,
            query_with_own_limit_at_most(query, limit),
            action_id,
            scope=self._scope,
            params=params or {},
            project_id=project_id,
            row_limit=limit,
        )
        sees_rows = self._sees_rows(query)
        if not sees_rows:
            # A database quotes the data it could not use in its message.
            response = {
                "ok": bool(response.get("ok")),
                "result": response.get("result"),
                "errors": reasons_without_data(response.get("errors"), query),
            }
        result = response.get("result")
        if not isinstance(result, dict):
            return response if sees_rows else {**response, "result": {}}
        result = {**result, "duration_ms": int((time.monotonic() - started) * 1000)}
        if action_id == "preview_query" and response.get("ok"):
            result.update(_completeness(query, result, limit))
        if not sees_rows:
            kept = (*_ROWLESS_RESULT_FIELDS, "duration_ms", *_COMPLETENESS_FIELDS)
            hidden = any(isinstance(result.get(key), list) for key in result if key not in kept)
            result = {key: result[key] for key in kept if key in result}
            result["rows_hidden"] = hidden
        return {**response, "result": result}

    def _sees_rows(self, query: dict[str, Any]) -> bool:
        if is_interactive_human(self._scope):
            return True
        return sample_rows_allowed(self._db.get_dataset(str(query.get("dataset_id") or "")))


_COMPLETENESS_FIELDS = ("returned_rows", "total_rows", "complete", "row_limit", "query_limit")


def _completeness(query: dict[str, Any], result: dict[str, Any], row_limit: int) -> dict[str, Any]:
    """ "Returned N rows" is not "N rows in total": say which of the two it is."""
    rows = result.get("rows")
    returned = len(rows) if isinstance(rows, list) else int(result.get("row_count") or 0)
    truncated = rows_may_be_missing(query, result, row_limit)
    query_limit = query_own_limit(query)
    complete = not truncated and (query_limit is None or returned < query_limit)
    return {
        "returned_rows": returned,
        "total_rows": returned if complete else None,
        "complete": complete,
        "row_limit": row_limit,
        # The query's own LIMIT cut the answer: right for a top 10, wrong for a report.
        "query_limit": query_limit if not truncated and not complete else None,
    }


__all__ = [
    "SAMPLE_ROWS_METADATA_KEY",
    "SavedQueries",
    "keep_sample_rows_choice",
    "sample_rows_allowed",
]
