"""A skill describes the structure of its own JSON and list fields."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.application.orchestration.agents.common_runtime_structured_utils import (
    _prepare_openai_json_schema,
)
from core.application.orchestration.graph import nodes, nodes_contracts
from core.application.orchestration.models import build_phase_result_json_schema
from core.application.registry.contract_item_validation import validate_contract_items
from core.application.registry.contract_validation import validate_skill_readiness
from core.application.registry.registry_manager import RegistryManager
from core.application.registry.skill_io_structures import (
    input_value_problem,
    keep_own_structures,
    own_structure_id,
    public_io_rows,
    resolve_own_structures,
    structure_problem,
)
from core.application.registry.step_output_contract import StepOutputContract, _canonical

INVOICE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["total", "supplier"],
    "properties": {
        "total": {"type": "number"},
        "supplier": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name", "vat"],
            "properties": {
                "name": {"type": "string"},
                "vat": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            },
        },
    },
}


def _unread(contract_id):
    raise AssertionError(f"{contract_id} must not be read")


def test_two_skills_with_the_same_output_name_get_separate_structures():
    row = {"name": "result", "type": "json", "schema": INVOICE}
    first, second = (
        resolve_own_structures(skill_id, "output", [row], _unread)[0]["contract_id"]
        for skill_id in ("invoice", "rates")
    )
    assert first == own_structure_id("invoice", "output", "result")
    assert second == own_structure_id("rates", "output", "result")
    assert first != second


def test_a_structure_replaces_the_contract_the_field_named_before():
    row = {"name": "result", "type": "json", "contract_id": "auto.result.v1", "schema": INVOICE}
    stored = resolve_own_structures("invoice", "output", [row], _unread)[0]
    assert stored["contract_id"] == own_structure_id("invoice", "output", "result")
    assert stored["schema"] == INVOICE


def test_a_renamed_field_takes_its_structure_along():
    old = own_structure_id("invoice", "output", "result")
    read = {old: {"schema_json": INVOICE}}.get
    row = {"name": "document", "type": "json", "contract_id": old}
    stored = resolve_own_structures("invoice", "output", [row], read)[0]
    assert stored["contract_id"] == own_structure_id("invoice", "output", "document")
    assert stored["schema"] == INVOICE


def test_a_copied_row_brings_its_structure_and_a_bare_foreign_id_is_refused():
    foreign = own_structure_id("invoice", "output", "result")
    row = {"name": "result", "type": "json", "contract_id": foreign}
    copied = resolve_own_structures(
        "invoice_copy", "output", [{**row, "contract_schema": INVOICE}], _unread
    )[0]
    assert copied["contract_id"] == own_structure_id("invoice_copy", "output", "result")
    with pytest.raises(ValueError, match="belongs to another skill"):
        resolve_own_structures("invoice_copy", "output", [row], _unread)


def test_a_field_that_stops_being_structured_drops_its_structure():
    row = {
        "name": "result",
        "type": "text",
        "contract_id": own_structure_id("invoice", "output", "result"),
        "contract_schema": INVOICE,
    }
    stored = resolve_own_structures("invoice", "output", [row], _unread)[0]
    assert stored["contract_id"] is None
    assert "schema" not in stored


def test_a_linked_shared_contract_stays_linked():
    row = {
        "name": "items",
        "type": "list",
        "contract_id": "shared.items.v1",
        "contract_schema": {"type": "array", "items": {"type": "string"}},
    }
    assert resolve_own_structures("invoice", "output", [row], _unread) == [row]
    assert public_io_rows([row]) == [row]


def test_what_a_client_reads_can_be_sent_back():
    stored = {
        "name": "result",
        "type": "json",
        "contract_id": own_structure_id("invoice", "output", "result"),
        "contract_schema": INVOICE,
    }
    read = public_io_rows([stored])[0]
    assert read["schema"] == INVOICE
    again = resolve_own_structures("invoice", "output", [read], _unread)[0]
    assert (again["contract_id"], again["schema"]) == (stored["contract_id"], INVOICE)


def test_a_client_that_cannot_send_structures_does_not_erase_them():
    own = own_structure_id("invoice", "output", "result")
    stored = [{"name": "result", "type": "json", "contract_id": own}]
    kept = keep_own_structures(
        [{"name": "result", "type": "object"}, {"name": "note", "type": "text"}], stored
    )
    assert [row.get("contract_id") for row in kept] == [own, None]
    changed = keep_own_structures([{"name": "result", "type": "list"}], stored)
    assert changed[0].get("contract_id") is None


@pytest.mark.parametrize(
    ("field_type", "schema", "problem"),
    [
        ("text", INVOICE, "only JSON and list fields"),
        ("list", INVOICE, "type 'array'"),
        ("json", {"type": "array", "items": {}}, "type 'object'"),
        ("json", ["total"], "must be a JSON Schema object"),
        ("json", {"type": "object", "properties": {"a": {"type": "money"}}}, "not a valid"),
        (
            "json",
            {"type": "object", "properties": {"a": {"$ref": "http://127.0.0.1/x.json"}}},
            "only references inside it",
        ),
        ("json", {"type": "object", "description": "x" * 70_000}, "too large"),
    ],
)
def test_an_unusable_structure_is_named(field_type, schema, problem):
    assert problem in structure_problem(field_type, schema)
    rows, issues = validate_contract_items(
        [{"name": "result", "type": field_type, "schema": schema}],
        path_prefix="skill.expected_outputs",
        default_required=True,
        owner_skill_id="invoice",
    )
    assert rows == []
    assert issues[0]["code"] == "contract.structure_invalid"
    assert issues[0]["path"] == "skill.expected_outputs[0].schema"


def test_a_valid_structure_needs_no_stored_contract():
    class Db:
        get_data_contract = staticmethod(_unread)

    rows, issues = validate_contract_items(
        [{"name": "result", "type": "json", "schema": INVOICE, "contract_id": "gone"}],
        path_prefix="skill.expected_outputs",
        default_required=True,
        db=Db(),
        owner_skill_id="invoice",
    )
    assert issues == []
    assert rows[0]["schema"] == INVOICE


def test_another_skills_structure_cannot_be_linked_by_id():
    _rows, issues = validate_contract_items(
        [{"name": "r", "type": "json", "contract_id": own_structure_id("x", "output", "r")}],
        path_prefix="skill.expected_outputs",
        default_required=True,
        owner_skill_id="invoice",
    )
    assert issues[0]["code"] == "contract.structure_private"


@pytest.mark.parametrize(
    ("contract_id", "warned"),
    [("", True), ("auto.result.v1", True), ("skill_io:invoice:output:result", False)],
)
def test_readiness_warns_about_an_output_without_a_structure(contract_id, warned):
    class Db:
        def get_skill(self, _skill_id):
            return {
                "skill_id": "invoice",
                "_inputs": [{"name": "document", "type": "text"}],
                "_outputs": [{"name": "result", "type": "json", "contract_id": contract_id}],
            }

        def get_data_contract(self, _contract_id):
            return {"kind": "json"}

    result = validate_skill_readiness(Db(), "invoice")
    assert result["valid"] is True
    codes = [row["code"] for row in result["warnings"]]
    assert ("skill.output_data_contract_missing" in codes) is warned


def _contract(schema):
    row = {"name": "result", "type": "object", "required": True, "contract_schema": schema}
    return StepOutputContract(_canonical([row]))


@pytest.mark.parametrize(
    ("value", "error"),
    [
        ({"total": 1, "supplier": {"name": "A", "vat": None}}, None),
        ({"supplier": {"name": "A", "vat": None}}, "'result': missing total"),
        ({"total": 1, "supplier": {"name": "A"}}, "'result' at 'supplier': missing vat"),
        ({"total": "secret", "supplier": {"name": "A", "vat": None}}, "'result' at 'total'"),
        ("{ broken", "'result'"),
    ],
)
def test_a_wrong_answer_names_the_field_and_never_the_value(value, error):
    errors = _contract(INVOICE).validate({"result": value})
    assert errors == ([f"Invalid type or value for output {error}"] if error else [])


def test_openai_schema_keeps_fields_named_like_schema_keywords():
    names = ("required", "properties", "type")
    schema = {
        "type": "object",
        "required": list(names),
        "properties": {name: {"type": "string"} for name in names},
    }
    prepared = _prepare_openai_json_schema(schema)
    assert prepared["properties"] == schema["properties"]
    assert prepared["required"] == list(names)
    assert prepared["additionalProperties"] is False


def test_the_model_is_asked_for_the_fields_in_the_authors_order():
    """The database returns an object's keys in its own order, at every depth."""
    line = {"type": "object", "required": ["name", "id"], "properties": {"id": {}, "name": {}}}
    stored = {
        "type": "object",
        "required": ["reason", "lines", "ok"],
        "properties": {"ok": {}, "lines": {"type": "array", "items": line}, "reason": {}},
    }
    row = {"name": "result", "type": "json", "contract_schema": stored}
    asked = build_phase_result_json_schema([row])["properties"]["artifacts"]["properties"]["result"]
    assert list(asked["properties"]) == ["reason", "lines", "ok"]
    assert list(asked["properties"]["lines"]["items"]["properties"]) == ["name", "id"]


