"""A step can use every skill output type the API accepts, in the canonical schema.

Skill save, stored rows and the change route are real; only request scope and
reference access are narrow ports.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.management.command_services_skill import SkillCommandService
from core.application.registry.contract_item_validation import (
    ALLOWED_CONTRACT_TYPES,
    validate_contract_items,
)
from core.application.registry.contract_validation import validate_workflow_readiness
from core.application.registry.step_output_contract import resolve_step_output_contract
from core.application.registry.workflow_contract import FIELD_TYPE_ALIASES
from core.application.workflows.workflow_change_authorization import ChangeReferenceAccess
from core.entrypoints.admin import workflows_definition as routes

ACCEPTED_TYPES = sorted(ALLOWED_CONTRACT_TYPES | set(FIELD_TYPE_ALIASES))
INVALID_CONTRACT = "workflow.step_output_contract_invalid"


@pytest.fixture
def authoring(audit_db):
    store, conn, workflow_id, _project_id = audit_db
    suffix = uuid4().hex
    skill_id, agent_id, contract_id = (f"{kind}_{suffix}" for kind in ("skill", "agent", "shape"))
    scope = SimpleNamespace(account_id=str(DEFAULT_ACCOUNT_ID), actor_name="audit")
    store.save_workflow(
        {
            "workflow_id": workflow_id,
            "display_name": workflow_id,
            "enabled": False,
            "settings": {},
            "steps": [],
            "groups": [],
            "for_each": [],
            "account_id": DEFAULT_ACCOUNT_ID,
        }
    )

    def save_skill(outputs: list[dict]) -> None:
        issues = validate_contract_items(
            outputs, path_prefix="outputs", default_required=True, db=store
        )[1]
        assert issues == [], "the API must accept this input"
        SkillCommandService._validate_expected_io(store, skill_id, {"expected_outputs": outputs})
        store.save_skill(
            {
                "skill_id": skill_id,
                "display_name": skill_id,
                "enabled": False,
                "expected_outputs": outputs,
                "account_id": DEFAULT_ACCOUNT_ID,
            }
        )
        store.save_agent(
            {
                "agent_id": agent_id,
                "display_name": agent_id,
                "category": "ai",
                "enabled": False,
                "skills": [skill_id],
                "tools": [],
                "prompts": {"system": "Write."},
                "config": {"max_iterations": 3, "timeout_minutes": 0},
                "account_id": DEFAULT_ACCOUNT_ID,
            }
        )

    router = routes.create_workflow_definition_router(
        get_db=lambda: store,
        get_registry=lambda: SimpleNamespace(),
        get_workflow_validation=validate_workflow_readiness,
        get_step_test_run_validation=lambda *_a: {},
        get_readiness_validation=validate_workflow_readiness,
        resolve_workflow_row=lambda db, key, **_k: db.get_workflow(key),
        assert_workflow_structure_change_allowed=lambda *_a: None,
        assert_workflow_step_test_run_allowed=lambda *_a: None,
        request_scope=lambda _r: scope,
        enforce_workflow_row_scope=lambda _db, _scope, row: row,
        assert_workflow_mutation_allowed=lambda *_a: None,
        validate_context_inject_sources=lambda *_a: None,
        change_reference_access=lambda *_a: ChangeReferenceAccess(
            *(lambda _id: True for _ in range(4))
        ),
        durable_test_run_job_state=lambda *_a: {},
        enqueue_test_run=lambda **_k: 0,
    )
    app = FastAPI()
    app.include_router(router, prefix="/api/workflows")
    client = TestClient(app, raise_server_exceptions=False)

    def change(*operations: dict):
        return client.post(
            f"/api/workflows/{workflow_id}/changes",
            json={
                "expected_revision": store.get_workflow(workflow_id)["revision"],
                "operations": list(operations),
            },
        )

    def add_step():
        return change(
            {
                "op": "create_step",
                "step": {
                    "step_id": "write",
                    "step_kind": "agent",
                    "agent_id": agent_id,
                    "skill_id": skill_id,
                },
            }
        )

    try:
        yield SimpleNamespace(
            store=store,
            conn=conn,
            client=client,
            workflow_id=workflow_id,
            skill_id=skill_id,
            agent_id=agent_id,
            contract_id=contract_id,
            save_skill=save_skill,
            add_step=add_step,
            change=change,
        )
    finally:
        conn.execute("DELETE FROM registry_workflows WHERE workflow_id = %s", (workflow_id,))
        conn.execute("DELETE FROM registry_agents WHERE agent_id = %s", (agent_id,))
        conn.execute("DELETE FROM registry_skills WHERE skill_id = %s", (skill_id,))
        conn.execute("DELETE FROM registry_data_contracts WHERE contract_id = %s", (contract_id,))


def _stored_schema(env) -> dict:
    return env.store.get_skill(env.skill_id)["output_schema"]


def _issue_codes(response) -> list[str]:
    return [issue["code"] for issue in response.json()["detail"]["issues"]]


def test_a_step_is_created_for_every_output_type_the_api_accepts(authoring) -> None:
    authoring.save_skill(
        [
            {"name": f"out_{index}", "type": kind, "description": "Result"}
            for index, kind in enumerate(ACCEPTED_TYPES)
        ]
    )

    response = authoring.add_step()

    assert response.status_code == 200, response.text
    assert INVALID_CONTRACT not in [issue["code"] for issue in response.json()["issues"]]
    outputs = authoring.client.get(f"/api/workflows/{authoring.workflow_id}/steps/write/outputs")
    assert {row["name"] for row in outputs.json()} >= {
        f"out_{index}" for index in range(len(ACCEPTED_TYPES))
    }


def test_a_saved_skill_schema_names_the_same_required_outputs_as_its_rows(authoring) -> None:
    authoring.save_skill([{"name": "verdict", "type": "text"}])
    assert _stored_schema(authoring)["required"] == ["verdict"]

    authoring.store.set_skill_outputs(
        authoring.skill_id, [{"name": "verdict"}, {"name": "note", "required": False}]
    )
    assert _stored_schema(authoring)["required"] == ["verdict"]


def test_a_skill_stored_without_required_outputs_works_unedited(authoring) -> None:
    authoring.save_skill([{"name": "verdict", "type": "text", "description": "Result"}])
    stored = {**_stored_schema(authoring), "required": []}
    assert stored["properties"]["verdict"]["type"] == "text"
    authoring.conn.execute(
        "UPDATE registry_skills SET output_schema = %s WHERE skill_id = %s",
        (json.dumps(stored), authoring.skill_id),
    )

    assert authoring.add_step().status_code == 200
    contract = resolve_step_output_contract(
        authoring.store,
        agent_id=authoring.agent_id,
        skill_id=authoring.skill_id,
        account_id=str(DEFAULT_ACCOUNT_ID),
    )
    assert contract.rows[0]["required"] is True
    assert contract.validate({"verdict": "pass"}) == []


def test_an_invalid_declaration_is_a_clear_400_and_saves_nothing(authoring) -> None:
    authoring.store.save_data_contract(
        {
            "contract_id": authoring.contract_id,
            "display_name": "Broken",
            "kind": "json",
            "schema": {"type": "no-such-type"},
            "enabled": True,
        }
    )
    authoring.save_skill(
        [{"name": "verdict", "type": "json", "contract_id": authoring.contract_id}]
    )

    response = authoring.add_step()

    assert response.status_code == 400, response.text
    assert _issue_codes(response) == [INVALID_CONTRACT]
    issue = response.json()["detail"]["issues"][0]
    assert issue["path"] == "workflow.steps.write"
    assert "'verdict' has an invalid JSON Schema" in issue["message"]
    assert authoring.store.get_workflow(authoring.workflow_id)["steps"] == []


def test_a_saved_step_whose_contract_broke_later_is_reported_and_can_be_removed(authoring) -> None:
    authoring.save_skill([{"name": "verdict", "type": "text"}])
    assert authoring.add_step().status_code == 200
    authoring.conn.execute(
        "UPDATE registry_skills SET output_schema = %s WHERE skill_id = %s",
        (json.dumps({"type": "object", "properties": {"x": {"type": "nope"}}}), authoring.skill_id),
    )

    outputs = authoring.client.get(f"/api/workflows/{authoring.workflow_id}/steps/write/outputs")
    assert outputs.status_code == 400
    assert "'x' has an invalid JSON Schema" in outputs.json()["detail"]
    readiness = validate_workflow_readiness(authoring.store, authoring.workflow_id)
    assert INVALID_CONTRACT in [issue["code"] for issue in readiness["errors"]]

    assert authoring.change({"op": "delete_step", "step_id": "write"}).status_code == 200
