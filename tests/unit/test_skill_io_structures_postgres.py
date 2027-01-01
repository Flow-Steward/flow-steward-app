"""Structures of skill fields against the canonical schema: saved, separate, restored, removed."""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.management import SkillCommandService
from core.application.management.scope import normalize_scope
from core.application.orchestration.graph.nodes import _validate_skill_input_contract
from core.application.registry.registry_manager import RegistryManager
from core.application.registry.skill_io_structures import own_structure_id
from core.application.registry.step_output_contract import resolve_step_output_contract


def _schema(*fields: str) -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": list(fields),
        "properties": {name: {"type": "string"} for name in fields},
    }


def _result(schema=None, **extra) -> dict:
    row = {"name": "result", "type": "json", "required": True, **extra}
    return {**row, "schema": schema} if schema else row


@pytest.fixture
def skills(audit_db):
    store, conn, _workflow_id, _project_id = audit_db
    suffix = uuid4().hex
    ids = (f"invoice_{suffix}", f"rates_{suffix}")
    for skill_id in ids:
        store.save_skill(
            {
                "skill_id": skill_id,
                "display_name": skill_id,
                "enabled": True,
                "instructions": ["Extract."],
                "expected_inputs": [{"name": "document", "type": "text"}],
                "expected_outputs": [_result()],
                "account_id": DEFAULT_ACCOUNT_ID,
            }
        )
    service = SkillCommandService(get_db=lambda: store, reload_registry=lambda: None)
    scope = normalize_scope(account_id=DEFAULT_ACCOUNT_ID, actor_id="admin")
    try:
        yield store, service, scope, ids
    finally:
        conn.execute("DELETE FROM registry_skills WHERE skill_id LIKE %s", (f"%{suffix}%",))
        conn.execute(
            "DELETE FROM registry_data_contracts WHERE contract_id LIKE %s", (f"%{suffix}%",)
        )


def _stored(store, skill_id: str, name: str = "result") -> dict | None:
    row = store.get_data_contract(own_structure_id(skill_id, "output", name))
    return row and row["schema_json"]


def test_same_named_outputs_keep_their_own_structures_through_the_projection(skills) -> None:
    store, service, scope, (invoice, rates) = skills
    service.set_skill_contract_items(invoice, "outputs", [_result(_schema("total"))], scope=scope)
    saved = service.set_skill_contract_items(
        rates, "outputs", [_result(_schema("plan", "price"))], scope=scope
    )
    assert saved[0]["schema"] == _schema("plan", "price")
    # The projection ran on both saves and must not relink either row.
    assert service.get_skill_contract_items(invoice, "outputs", scope=scope)[0]["schema"] == (
        _schema("total")
    )
    contracts = {
        skill_id: resolve_step_output_contract(
            store, agent_id="", skill_id=skill_id, account_id=DEFAULT_ACCOUNT_ID
        )
        for skill_id in (invoice, rates)
    }
    assert contracts[invoice].validate({"result": {"total": "10"}}) == []
    assert contracts[rates].validate({"result": {"total": "10"}}) != []
    field = store.get_field("result")
    assert not str(field["data_contract_id"] or "").startswith("skill_io:")


def test_a_client_reads_the_fields_in_the_order_they_were_described(skills) -> None:
    _store, service, scope, (invoice, _rates) = skills
    names = ["status", "invoice_no", "id"]
    rows = service.set_skill_contract_items(
        invoice, "outputs", [_result(_schema(*names))], scope=scope
    )
    assert list(rows[0]["schema"]["properties"]) == names


def test_a_saved_input_structure_stops_a_step_whose_input_does_not_fit(skills, monkeypatch) -> None:
    store, service, scope, (invoice, _rates) = skills
    row = {"name": "order", "type": "json", "required": True, "schema": _schema("total")}
    saved = service.set_skill_contract_items(invoice, "inputs", [row], scope=scope)
    assert saved[0]["schema"] == _schema("total")
    manager = SimpleNamespace(
        db_store=store, skills=SimpleNamespace(get_skill=lambda _skill_id: None)
    )
    monkeypatch.setattr(RegistryManager, "instance", lambda: manager)

    def check(order: dict) -> list[str]:
        return _validate_skill_input_contract({"materialized_inputs": {"order": order}}, invoice)

    assert check({"total": "10", "note": "extra"}) == []
    assert check({"sum": "10"}) == ["Invalid input 'order': missing total"]