@pytest.mark.parametrize(
    ("value", "problem"),
    [
        ({"total": 1, "supplier": {"name": "ACME", "vat": None}}, ""),
        # The sender knows nothing of this skill: more keys, or no key for "no value".
        ({"total": 1, "currency": "EUR", "supplier": {"name": "ACME", "id": 7}}, ""),
        ('{"total": 1, "supplier": {"name": "ACME"}}', ""),
        ({"supplier": {"name": "ACME"}}, "Invalid input 'order': missing total"),
        (
            {"total": 1, "supplier": {"vat": "SECRET"}},
            "Invalid input 'order' at 'supplier': missing name",
        ),
        ({"total": "SECRET", "supplier": {"name": "A"}}, "Invalid input 'order' at 'total'"),
        ([{"total": 1}], "Invalid input 'order'"),
        ('{"total": 1', "Invalid input 'order': it is not valid JSON"),
    ],
)
def test_a_received_value_is_held_to_the_input_structure(value, problem):
    assert input_value_problem("order", INVOICE, value) == problem


def test_every_item_of_a_received_list_is_checked():
    schema = {"type": "array", "items": INVOICE}
    good = {"total": 1, "supplier": {"name": "ACME"}}
    assert input_value_problem("orders", schema, [good, good]) == ""
    assert input_value_problem("orders", schema, [good, {**good, "total": None}]) == (
        "Invalid input 'orders' at '[1].total'"
    )


