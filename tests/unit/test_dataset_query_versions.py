"""Versions of saved dataset queries (ADR 0086 section 16)."""

from __future__ import annotations

from typing import Any

import pytest

from core.application.datasets.query_versions import (
    UNAPPROVED_QUERIES_META_KEY,
    may_approve_queries,
    normalize_explanation,
    normalize_knowledge_cards,
    require_query_approval,
    rows_may_be_missing,
    same_version_content,
)
from core.application.datasets.saved_query_errors import SavedQueryContractError
from core.application.management.errors import ServiceForbiddenError
from core.application.management.scope import normalize_scope
from core.application.orchestration.dataset_query_step_runtime import execute_dataset_query_step
from core.application.workflows.test_run_submission_service import _bounded_caller_meta
from tests.unit.test_dataset_query_step_runtime import _patch_runtime

APPROVED = "2026-12-22T10:00:00Z"


def _version(sql: str, *, approved: bool = True) -> dict[str, Any]:
    return {
        "query_language": "sql",
        "query_definition_jsonb": {"sql": sql},
        "params_schema_jsonb": {},
        "output_schema_jsonb": {},
        "approved_at": APPROVED if approved else None,
    }


@pytest.fixture
def world(monkeypatch):
    """Version 1 is in use; version 2 is the latest and reads other rows."""
    captured = _patch_runtime(monkeypatch)
    db = captured["registry"].db_store
    db.templates["query-1"].update(
        legacy_version=None,
        version=2,
        query_definition_jsonb={"sql": "SELECT id FROM users WHERE id > 2"},
    )
    db.versions = {
        ("query-1", 1): _version("SELECT id FROM users WHERE id > 1"),
        ("query-1", 2): _version("SELECT id FROM users WHERE id > 2"),
    }
    return captured


def _run(config: dict[str, Any] | None = None, **state: Any) -> dict[str, Any]:
    return execute_dataset_query_step(
        step={"override": {"dataset_query": {"query_template_id": "query-1", **(config or {})}}},
        state={"job_id": "job-1", "workflow_id": "wf-1", **state},
    )


def _executed_sql(captured: dict[str, Any]) -> str:
    template = captured["kwargs"]["input_payload"]["query_template"]
    return template["query_definition_jsonb"]["sql"]


def _error(result: dict[str, Any]) -> dict[str, Any]:
    assert result["ok"] is False
    return result["errors"][0]


def test_edit_does_not_change_existing_workflow(world) -> None:
    assert _run({"query_version": 1})["ok"] is True
    assert _executed_sql(world) == "SELECT id FROM users WHERE id > 1"

    assert _run({"query_version": 2})["ok"] is True
    assert _executed_sql(world) == "SELECT id FROM users WHERE id > 2"


def test_a_step_from_before_the_versions_runs_the_legacy_version(world) -> None:
    db = world["registry"].db_store
    db.templates["query-1"]["legacy_version"] = 1

    assert _run()["ok"] is True
    assert _executed_sql(world) == "SELECT id FROM users WHERE id > 1"


def test_a_step_without_a_version_of_a_new_query_says_what_to_do(world) -> None:
    error = _error(_run())

    assert error["code"] == "query_version_missing"
    assert "Choose a version" in error["message"]
    assert "kwargs" not in world


def test_a_missing_or_invalid_version_never_runs_another_one(world) -> None:
    assert _error(_run({"query_version": 7}))["code"] == "query_version_not_found"
    for wrong in (0, -1, True, "latest", 1.5):
        assert _error(_run({"query_version": wrong}))["code"] == "query_version_invalid"
    assert "kwargs" not in world


def test_the_parameters_of_the_version_apply_not_those_of_the_latest(world) -> None:
    db = world["registry"].db_store
    db.templates["query-1"]["params_schema_jsonb"] = {
        "properties": {"day": {"type": "string"}},
        "required": ["day"],
    }

    assert _run({"query_version": 1})["ok"] is True


# --- approval ---------------------------------------------------------------------


def _job_meta(world, **meta: Any) -> None:
    world["registry"].db_store.jobs["job-1"]["meta"] = meta


def test_an_unapproved_version_is_refused_with_a_clear_reason(world) -> None:
    world["registry"].db_store.versions[("query-1", 2)]["approved_at"] = None

    error = _error(_run({"query_version": 2}))

    assert error["code"] == "query_version_not_approved"
    assert "Version 2" in error["message"] and "approve" in error["message"]
    assert "kwargs" not in world


