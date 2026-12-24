"""What a step reached over an error edge may read of the step that failed."""

from __future__ import annotations

import pytest

from core.application.orchestration.agent_messages import build_agent_message
from core.application.orchestration.expected_input_sources import resolve_expected_input_source
from core.application.registry.contract_validation_workflow_readiness import (
    validate_workflow_readiness,
)
from core.application.registry.io_resolver import IOResolver
from tests._workflow_definitions import edge, node, stop_step
from tests.unit.test_contract_validation import _WorkflowValidationDB

ERRORS = "message.step.save.errors"
ROUTE = {"error_policy": {"on_error": "route_to_step"}}


def _db(
    source: str = ERRORS,
    *,
    expected: str = "json",
    required: bool = False,
    extra: tuple = (),
    outcome: str = "error",
    entry: bool = False,
    each: bool = False,
) -> _WorkflowValidationDB:
    """start → save, and save leaves by *outcome* to the agent that gets *source*."""
    other = "success" if outcome == "error" else "error"
    scope = {"for_each_id": "cards"} if each else {}
    end = (
        {"kind": "for_each_exit", "for_each_id": "cards", "lane_id": None} if each else node("done")
    )
    agent = {
        "step_id": "correct",
        "step_kind": "agent",
        "agent_id": "writer",
        "skill_id": "correct_a_text",
        **scope,
    }
    if entry:
        agent["boundary_contract"] = {
            "entry": [{"name": "refused", "type": expected, "source": source, "required": True}]
        }
    else:
        agent["input_mapping_jsonb"] = {"refused": source}
    record = {"set_variable": {"assignments": {"state.note": "text"}}}
    first = "cards" if each else "save"
    edges = [
        edge("start", node(first, "for_each" if each else "step")),
        edge("save", node("correct"), outcome),
        edge("save", end, other),
        edge("correct", end),
        *([edge("cards", node("done"), source_kind="for_each")] if each else []),
        *extra,
    ]
    loop = {
        "for_each_id": "cards",
        "over": "state.inputs.cards",
        "item_name": "card",
        "body": {"kind": "sequence", "entry": node("save")},
    }
    workflow = {
        "workflow_id": "wf",
        "enabled": True,
        "settings": {
            "callable": {
                "expected_inputs": [{"name": "cards", "type": "array", "required": True}],
                "trigger_channels": ["api"],
            },
            "execution_graph": {"schema_version": 1, "entry": node("start"), "edges": edges},
        },
        "groups": [],
        "for_each": [loop] if each else [],
        "steps": [
            {"step_id": "start", "step_kind": "set_variable", "override": record, **ROUTE},
            {"step_id": "save", "step_kind": "set_variable", "override": record, **ROUTE, **scope},
            agent,
            stop_step(),
        ],
    }
    wanted = [{"name": "refused", "type": expected, "required": required}]
    return _WorkflowValidationDB(
        workflow,
        skill_inputs={"correct_a_text": wanted},
        agent_inputs={"writer": wanted},
    )


def _problems(db: _WorkflowValidationDB) -> list[str]:
    found = [row["issue_type"] for row in IOResolver(db).validate_step_io("wf", "correct")]
    # The page of the workflow, a draft and MCP all ask this one check.
    ready = validate_workflow_readiness(db, "wf")
    rows = [*ready["errors"], *ready["warnings"]]
    assert found == [row["issue_type"] for row in rows if row.get("input_name") == "refused"]
    return found


@pytest.mark.parametrize("expected", ["json", "array"])
@pytest.mark.parametrize("each", [False, True])
@pytest.mark.parametrize("entry", [False, True])
@pytest.mark.parametrize("required", [False, True])
def test_the_errors_arrive_over_the_error_edge(expected, each, entry, required) -> None:
    assert _problems(_db(expected=expected, each=each, entry=entry, required=required)) == []


@pytest.mark.parametrize(
    ("source", "changed"),
    [
        ("message.step.nobody.errors", {}),
        ("message.step.done.errors", {}),
        ("message.step.start.errors", {}),
        ("message.step.save.error", {}),
        ("message.step.save.errors.first", {}),
        ("message.step.save.artifacts.errors", {}),
        (ERRORS, {"outcome": "success"}),
        (ERRORS, {"expected": "text"}),
        (ERRORS, {"expected": "number"}),
        (ERRORS, {"extra": (edge("start", node("correct"), "error"),)}),
    ],
    ids=[
        "no such step",
        "not before it",
        "succeeded before it",
        "no such field",
        "nothing inside the list",
        "not a result",
        "only after success",
        "takes a text",
        "takes a number",
        "reached another way too",
    ],
)
@pytest.mark.parametrize("each", [False, True])
def test_anything_else_is_still_named(source, changed, each) -> None:
    if each and changed.get("extra"):
        changed = {"extra": (edge("save", node("correct"), "case", case_id="other"),)}
    assert _problems(_db(source, each=each, **changed)) == [
        "step_required_input_unavailable",
        "agent_required_input_unavailable",
    ]
    assert _problems(_db(source, each=each, entry=True, **changed))[0].startswith("expected_input_")


def test_the_run_gives_the_errors_of_the_card_that_failed_last() -> None:
    def message(status: str, errors: list[str], second: int) -> dict:
        return build_agent_message(
            from_agent="save",
            to_agent="orchestrator",
            skill="save",
            status=status,
            correlation_id="c",
            errors=errors,
            published_at=f"2026-01-01T00:00:0{second}Z",
            step_id="save",
        )

    first, second = message("fail", ["one"], 1), message("fail", ["two", "three"], 2)

    def read(*rows: dict) -> tuple[object | None, str]:
        return resolve_expected_input_source({"agent_messages": list(rows)}, ERRORS, "refused")

    assert read(first) == (["one"], "")
    assert read(first, second) == (["two", "three"], "")
    # Why another way is not enough: after a success the list is there, but empty.
    assert read(first, message("pass", [], 3)) == ([], "")