OWN_INPUT = own_structure_id("invoice", "input", "order")


@pytest.fixture
def check_inputs(monkeypatch):
    """Run the check the graph runs before the agent, for one input ``order``."""
    contracts = {OWN_INPUT: {"schema_json": INVOICE}, "shared.v1": {"schema_json": INVOICE}}
    manager = SimpleNamespace(db_store=SimpleNamespace(get_data_contract=contracts.get))
    monkeypatch.setattr(RegistryManager, "instance", lambda: manager)

    def check(state, *, contract_id=OWN_INPUT, required=True):
        prop = {"type": "json", "contract_id": contract_id}
        schema = {
            "type": "object",
            "properties": {"order": prop},
            "required": ["order"] if required else [],
        }
        monkeypatch.setattr(nodes, "_load_skill_schema", lambda _skill, _kind: (schema, None))
        monkeypatch.setattr(nodes_contracts, "_load_skill_schema", nodes._load_skill_schema)
        return nodes._validate_skill_input_contract(state, "invoice")

    return check


def test_the_step_input_is_checked_before_the_model_runs(check_inputs):
    good = {"total": 1, "supplier": {"name": "ACME"}}
    assert check_inputs({"materialized_inputs": {"order": good}}) == []
    assert check_inputs({"materialized_inputs": {"order": {"total": 1}}}) == [
        "Invalid input 'order': missing supplier"
    ]
    assert check_inputs({"materialized_inputs": {}}) == ["Missing required input 'order'"]


def test_an_optional_input_is_checked_only_when_the_step_supplies_it(check_inputs):
    older = {"agent_messages": [{"artifacts": {"order": {"unrelated": True}}}]}
    assert check_inputs(older, required=False) == []
    supplied = {**older, "materialized_inputs": {"order": {"total": 1}}}
    assert check_inputs(supplied, required=False) == ["Invalid input 'order': missing supplier"]


def test_a_shared_contract_only_documents_an_input(check_inputs):
    """Installed workflows carry links that nothing ever checked; they keep running."""
    state = {"materialized_inputs": {"order": {"anything": 1}}}
    assert check_inputs(state, contract_id="shared.v1") == []


def test_an_input_whose_structure_cannot_be_read_does_not_reach_the_model(check_inputs):
    state = {"materialized_inputs": {"order": {"total": 1}}}
    gone = own_structure_id("invoice", "input", "gone")
    assert check_inputs(state, contract_id=gone) == [
        "The structure of input 'order' is unavailable"
    ]
