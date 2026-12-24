"""The time of a source and the state it names go together wherever a workflow is written."""

from __future__ import annotations

from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from core.application.registry import contract_validation_workflow_readiness as readiness
from core.application.registry.contract_validation import validate_workflow_readiness
from core.application.workflows.authoring.schema import WorkflowAuthoringSchema
from core.application.workflows.workflow_definition_service import (
    WorkflowDefinitionChangeError,
    apply_workflow_changes,
    readiness_from_validator,
)
from core.application.workflows.workflow_portability import (
    WorkflowPortabilityError,
    WorkflowPortabilityService,
)
from tests._workflow_definitions import linear_workflow
from tests.unit.test_workflow_authoring_drafts import SCOPE, DraftDB, bundle, lead_with, service
from tests.unit.test_workflow_portability import _resolved_db
from tests.unit.test_workflow_step_config_contracts import _ChangeStore, _WorkflowDB

COMPARE = {
    "action": "compare",
    "base_ids": ["11111111-1111-4111-8111-111111111111"],
    "records": "state.rows",
    "sync_set": "release",
    "record_key": "id",
    "full_list": False,
    "result_target": "state.changes",
}
TIME, STATE = {"as_of": "state.moment"}, {"source_version": "state.commit"}
ONE_ALONE = pytest.mark.parametrize(
    "given, missing", [(TIME, "source_version"), (STATE, "as_of")], ids=["time", "state"]
)


@pytest.fixture(autouse=True)
def _bases_are_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whether the base of a step may be used is asked in the database, and tested elsewhere."""
    monkeypatch.setattr(readiness, "_knowledge_base_issues", lambda *_args: [])


def _step(**given: Any) -> dict[str, Any]:
    override = {"knowledge_base": {**COMPARE, **given}}
    return {"step_id": "compare", "step_kind": "knowledge_base", "override": override}


def _bundle(**given: Any) -> str:
    parsed = yaml.safe_load(bundle())
    lead_with(parsed, [_step(**given)])
    return yaml.safe_dump(parsed)


def _of_the_pair(issues: Any) -> list[dict[str, Any]]:
    return [
        dict(issue)
        for issue in issues or []
        if str(issue.get("path") or "").endswith((".as_of", ".source_version"))
    ]


def _says_what_is_missing(issues: Any, missing: str) -> None:
    # A draft names it twice: as a fault of the file and as one of the workflow.
    found = {(issue["path"], issue["message"]) for issue in _of_the_pair(issues)}
    for path, message in found:
        assert path.endswith(f"steps.compare.override.knowledge_base.{missing}")
        assert "Give as_of and source_version together" in message
    assert found


@ONE_ALONE
def test_a_check_of_a_workflow_names_the_missing_one(given: dict, missing: str) -> None:
    workflow = linear_workflow(_step(**given), workflow_id="after_a_release")
    result = validate_workflow_readiness(_WorkflowDB(workflow), "after_a_release")
    assert result["valid"] is False
    _says_what_is_missing(result["errors"], missing)


@ONE_ALONE
def test_a_draft_of_an_assistant_is_neither_accepted_nor_saved(given: dict, missing: str) -> None:
    db = DraftDB()
    where = {"scope": SCOPE, "project_id": "project", "bundle_yaml": _bundle(**given)}
    checked = service(db).validate(**where)
    assert checked["can_save"] is False
    _says_what_is_missing(checked["issues"], missing)
    with pytest.raises(WorkflowPortabilityError) as refused:
        service(db).save(**where)
    _says_what_is_missing(refused.value.errors, missing)
    assert db.workflows == {}


@ONE_ALONE
def test_a_file_is_not_imported(given: dict, missing: str) -> None:
    db = _resolved_db()
    portability = WorkflowPortabilityService(db)
    preflight = portability.preflight_import(_bundle(**given))
    assert preflight["can_apply"] is False
    found = [row.get("metadata") or {} for row in preflight["dependencies"]]
    assert [row["path"] for row in _of_the_pair(found)] == [
        f"workflows[0].steps.compare.override.knowledge_base.{missing}"
    ]
    with pytest.raises(WorkflowPortabilityError):
        portability.apply_import(_bundle(**given))
    assert db.save_calls == []


@ONE_ALONE
def test_a_change_of_a_working_workflow_is_refused(given: dict, missing: str) -> None:
    workflow = linear_workflow(_step(**TIME, **STATE), workflow_id="after_a_release", revision=3)
    store = _ChangeStore({**workflow, "revision": 3})
    change = {
        "op": "update_step_config",
        "step_id": "compare",
        "patch": {"override": _step(**given)["override"]},
    }
    with pytest.raises(WorkflowDefinitionChangeError) as refused:
        apply_workflow_changes(
            store,
            "after_a_release",
            expected_revision=3,
            operations=[change],
            author="test",
            readiness=readiness_from_validator(store, validate_workflow_readiness),
        )
    _says_what_is_missing(refused.value.issues, missing)
    assert store.saves == []


def test_both_or_neither_are_accepted_everywhere() -> None:
    for given in ({}, {**TIME, **STATE}):
        workflow = linear_workflow(_step(**given), workflow_id="after_a_release")
        result = validate_workflow_readiness(_WorkflowDB(workflow), "after_a_release")
        assert _of_the_pair(result["errors"]) == []
        db = DraftDB()
        where = {"scope": SCOPE, "project_id": "project", "bundle_yaml": _bundle(**given)}
        assert service(db).validate(**where)["can_save"] is True
        service(db).save(**where)
        [saved] = db.workflows.values()
        config = saved["steps"][0]["override"]["knowledge_base"]
        assert {name: config[name] for name in given} == given


def test_the_schema_an_assistant_reads_says_that_they_go_together() -> None:
    [step] = WorkflowAuthoringSchema().get(step_kind="knowledge_base")["step_kinds"]
    check = Draft202012Validator(step["profile_schema"])
    errors = lambda **given: [  # noqa: E731
        error.message for error in check.iter_errors({"knowledge_base": {**COMPARE, **given}})
    ]
    assert errors() == errors(**TIME, **STATE) == []
    assert "'source_version' is a dependency of 'as_of'" in errors(**TIME)
    assert "'as_of' is a dependency of 'source_version'" in errors(**STATE)
