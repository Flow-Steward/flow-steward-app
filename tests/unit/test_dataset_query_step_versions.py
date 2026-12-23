"""A workflow step names an existing saved query and its version, wherever it is written."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest
import yaml

from core.application.registry import contract_validation_workflow_readiness
from core.application.registry.contract_validation import validate_workflow_readiness
from core.application.workflows.workflow_change_normalization import (
    WorkflowChangeNormalizationError,
    normalize_change_operations,
)
from tests._workflow_definitions import linear_workflow
from tests.unit.test_workflow_authoring_catalog import SCOPE
from tests.unit.test_workflow_authoring_drafts import DraftDB, bundle, lead_with, service

SCHEMA = {
    "type": "object",
    "properties": {"day": {"type": "string"}},
    "required": ["day"],
}


@pytest.fixture(autouse=True)
def _bound_connection(monkeypatch) -> None:
    monkeypatch.setattr(
        contract_validation_workflow_readiness,
        "_dataset_query_connection_binding_issue",
        lambda *_args: "",
    )


def _step(**config: Any) -> dict[str, Any]:
    return {
        "step_id": "load",
        "step_kind": "dataset_query",
        "override": {"dataset_query": {"query_template_id": "q", **config}},
    }


class _QueryDB(DraftDB):
    def __init__(self, **query: Any) -> None:
        super().__init__()
        self.query: dict[str, Any] | None = {
            "query_template_id": "q",
            "dataset_id": "tourism",
            "display_name": "Arrivals",
            "legacy_version": None,
            **query,
        }
        self.versions = {
            1: {"approved_at": "now", "params_schema_jsonb": {}},
            2: {"approved_at": None, "params_schema_jsonb": SCHEMA},
        }
        self.datasets["tourism"] = {
            "dataset_id": "tourism",
            "account_id": SCOPE["account_id"],
            "display_name": "Tourism",
            "enabled": True,
        }

    def get_dataset_query_template(self, query_id: str, include_trashed: bool = False):
        return deepcopy(self.query) if query_id == "q" else None

    def get_dataset_query_version(self, _query_id: str, version: int):
        return deepcopy(self.versions.get(version))


def _codes(rows: list[dict[str, Any]]) -> list[str]:
    return [row["code"] for row in rows if "dataset" in row["code"]]


def _readiness(db: _QueryDB, step: dict[str, Any], **workflow: Any) -> dict[str, Any]:
    row = {**linear_workflow(step, workflow_id="wf"), **workflow}
    db.get_workflow = lambda _workflow_id: deepcopy(row)
    return validate_workflow_readiness(db, "wf")


# --- readiness --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "config", "code"),
    [
        ({}, {"query_template_id": "gone"}, "workflow.step_dataset_query_not_found"),
        ({}, {}, "workflow.step_dataset_query_version_missing"),
        ({}, {"query_version": 9}, "workflow.step_dataset_query_version_not_found"),
        ({}, {"query_version": "latest"}, "workflow.step_dataset_query_version_invalid"),
    ],
)
def test_a_step_without_a_usable_version_is_not_ready(query, config, code) -> None:
    result = _readiness(_QueryDB(**query), _step(**config))

    assert _codes(result["errors"]) == [code]


def test_a_deleted_query_stops_enabling_and_not_a_run_that_may_never_need_it() -> None:
    """A workflow enabled before its query was deleted goes on; the step itself fails."""
    db = _QueryDB()
    _readiness(db, _step(query_template_id="gone"))
    code = ["workflow.step_dataset_query_not_found"]

    enabling = validate_workflow_readiness(db, "wf")
    assert (enabling["valid"], _codes(enabling["errors"])) == (False, code)
    run = validate_workflow_readiness(db, "wf", starting=True)
    assert (run["valid"], _codes(run["errors"]), _codes(run["warnings"])) == (True, [], code)


def test_a_version_waiting_for_approval_is_a_warning_and_its_parameters_are_checked() -> None:
    result = _readiness(_QueryDB(), _step(query_version=2))

    assert _codes(result["warnings"]) == ["workflow.step_dataset_query_version_not_approved"]
    assert _codes(result["errors"]) == ["workflow.step_dataset_query_required_parameter_unmapped"]
    mapped = _readiness(_QueryDB(), _step(query_version=2, params={"day": "today"}))
    assert _codes(mapped["errors"]) == []


@pytest.mark.parametrize(
    ("query", "config"),
    [
        ({}, {"query_version": 1}),
        ({"legacy_version": 1}, {}),
        ({"source_install_id": "install-1"}, {}),
    ],
    ids=["named", "saved before versions", "query of an extension"],
)
def test_a_usable_version_is_ready(query, config) -> None:
    result = _readiness(_QueryDB(**query), _step(**config))

    assert _codes(result["errors"] + result["warnings"]) == []


# --- changing a workflow -----------------------------------------------------------------


def _change(stored: list[dict[str, Any]], operation: dict[str, Any]) -> list[Any]:
    return normalize_change_operations(
        {"steps": stored}, [operation], query_needs_version=lambda query_id: query_id == "q"
    )


def test_a_newly_chosen_query_needs_its_version() -> None:
    create = {"op": "create_step", "step": _step()}
    with pytest.raises(WorkflowChangeNormalizationError, match="query_version"):
        _change([], create)
    with pytest.raises(WorkflowChangeNormalizationError, match="query_version"):
        _change(
            [_step(query_version=1)],
            {
                "op": "update_step_config",
                "step_id": "load",
                "patch": {"override": _step()["override"]},
            },
        )
    assert _change([], {"op": "create_step", "step": _step(query_version=1)})


def test_a_step_from_before_the_versions_may_still_be_edited() -> None:
    patch = {"override": _step(row_limit=50)["override"]}
    operation = {"op": "update_step_config", "step_id": "load", "patch": patch}

    assert _change([_step()], operation)[0]["patch"] == patch


# --- drafts of an assistant --------------------------------------------------------------


def _draft(db: _QueryDB, step: dict[str, Any]) -> dict[str, Any]:
    parsed = yaml.safe_load(bundle())
    lead_with(parsed, [step])
    return service(db).validate(
        scope=SCOPE, project_id="project", bundle_yaml=yaml.safe_dump(parsed)
    )


def _blocking(result: dict[str, Any]) -> list[str]:
    return [row["code"] for row in result["issues"] if row["blocking"]]


def test_a_draft_names_a_query_and_its_version() -> None:
    result = _draft(_QueryDB(), _step(query_version=1))

    assert _blocking(result) == []
    assert result["can_save"] is True


@pytest.mark.parametrize(
    ("query", "config", "code"),
    [
        ({}, {"query_template_id": "gone"}, "authoring.reference_not_permitted"),
        ({"dataset_id": "foreign"}, {"query_version": 1}, "authoring.reference_not_permitted"),
        ({"legacy_version": 1}, {}, "authoring.dataset_query_version_missing"),
        ({}, {"query_version": 7}, "authoring.dataset_query_version_not_found"),
    ],
    ids=["missing query", "query of a hidden dataset", "no version", "missing version"],
)
def test_a_draft_with_an_unusable_query_is_refused(query, config, code) -> None:
    result = _draft(_QueryDB(**query), _step(**config))

    assert _blocking(result)[0] == code
    assert result["can_save"] is False


def test_a_draft_may_use_a_version_waiting_for_approval() -> None:
    result = _draft(_QueryDB(), _step(query_version=2, params={"day": "today"}))

    assert _blocking(result) == []
    assert "workflow.step_dataset_query_version_not_approved" in str(result)