def test_an_unapproved_version_runs_in_an_administrators_browser_test_run(world) -> None:
    world["registry"].db_store.versions[("query-1", 2)]["approved_at"] = None
    _job_meta(world, test_mode=True, workflow_id="wf-1", **{UNAPPROVED_QUERIES_META_KEY: True})

    assert _run({"query_version": 2})["ok"] is True
    assert _executed_sql(world) == "SELECT id FROM users WHERE id > 2"


@pytest.mark.parametrize(
    "meta",
    [
        {},
        {"test_mode": True, "workflow_id": "wf-1"},
        {"workflow_id": "wf-1", UNAPPROVED_QUERIES_META_KEY: True},
        {"test_mode": True, "workflow_id": "wf-parent", UNAPPROVED_QUERIES_META_KEY: True},
        {"test_mode": True, "workflow_id": "wf-1", UNAPPROVED_QUERIES_META_KEY: "true"},
    ],
    ids=["ordinary run", "test run of a token", "not a test run", "child workflow", "forged"],
)
def test_every_other_run_refuses_an_unapproved_version(world, meta) -> None:
    world["registry"].db_store.versions[("query-1", 2)]["approved_at"] = None
    _job_meta(world, **meta)

    # What a workflow writes to its own state changes nothing.
    result = _run({"query_version": 2}, test_mode=True, meta={UNAPPROVED_QUERIES_META_KEY: True})

    assert _error(result)["code"] == "query_version_not_approved"


def _scope(role: str = "admin", source: str = "local", **values: Any):
    return normalize_scope(principal_type=role, auth_source=source, **values)


def test_only_an_administrator_signed_in_to_the_application_approves() -> None:
    assert may_approve_queries(_scope())
    assert may_approve_queries(_scope(source="external"))
    for scope in (
        None,
        _scope("operator"),
        _scope("viewer"),
        _scope(source="pat", token_scopes=frozenset({"admin:all", "queries.approve"})),
        _scope(source="oauth", token_scopes=frozenset({"admin:all"})),
        _scope("service_account", source="token", token_scopes=frozenset({"admin:all"})),
        _scope(permissions=frozenset({"registry.manage"})),
    ):
        assert not may_approve_queries(scope)
        with pytest.raises(ServiceForbiddenError, match="administrator"):
            require_query_approval(scope)


def test_the_test_run_mark_comes_only_from_the_server() -> None:
    assert _bounded_caller_meta({UNAPPROVED_QUERIES_META_KEY: True}) == {
        UNAPPROVED_QUERIES_META_KEY: True
    }
    for value in (False, None, "true", 1):
        assert _bounded_caller_meta({UNAPPROVED_QUERIES_META_KEY: value}) == {}


# --- an incomplete answer ----------------------------------------------------------


def _answer(
    monkeypatch,
    *,
    rows: int,
    version: int | None = 1,
    limit: int = 100,
    **flags: Any,
):
    captured = _patch_runtime(
        monkeypatch,
        response={
            "ok": True,
            "result": {"rows": [{"id": n} for n in range(rows)], "row_count": rows, **flags},
            "errors": [],
        },
    )
    # The shared query ends with its own LIMIT; here only the step's limit may cut the answer.
    template = captured["registry"].db_store.templates["query-1"]
    template["query_definition_jsonb"] = {"sql": "SELECT id FROM users WHERE id > 0"}
    config: dict[str, Any] = {"query_template_id": "query-1", "row_limit": limit}
    if version is not None:
        config["query_version"] = version
    result = execute_dataset_query_step(
        step={"override": {"dataset_query": config}}, state={"job_id": "job-1"}
    )
    return result, captured


def test_the_result_says_what_its_figures_mean(world) -> None:
    db = world["registry"].db_store
    db.versions[("query-1", 1)]["explanation_jsonb"] = {
        "measure": "Every tourist once",
        "control_figure": "July 2027: 4 arrivals",
    }

    about = _run({"query_version": 1})["result"]["about"]

    assert about["measure"] == "Every tourist once"
    assert about["query_version"] == 1
    assert about["time_zone"] == ""
    # A fixed figure of another period would be read as the total of this run.
    assert "control_figure" not in about
    assert about["calculated_at"].endswith("+00:00")
    assert "about" not in _answer_of_an_older_step(world)


def _answer_of_an_older_step(world) -> dict[str, Any]:
    world["registry"].db_store.templates["query-1"]["legacy_version"] = 1
    return _run()["result"]


def test_truncated_report_stops(monkeypatch) -> None:
    """101 groups at a limit of 100: a report with 100 of them would look complete."""
    result, _captured = _answer(monkeypatch, rows=100, truncated=True)

    error = _error(result)
    assert error["code"] == "query_result_incomplete"
    assert "reached the limit of 100 rows" in error["message"]
    assert result["state_patch"] == {}