def test_renaming_and_removing_a_field_moves_and_removes_its_structure(skills) -> None:
    store, service, scope, (invoice, _rates) = skills
    rows = service.set_skill_contract_items(
        invoice, "outputs", [_result(_schema("total"))], scope=scope
    )
    renamed = {**rows[0], "name": "document"}
    renamed.pop("schema")
    service.set_skill_contract_items(invoice, "outputs", [renamed], scope=scope)
    assert _stored(store, invoice, "document") == _schema("total")
    assert _stored(store, invoice) is None

    service.set_skill_contract_items(
        invoice, "outputs", [{"name": "document", "type": "text"}], scope=scope
    )
    assert _stored(store, invoice, "document") is None


def test_a_clone_owns_a_copy(skills) -> None:
    store, service, scope, (invoice, _rates) = skills
    service.set_skill_contract_items(invoice, "outputs", [_result(_schema("total"))], scope=scope)
    clone = service.clone_skill(invoice, scope=scope).skill_id
    service.set_skill_contract_items(clone, "outputs", [_result(_schema("other"))], scope=scope)
    assert _stored(store, invoice) == _schema("total")
    assert _stored(store, clone) == _schema("other")


def test_restoring_a_revision_restores_its_structure(skills) -> None:
    store, service, scope, (invoice, _rates) = skills
    service.set_skill_contract_items(invoice, "outputs", [_result(_schema("total"))], scope=scope)
    entry = store.get_entity_history(entity_type="skill", entity_id=invoice, limit=1)[0]
    service.set_skill_contract_items(invoice, "outputs", [_result(_schema("changed"))], scope=scope)
    service.restore_skill_revision(invoice, entry["id"], scope=scope)
    assert _stored(store, invoice) == _schema("total")


def test_editing_other_fields_keeps_the_structure(skills) -> None:
    store, service, scope, (invoice, _rates) = skills
    service.set_skill_contract_items(invoice, "outputs", [_result(_schema("total"))], scope=scope)
    service.patch_skill(invoice, {"description": "Reads invoices."}, scope=scope)
    service.toggle_skill(invoice, scope=scope)
    assert _stored(store, invoice) == _schema("total")
    assert service.get_skill(invoice, scope=scope)["expected_outputs"][0]["schema"] == (
        _schema("total")
    )


def test_a_shared_structure_reports_every_place_that_uses_it(skills) -> None:
    store, service, scope, ids = skills
    shared = f"shared_{ids[0]}"
    store.save_data_contract(
        {"contract_id": shared, "display_name": "Shared", "schema": _schema("total")}
    )
    assert shared not in store.list_contract_uses()
    for skill_id in ids:
        service.set_skill_contract_items(
            skill_id, "outputs", [_result(contract_id=shared)], scope=scope
        )
    assert store.list_contract_uses()[shared] == [
        {
            "entity_type": "skill",
            "entity_id": skill_id,
            "display_name": skill_id,
            "direction": "output",
            "field": "result",
        }
        for skill_id in ids
    ]


def test_a_callable_workflow_counts_as_a_use(audit_db) -> None:
    store, conn, workflow_id, _project_id = audit_db
    shared = f"shared_{uuid4().hex}"
    conn.execute(
        """INSERT INTO registry_workflows (workflow_key, display_name, settings)
           VALUES (%s, 'Find contact', %s::jsonb)""",
        (
            workflow_id,
            json.dumps(
                {"callable": {"expected_outputs": [{"name": "person", "contract_id": shared}]}}
            ),
        ),
    )
    (use,) = store.list_contract_uses()[shared]
    assert (use["entity_type"], use["entity_id"]) == ("workflow", workflow_id)
    assert (use["direction"], use["field"]) == ("output", "person")


def test_an_earlier_version_of_a_shared_structure_can_be_restored(skills) -> None:
    store, _service, _scope, ids = skills
    shared = f"shared_{ids[0]}"
    base = {"contract_id": shared, "display_name": "Shared", "kind": "json"}
    store.save_data_contract({**base, "schema": _schema("total")})
    store.save_data_contract({**base, "schema": _schema("price")})
    first = store.get_entity_history(entity_type="data_contract", entity_id=shared)[-1]
    store.restore_entity_revision("data_contract", shared, entry_id=str(first["id"]))
    assert store.get_data_contract(shared)["schema_json"] == _schema("total")
