"""ADR 0075: what a person below admin gets of a run with hidden result fields."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.application.jobs.hidden_result import (
    RunView,
    check_decision,
    hidden_results,
    hides_fields,
    open_outputs,
    open_review,
    open_settings,
)
from core.application.knowledge_base.restricted_run import (
    open_event_payload,
    open_row,
    open_values,
    run_view,
)
from core.application.management.approval_repository import checked_review_decision
from core.application.management.command_models_api_inputs import ApprovalDecisionInput
from core.application.management.errors import ServiceError
from core.application.management.scope import ScopeContext
from core.application.registry.workflow_operator_form_model import OperatorSettings

SECRET = "PRIVATE-73.41"
VIEW = RunView(fields=frozenset({"margin"}))


class Store:
    def __init__(self, *names: str, invoked: bool = False, restricted: bool = False) -> None:
        self.found = {"run": (frozenset(names), invoked)} if names else {}
        self.restricted = restricted

    def hidden_result_fields(self, job_ids):
        return {key: self.found[key] for key in job_ids if key in self.found}

    def restricted_job_ids(self, job_ids):
        return frozenset(job_ids if self.restricted else ())


def person(kind: str | None, **more) -> ScopeContext:
    return ScopeContext(account_id="account", principal_type=kind, actor_id="someone", **more)


def test_who_is_not_told() -> None:
    assert all(hides_fields(person(kind)) for kind in ("operator", "viewer", "user", "guest"))
    # Machines and the work inside of the product keep their own rights.
    kept = (person("admin"), person("system_actor"), person("service_account"), person(None), None)
    assert not any(hides_fields(scope) for scope in kept)


def test_a_store_that_does_not_know_the_question_hides_nothing() -> None:
    assert hidden_results(MagicMock(), ["run"]) == {} == hidden_results(object(), ["run"])


def test_both_rules_hold_for_one_run() -> None:
    view = run_view(Store("margin", restricted=True), person("operator"), "run")
    assert view == RunView(restricted=True, fields=frozenset({"margin"}))
    assert view.reason == "knowledge_base" and not view.start_is_open
    view = run_view(Store("margin"), person("operator"), "run")
    assert view == VIEW and view.reason == "hidden_fields" and view.start_is_open
    assert run_view(Store("margin"), person("admin"), "run") is None


def test_a_row_keeps_its_start_and_loses_the_field() -> None:
    row = {
        "id": "run",
        "task_summary": "Bench",
        "final_report": SECRET,
        "error": SECRET,
        "meta": {
            "inputs": {"note": "Bench"},
            "final_report": SECRET,
            "workflow_outputs": {"outputs": {"price": 9, "margin": SECRET}},
        },
    }
    shown = open_row(row, VIEW)
    assert SECRET not in json.dumps(shown)
    assert shown["task_summary"] == "Bench" and shown["meta"]["inputs"] == {"note": "Bench"}
    assert shown["meta"]["workflow_outputs"]["outputs"] == {"price": 9}
    invoked = open_row(row, RunView(fields=frozenset({"margin"}), invoked=True))
    assert "Bench" not in json.dumps(invoked)
    assert invoked["meta"]["workflow_outputs"]["outputs"] == {}
    assert open_values({"inputs": {"a": 1}, "outputs": {}}, VIEW)["inputs"] == {"a": 1}


def test_a_hidden_report_is_no_report() -> None:
    declared = {"outputs": {"price": 9, "margin": SECRET}, "interface": {"report_output": "margin"}}
    assert open_outputs(declared, VIEW) == {"outputs": {"price": 9}, "artifacts": {}}
    declared["interface"]["report_output"] = "price"
    assert open_outputs(declared, VIEW)["interface"] == {"report_output": "price"}


def test_a_review_says_that_a_field_is_missing_and_not_what_it_holds() -> None:
    review = {
        "fields": [{"name": "price"}, {"name": "margin"}, {"name": "scan"}],
        "values": {"price": 9, "margin": {"artifact_id": "f-1"}, "scan": {"artifact_id": "f-2"}},
        "invalid": {"margin": SECRET},
        "original": [{"artifact_id": "f-1"}, {"artifact_id": "f-2"}, {"artifact_id": "f-3"}],
    }
    shown = open_review(review, VIEW)
    assert [row["name"] for row in shown["fields"]] == ["price", "scan"]
    assert shown["hidden_fields"] is True and shown["invalid"] == {}
    assert [file["artifact_id"] for file in shown["original"]] == ["f-2", "f-3"]
    assert "margin" not in shown["values"] and "margin" in review["values"]
    plain = open_review(review, RunView(fields=frozenset({"other"})))
    assert "hidden_fields" not in plain and plain["values"] == review["values"]


def test_a_list_has_no_column_or_filter_of_a_hidden_field() -> None:
    rows = [
        ("output", "margin"),
        ("output", "margin.net"),
        ("output", "price"),
        ("input", "margin"),
    ]
    settings = OperatorSettings.model_validate(
        {
            "result": {"fields": {"margin": {"hidden": True}, "price": {}}},
            "list": {
                "columns": [{"source": s, "path": p} for s, p in rows],
                "filters": [{"source": s, "path": p, "type": "search"} for s, p in rows],
            },
        }
    )
    shown = open_settings(settings)
    assert [row.id for row in shown.list.columns] == ["output.price", "input.margin"]
    assert [row.id for row in shown.list.filters] == ["output.price", "input.margin"]
    assert len(settings.list.columns) == 4 and open_settings(None) is None


def test_a_notification_does_not_tell_it_and_an_automation_still_gets_it() -> None:
    event = {
        "approval_id": "a",
        "reason": "authored",
        "message": "Check the price",
        "content": SECRET,
        "status": "awaiting_approval",
    }
    store = Store("margin")
    told = open_event_payload(store, "run", event, for_people=True)
    assert SECRET not in json.dumps(told) and told["message"] == "Check the price"
    assert open_event_payload(store, "run", event) == event
    own = open_event_payload(store, "run", {**event, "reason": "autonomy"}, for_people=True)
    assert own["message"] == "Approval required"


def _payload(margin) -> dict:
    fields = [
        {"name": name, "label": name, "type": "string", "required": True}
        for name in ("price", "margin")
    ]
    return {
        "review": {
            "fields": fields,
            "editable": ["price", "margin"],
            "values": {"price": "9", "margin": margin},
        }
    }


def _decision(**more) -> ApprovalDecisionInput:
    return ApprovalDecisionInput(approval_id="a", **{"approved": True, **more})


def test_a_decision_keeps_the_hidden_value() -> None:
    decision = _decision(values={"price": "10"})
    hidden = check_decision(Store("margin"), person("operator"), "run", decision)
    values, changes = checked_review_decision(_payload(SECRET), decision, hidden)
    assert values == {"price": "10", "margin": SECRET}
    assert [change["field"] for change in changes] == ["price"]


@pytest.mark.parametrize("value", ["", None, "mine"])
def test_a_decision_may_not_name_a_hidden_field(value) -> None:
    decision = _decision(values={"margin": value})
    with pytest.raises(ServiceError) as refused:
        check_decision(Store("margin"), person("operator"), "run", decision)
    assert refused.value.payload["code"] == "approval_review_field_hidden"
    assert check_decision(Store("margin"), person("admin"), "run", decision) == frozenset()


def test_a_result_of_ones_own_does_not_replace_one_that_is_partly_hidden() -> None:
    decision = _decision(action="override", override_content="mine")
    with pytest.raises(ServiceError) as refused:
        check_decision(Store("margin"), person("operator"), "run", decision)
    assert refused.value.status_code == 403
    assert check_decision(Store(), person("operator"), "run", decision) == frozenset()


def test_an_invalid_hidden_value_is_refused_without_its_name_or_value() -> None:
    hidden = frozenset({"margin"})
    with pytest.raises(ServiceError) as refused:
        checked_review_decision(_payload(None), _decision(), hidden)
    assert "margin" not in json.dumps(refused.value.payload)
    assert "only an administrator" in str(refused.value)
    with pytest.raises(ServiceError) as named:
        checked_review_decision(_payload(None), _decision())
    assert named.value.payload["field"] == "margin"
    rejected, _changes = checked_review_decision(_payload(None), _decision(approved=False), hidden)
    assert rejected["price"] == "9"


def test_the_store_answers_nothing_for_no_runs() -> None:
    from core.infrastructure.db.hidden_result_store import hidden_result_fields

    assert hidden_result_fields(SimpleNamespace(), ["", None, "no id"]) == {}
