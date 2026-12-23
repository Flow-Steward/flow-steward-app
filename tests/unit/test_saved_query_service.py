"""Finding, checking, trying, saving and approving saved queries (ADR 0086 section 16)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from core.application.datasets import saved_query_service
from core.application.datasets.query_versions import may_approve_queries
from core.application.datasets.saved_query_errors import SavedQueryContractError
from core.application.datasets.saved_query_service import (
    SavedQueries,
    keep_sample_rows_choice,
)
from core.application.knowledge_base.access import READ_PERMISSION, holds
from core.application.management.errors import (
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from core.application.management.scope import normalize_scope
from core.entrypoints.admin.datasets import _query_scope

BROWSER = normalize_scope(
    account_id="account-1", actor_id="anna", principal_type="admin", auth_source="local"
)
TOKEN = normalize_scope(
    account_id="account-1",
    actor_id="anna",
    principal_type="admin",
    auth_source="pat",
    token_scopes=frozenset({"admin:all"}),
)
SQL = "SELECT country, count(*) AS arrivals FROM bookings WHERE day > :day GROUP BY country"
DRAFT = {
    "dataset_id": "tourism",
    "display_name": "Arrivals",
    "query_language": "sql",
    "query_definition_jsonb": {"sql": SQL},
    "params_schema_jsonb": {"type": "object", "properties": {"day": {"type": "string"}}},
}


class _DB:
    def __init__(self) -> None:
        self.dataset = {
            "dataset_id": "tourism",
            "account_id": "account-1",
            "project_ids": ["3"],
            "metadata_jsonb": {},
            "resource_scope_jsonb": {"resources": [{"resource_id": "bookings"}]},
        }
        self.queries: dict[str, dict[str, Any]] = {}
        self.versions: dict[int, dict[str, Any]] = {}
        self.saved: list[dict[str, Any]] = []

    def get_dataset(self, dataset_id: str, include_trashed: bool = False):
        return dict(self.dataset) if dataset_id == "tourism" else None

    def list_datasets(self, **_kwargs):
        return [dict(self.dataset)]

    def get_dataset_query_template(self, query_id: str, include_trashed: bool = False):
        return self.queries.get(query_id)

    def list_dataset_query_templates(self, dataset_id: str | None = None):
        return list(self.queries.values())

    def save_dataset_query_template(self, payload, author, *, approved_by, origin):
        self.saved.append({"approved_by": approved_by, "origin": origin, "author": author})
        row = {**payload, "version": 1, "approved_at": "now" if approved_by else None}
        self.queries[payload["query_template_id"]] = row
        return row

    def get_dataset_query_version(self, _query_id: str, version: int):
        return self.versions.get(version)

    def approve_dataset_query_version(self, _query_id, version, *, approved_by, knowledge_cards):
        self.versions[version].update(approved_at="now", approved_by=approved_by)
        return self.versions[version]


@pytest.fixture
def db() -> _DB:
    return _DB()


@pytest.fixture
def answer(monkeypatch) -> dict[str, Any]:
    """What the connector answers, and what it was asked."""
    box: dict[str, Any] = {"result": {"rows": [], "row_count": 0}, "ok": True}

    def run(_db, query, action_id, **values):
        box.update(query=query, action=action_id, **values)
        return {"ok": box["ok"], "result": box["result"], "errors": box.get("errors", [])}

    monkeypatch.setattr(saved_query_service, "run_saved_query_action", run)
    return box


def _preview(db: _DB, scope: Any = BROWSER, sql: str = SQL, **values: Any) -> dict[str, Any]:
    queries = SavedQueries(db, scope)
    query = queries.unsaved({**DRAFT, "query_definition_jsonb": {"sql": sql}})
    return queries.run(query, "preview_query", **values)["result"]


def test_a_query_is_checked_before_it_is_saved(db, answer) -> None:
    queries = SavedQueries(db, TOKEN)
    queries.run(queries.unsaved(DRAFT), "validate_query", params={"day": "2026-12-22"})

    assert answer["action"] == "validate_query"
    assert answer["params"] == {"day": "2026-12-22"}
    assert answer["query"]["query_definition_jsonb"]["sql"] == SQL
    assert db.queries == {}


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM bookings WHERE id = 1",
        "SELECT * FROM bookings WHERE id = 1; DROP TABLE bookings",
        "UPDATE bookings SET day = NULL WHERE id = 1",
        "SELECT * FROM salaries WHERE id = 1",
    ],
)
def test_a_changing_query_or_a_foreign_table_never_reaches_the_database(db, answer, sql) -> None:
    for scope in (BROWSER, TOKEN):
        queries = SavedQueries(db, scope)
        payload = {**DRAFT, "query_definition_jsonb": {"sql": sql}}
        with pytest.raises(SavedQueryContractError):
            queries.unsaved(payload)
        with pytest.raises(SavedQueryContractError):
            queries.save(payload)
    assert "action" not in answer and db.saved == []


def test_a_foreign_dataset_looks_as_if_it_did_not_exist(db, answer) -> None:
    other_account = normalize_scope(account_id="account-2", principal_type="admin")
    limited = normalize_scope(account_id="account-1", allowed_project_ids=frozenset({"9"}))
    for scope in (other_account, limited):
        with pytest.raises(ServiceNotFoundError):
            SavedQueries(db, scope).unsaved(DRAFT)
        assert SavedQueries(db, scope).find() == []


# --- rows and how much of the answer they are ------------------------------------------


def test_preview_hides_rows_by_default(db, answer) -> None:
    answer["result"] = {
        "rows": [{"country": "Italy", "arrivals": 2}],
        "sample": [{"country": "Italy"}],
        "row_count": 1,
        "output_schema": {"properties": {"country": {"type": "string"}}},
        "truncated": False,
    }

    hidden = _preview(db, TOKEN)
    assert hidden["rows_hidden"] is True
    assert "Italy" not in str(hidden)
    assert hidden["returned_rows"] == hidden["total_rows"] == 1
    assert hidden["output_schema"]["properties"] == {"country": {"type": "string"}}
    assert hidden["duration_ms"] >= 0

    assert _preview(db, BROWSER)["rows"] == answer["result"]["rows"]
    db.dataset["metadata_jsonb"]["assistant_sample_rows"] = True
    assert _preview(db, TOKEN)["rows"] == answer["result"]["rows"]


def test_only_a_person_in_the_browser_lets_assistants_see_rows() -> None:
    asked = {"metadata_jsonb": {"assistant_sample_rows": True, "owner": "ops"}}
    allowed = {"metadata_jsonb": {"assistant_sample_rows": True}}

    assert keep_sample_rows_choice(asked, None, BROWSER) == asked
    assert keep_sample_rows_choice(asked, None, TOKEN) == {"metadata_jsonb": {"owner": "ops"}}
    assert keep_sample_rows_choice(asked, allowed, TOKEN) == asked
    # A token's edit does not switch it off by leaving it out either.
    kept = keep_sample_rows_choice({"metadata_jsonb": {}}, allowed, TOKEN)
    assert kept["metadata_jsonb"] == {"assistant_sample_rows": True}


@pytest.mark.parametrize(
    ("rows", "flags", "sql", "expected"),
    [
        (3, {"truncated": False}, SQL, {"complete": True, "total_rows": 3}),
        (100, {"truncated": True}, SQL, {"complete": False, "total_rows": None}),
        (100, {}, SQL, {"complete": False, "total_rows": None}),
        (100, {"truncated": False}, SQL, {"complete": False, "total_rows": None}),
        (
            10,
            {"truncated": False},
            f"{SQL} LIMIT 10",
            {"complete": False, "total_rows": None, "query_limit": 10},
        ),
        (
            7,
            {"truncated": False},
            f"{SQL} LIMIT 10",
            {"complete": True, "total_rows": 7, "query_limit": None},
        ),
    ],
    ids=[
        "all",
        "cut",
        "connector does not say",
        "limit reached",
        "cut by the query",
        "under the query's limit",
    ],
)
def test_returned_rows_are_not_rows_in_total(db, answer, rows, flags, sql, expected) -> None:
    answer["result"] = {"rows": [{"n": n} for n in range(rows)], "row_count": rows, **flags}

    result = _preview(db, sql=sql)

    assert result["returned_rows"] == rows
    assert expected.items() <= result.items()


def test_a_failed_trial_says_nothing_about_rows(db, answer) -> None:
    answer.update(ok=False, result={})

    result = _preview(db)

    assert "returned_rows" not in result and "total_rows" not in result


def test_a_preview_never_promises_more_rows_than_connectors_return(db, answer) -> None:
    answer["result"] = {"rows": [{"n": n} for n in range(100)], "truncated": False}

    result = _preview(db, row_limit=1000)

    assert answer["row_limit"] == 100
    assert (result["complete"], result["total_rows"]) == (False, None)


def test_a_query_with_a_high_limit_can_be_tried(db, answer) -> None:
    answer["result"] = {"rows": [{"n": n} for n in range(100)], "truncated": False}

    result = _preview(db, sql=f"{SQL} LIMIT 1000")

    assert answer["query"]["query_definition_jsonb"]["sql"] == f"{SQL} LIMIT 100"
    assert (result["complete"], result["query_limit"]) == (False, None)


@pytest.mark.parametrize("result", [{}, None], ids=["empty", "no result"])
@pytest.mark.parametrize(
    ("message", "told"),
    [
        ('invalid input syntax for type integer: "anna@example.com"', "type the query expects"),
        ("Conversion failed when converting anna@example.com to int", "type the query expects"),
        ('column "arrivalz" does not exist', "names a column that does not exist."),
        ("Key (email)=(anna@example.com) is broken", "The database refused the query"),
        ('column "bookings" does not exist', "does not exist: bookings."),
    ],
)
def test_the_reason_of_a_failure_carries_no_data(db, answer, message, told, result) -> None:
    """A database quotes the value it could not use."""
    errors = [{"code": "query_failed", "message": message, "detail": message}]
    answer.update(ok=False, result=result, errors=errors)
    queries = SavedQueries(db, TOKEN)

    refused = queries.run(queries.unsaved(DRAFT), "preview_query")

    assert refused["ok"] is False
    assert told in refused["errors"][0]["message"]
    assert "anna" not in str(refused) and "arrivalz" not in str(refused)
    shown = SavedQueries(db, BROWSER).run(queries.unsaved(DRAFT), "preview_query")
    assert shown["errors"] == errors


# --- saving and approving ---------------------------------------------------------------


def test_a_save_in_the_browser_approves_and_a_save_by_a_token_does_not(db) -> None:
    assert SavedQueries(db, BROWSER).save(DRAFT)["approved"] is True
    assert SavedQueries(db, TOKEN).save({**DRAFT, "approved_by": "anna"})["approved"] is False
    assert db.saved == [
        {"approved_by": "anna", "origin": "browser", "author": "anna"},
        {"approved_by": "", "origin": "token", "author": "anna"},
    ]


def test_a_save_says_which_version_workflows_may_still_run(db, monkeypatch) -> None:
    """Version 2 waits for approval; the assistant must not hear that nothing is approved."""
    query_id = SavedQueries(db, TOKEN).save(DRAFT)["query_template_id"]
    stored = db.get_dataset_query_template
    monkeypatch.setattr(
        db, "get_dataset_query_template", lambda key: {**stored(key), "approved_version": 1}
    )

    saved = SavedQueries(db, TOKEN).save(DRAFT, query_id)

    assert (saved["approved"], saved["approved_version"]) == (False, 1)


def test_a_saved_query_stays_in_its_dataset(db) -> None:
    query_id = SavedQueries(db, BROWSER).save(DRAFT)["query_template_id"]
    with pytest.raises(ServiceValidationError, match="another dataset"):
        SavedQueries(db, BROWSER).save({**DRAFT, "dataset_id": "other"}, query_id)


def test_only_a_person_approves(db) -> None:
    query_id = SavedQueries(db, TOKEN).save(DRAFT)["query_template_id"]
    db.versions[1] = {"version": 1, "approved_at": None}

    with pytest.raises(ServiceForbiddenError):
        SavedQueries(db, TOKEN).approve(query_id, 1)
    assert db.versions[1]["approved_at"] is None
    assert SavedQueries(db, BROWSER).approve(query_id, 1)["approved_by"] == "anna"
    with pytest.raises(ServiceNotFoundError):
        SavedQueries(db, BROWSER).approve(query_id, 2)


def test_an_older_version_is_tried_as_it_was_saved(db, answer) -> None:
    query_id = SavedQueries(db, BROWSER).save(DRAFT)["query_template_id"]
    old = "SELECT country FROM bookings WHERE day = 1"
    db.versions[1] = {"query_language": "sql", "query_definition_jsonb": {"sql": old}}

    queries = SavedQueries(db, BROWSER)
    queries.run(queries.query(query_id, 1), "preview_query")

    assert answer["query"]["query_definition_jsonb"]["sql"] == old


def test_an_extensions_query_is_approved_by_its_installation(db) -> None:
    db.queries["q"] = {
        **DRAFT,
        "query_template_id": "q",
        "validation_result_jsonb": {"projection_bridge": {"install_id": "install-1"}},
    }
    # Its projection is not active here, so ask the status rule directly.
    row = SavedQueries._with_status(db.queries["q"])

    assert (row["approved"], row["versioned_by"]) == (True, "extension")


# --- the caller of a query route ---------------------------------------------------------


@pytest.mark.parametrize(
    ("scopes", "reads_cards"), [(["knowledge.read"], True), (["registry.manage"], False)]
)
def test_a_token_names_knowledge_cards_only_with_its_own_scope(scopes, reads_cards) -> None:
    """The scope once lost the token's scopes, so an assistant could never name a card."""
    user = {
        "id": "u1",
        "username": "anna",
        "account_id": "account-1",
        "roles": ["admin"],
        "principal_type": "user",
        "auth_source": "pat",
        "scopes": scopes,
        "permissions": ["knowledge.read", "registry.manage"],
    }
    scope = _query_scope(SimpleNamespace(state=SimpleNamespace(auth_user=user)))

    assert holds(scope, READ_PERMISSION) is reads_cards
    assert may_approve_queries(scope) is False