@pytest.mark.parametrize("flags", [{}, {"truncated": False}], ids=["silent", "says no"])
def test_an_answer_that_reaches_the_limit_stops(monkeypatch, flags) -> None:
    """The SQL connectors put the limit into the statement and always say ``false``."""
    result, _captured = _answer(monkeypatch, rows=100, **flags)

    assert _error(result)["code"] == "query_result_incomplete"
    assert _answer(monkeypatch, rows=99)[0]["ok"] is True


@pytest.mark.parametrize(
    ("sql", "missing"),
    [
        ("SELECT id FROM t LIMIT 10", False),
        ("SELECT id FROM t LIMIT 10 OFFSET 5;", False),
        ("SELECT id FROM t LIMIT 500", True),
        ("SELECT id FROM t", True),
    ],
)
def test_a_deliberate_top_ten_is_the_whole_answer(sql, missing) -> None:
    query = {"query_definition_jsonb": {"sql": sql}}
    answer = {"rows": [{"id": n} for n in range(10)], "truncated": False}

    assert rows_may_be_missing(query, answer, 10) is missing


def test_a_connector_that_lowers_the_limit_in_silence_stops(monkeypatch) -> None:
    """Asked for 1000 rows, some connectors return 100 and say nothing is missing."""
    result, _captured = _answer(monkeypatch, rows=100, limit=1000, truncated=False)

    assert _error(result)["code"] == "query_result_incomplete"
    assert "exactly 100 rows although 1000 were allowed" in _error(result)["message"]
    for rows in (99, 101):
        assert _answer(monkeypatch, rows=rows, limit=1000)[0]["ok"] is True


@pytest.mark.parametrize(
    ("sql", "stated"),
    [("SELECT id FROM t LIMIT 1000", {}), ("SELECT id FROM t", {"row_limit": 1000})],
    ids=["the query names a limit", "the connector names its limit"],
)
def test_a_report_of_exactly_a_hundred_groups_can_be_whole(sql, stated) -> None:
    query = {"query_definition_jsonb": {"sql": sql}}
    answer = {"rows": [{"id": n} for n in range(100)], "truncated": False, **stated}

    assert rows_may_be_missing(query, answer, 1000) is False


def test_the_limit_a_connector_names_counts() -> None:
    answer = {"rows": [{"id": n} for n in range(50)], "truncated": False, "row_limit": 50}

    assert rows_may_be_missing({}, answer, 1000) is True


@pytest.mark.parametrize("flags", [{"truncated": True}, {"truncated": False}], ids=["says", "no"])
def test_a_step_from_before_the_versions_goes_on_and_says_that_rows_may_be_missing(
    monkeypatch, flags
) -> None:
    result, _captured = _answer(monkeypatch, rows=100, version=None, **flags)

    assert result["ok"] is True
    assert len(result["result"]["rows"]) == 100
    assert result["result"]["truncated"] is True
    assert result["state_patch"]["dataset_query_result"]["truncated"] is True


# --- the content of a version --------------------------------------------------------

CARD = {
    "base_id": "00000000-0000-0000-0000-0000000000b1",
    "card_id": "00000000-0000-0000-0000-0000000000c1",
    "revision": 3,
}


def test_the_explanation_keeps_only_the_known_fields() -> None:
    assert normalize_explanation({"measure": " arrivals ", "period": ""}) == {"measure": "arrivals"}
    assert normalize_explanation(None) == {}
    for wrong in ("text", {"formula": "x"}, {"measure": "x" * 2001}):
        with pytest.raises(SavedQueryContractError):
            normalize_explanation(wrong)


def test_knowledge_cards_are_named_by_base_card_and_revision() -> None:
    assert normalize_knowledge_cards([CARD, {**CARD, "title": "dropped"}]) == [CARD]
    for wrong in ({}, [{"card_id": CARD["card_id"]}], [{**CARD, "base_id": "x"}], [CARD] * 21):
        if wrong == {}:
            assert normalize_knowledge_cards(wrong) == []
            continue
        with pytest.raises(SavedQueryContractError):
            normalize_knowledge_cards(wrong)


def test_a_later_check_of_the_cards_is_not_another_version() -> None:
    version = {**_version("SELECT 1 LIMIT 1"), "knowledge_cards_jsonb": [CARD]}
    checked = {**version, "knowledge_cards_jsonb": [{**CARD, "checked_revision": 5}]}

    assert same_version_content(version, checked)
    assert not same_version_content(version, {**version, "explanation_jsonb": {"measure": "x"}})
    assert not same_version_content(version, _version("SELECT 2 LIMIT 1"))
