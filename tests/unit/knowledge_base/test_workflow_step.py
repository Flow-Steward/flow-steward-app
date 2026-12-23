"""The ``knowledge_base`` step in a run: its values, its settings and its failures."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.extensions.artifact_storage import create_storage_adapter
from core.application.knowledge_base import postgres, semantic
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.sync import source_hash
from core.application.knowledge_base.types import create_type
from core.application.knowledge_base.workflow_access import change_workflow_access
from core.application.orchestration import knowledge_base_step_runtime as runtime
from core.application.workflows.workflow_knowledge_step import (
    validate_knowledge_base_config,
    without_bases,
)
from core.application.workflows.workflow_secret_default_service import (
    normalize_disabled_workflow_validation,
)
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, PROJECT, World, person

ADMIN = person("anna")
BASE = "11111111-1111-1111-1111-111111111111"
JOB = {"id": "job-1", "account_id": ACCOUNT, "project_id": PROJECT, "selected_workflow": "nightly"}
#: Rows as a Tabular Feed step hands them over: every cell may be text.
ROWS = [
    {
        "SKU": "P-1",
        "Name": "Gate Enamel",
        "Use": "For metal.",
        "Price EUR": "19.50",
        "Tags": "a, b",
    },
    {"SKU": "P-2", "Name": "Floor Oil", "Use": "For wood.", "Price EUR": " ", "Tags": None},
]
COLUMNS = {
    "card_key": "SKU",
    "title": "Name",
    "description": "Use",
    "tags": "Tags",
    "fields": {"price": "Price EUR"},
}


@pytest.fixture
def world(monkeypatch) -> World:
    world = World()
    job = dict(JOB, meta={})
    store = SimpleNamespace(get_job=lambda job_id: job if job_id == "job-1" else None)
    monkeypatch.setattr(runtime, "_store", lambda: store)
    monkeypatch.setattr(postgres, "postgres_session", lambda _store: world.session)
    off = SimpleNamespace(query=lambda _account, _text: QueryVector(SemanticState.OFF))
    monkeypatch.setattr(semantic, "SemanticIndex", lambda _store: off)
    world.job = job
    return world


@pytest.fixture
def base(world: World) -> str:
    values = {"name": "Paints", "audience": "all_employees"}
    base_id = create_base(world.session, ADMIN, values)["id"]
    fields = [{"key": "price", "label": "Price", "kind": "number"}]
    create_type(world.session, ADMIN, base_id, {"name": "Paint", "fields": fields})
    change_workflow_access(world.session, ADMIN, base_id, read=True, update=True)
    return base_id


def _step(base: str, action: str, _: dict | None = None, **config) -> dict:
    return runtime.execute_knowledge_base_step(
        {"action": action, "base_ids": [base], "result_target": "state.done", **config},
        {
            "job_id": "job-1",
            "rows": {"rows": ROWS},
            "question": "Gate Enamel",
            **(_ or {}),
        },
        step_id="save",
        step_execution_id="exec-1",
    )


def test_rows_of_a_table_become_cards_without_a_model(world: World, base: str) -> None:
    rows = {"cards": "state.rows.rows", "card": COLUMNS, "entity_type": "Paint"}
    saved = _step(base, "save_draft", **rows)
    assert saved["ok"], saved
    done = runtime.execute_knowledge_base_step(
        {
            "action": "publish",
            "base_ids": [base],
            "draft": "state.saved",
            "result_target": "state.d",
        },
        {"job_id": "job-1", "saved": saved["result"]},
        step_id="publish",
        step_execution_id="exec-2",
    )
    assert runtime.step_summary(done) == "Published: 2 new, 0 changed, 0 unchanged"
    listed = _step(base, "list", sort="title")["result"]["cards"]
    by_key = {card["card_key"]: card for card in listed}
    assert by_key["P-1"]["fields"]["price"] == 19.5
    # An empty cell is no value, neither zero nor text.
    assert "price" not in by_key["P-2"]["fields"]
    read = _step(base, "get", card_key="P-1")["result"]
    assert (read["title"], read["tags"]) == ("Gate Enamel", ["a", "b"])


@pytest.fixture
def price_list(monkeypatch) -> dict:
    """A file the run got as its input."""
    plane = ArtifactDatasetPlane(storage=create_storage_adapter({"backend": "memory"}))
    monkeypatch.setattr(runtime, "plane_from_state_or_env", lambda _state: plane)
    owner = {"account_id": ACCOUNT, "project_id": PROJECT}
    stored, _meta = plane.create_artifact(
        owner_scope=owner,
        run_id="job-1",
        step_id="",
        filename="prices.csv",
        content_type="text/csv",
        body=b"SKU,Name\n",
    )
    return {"plane": plane, "artifact_id": stored.artifact_id, "owner": owner}


ORIGINAL = {
    "cards": "state.rows.rows",
    "card": COLUMNS,
    "entity_type": "Paint",
    "original": {"file": "state.file", "first_row": 2, "sheet": "March"},
}


def test_a_step_keeps_the_file_of_the_run_and_the_row_of_every_card(
    world: World, base: str, price_list: dict
) -> None:
    file = {"file": {"artifact_id": price_list["artifact_id"]}}
    for _again in range(2):
        saved = _step(base, "save_draft", **ORIGINAL, _=file)
        assert saved["ok"], saved
    [version] = world.storage.t["files"]
    assert (version["name"], version["arrived_via"], version["job_id"]) == (
        "prices.csv",
        "workflow",
        "job-1",
    )
    sources = sorted(
        (row["card_key"], row["content_jsonb"]["sources"][0]["row"])
        for row in world.storage.draft_cards(saved["result"]["draft_id"])
    )
    assert sources == [("P-1", 2), ("P-2", 3)]


def test_a_file_from_a_folder_has_its_own_name_and_its_cards_their_page(
    world: World, base: str, price_list: dict
) -> None:
    """A folder hands over bytes without a name. The name is what makes the next version."""
    for body in (b"%PDF-1.4 one", b"%PDF-1.4 two"):
        stored, _meta = price_list["plane"].create_artifact(
            owner_scope=price_list["owner"],
            run_id="job-1",
            step_id="",
            filename="fetched-file",
            content_type="application/octet-stream",
            body=body,
        )
        rows = [{"SKU": "P-1", "Name": "Gate Enamel", "Use": "For metal.", "Page": 3}]
        saved = _step(
            base,
            "save_draft",
            cards="state.found",
            card={"card_key": "SKU", "title": "Name", "description": "Use"},
            original={"file": "state.file", "name": "in/{{ state.path }}", "page": "Page"},
            _={"found": rows, "file": f"artifact:{stored.artifact_id}", "path": "catalogue.pdf"},
        )
        assert saved["ok"], saved
    assert [(f["name"], f["content_type"], f["version"]) for f in world.storage.t["files"]] == [
        ("catalogue.pdf", "application/pdf", 1),
        ("catalogue.pdf", "application/pdf", 2),
    ]
    [row] = world.storage.draft_cards(saved["result"]["draft_id"])
    assert row["content_jsonb"]["sources"][0]["page"] == 3


def test_an_office_file_from_a_folder_has_its_type(
    world: World, base: str, price_list: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A container has no system list of types, so the platform knows these itself."""
    monkeypatch.setattr("mimetypes.guess_type", lambda _name: (None, None))
    stored, _meta = price_list["plane"].create_artifact(
        owner_scope=price_list["owner"],
        run_id="job-1",
        step_id="",
        filename="fetched-file",
        content_type="application/octet-stream",
        body=b"PK one",
    )
    original = {**ORIGINAL["original"], "name": "prices.xlsx"}
    file = {"file": f"artifact:{stored.artifact_id}"}
    assert _step(base, "save_draft", **{**ORIGINAL, "original": original}, _=file)["ok"]
    [kept] = world.storage.t["files"]
    assert kept["content_type"].endswith("spreadsheetml.sheet")


def test_a_test_run_stores_no_file(world: World, base: str, price_list: dict) -> None:
    world.job["meta"] = {"workflow_test_run": True}
    file = {"file": price_list["artifact_id"]}
    assert _step(base, "save_draft", **ORIGINAL, _=file)["ok"]
    assert (world.storage.t["files"], world.storage.t["drafts"]) == ([], {})


def test_a_run_keeps_only_files_of_its_own_project(
    world: World, base: str, price_list: dict
) -> None:
    world.job["project_id"] = "20000000-0000-0000-0000-0000000000ff"
    file = {"file": price_list["artifact_id"]}
    failed = _step(base, "save_draft", **ORIGINAL, _=file)
    assert failed["errors"][0]["details"][0]["path"] == "original.file"
    assert world.storage.t["files"] == []


def test_values_come_from_the_run(world: World, base: str) -> None:
    rows = {"cards": "state.rows.rows", "card": COLUMNS, "entity_type": "Paint"}
    _step(base, "save_draft", **rows)
    assert _step(base, "search", query="state.question")["result"]["results"] == []
    missing = _step(base, "search", query="state.nothing")
    assert missing["errors"][0]["code"] == "state_reference_missing"
    text = _step(base, "save_draft", cards="state.question")
    assert text["errors"][0]["code"] == "rows_not_array"


def test_a_comparison_of_another_form_is_named_and_not_a_crash(world: World, base: str) -> None:
    for wrong in ({"to_write": [{"name": "Enamel"}]}, {"to_write": ["Enamel"]}, {}, "text"):
        failed = _step(
            base,
            "save_draft",
            comparison="state.c",
            card=COLUMNS,
            entity_type="Paint",
            _={"c": wrong},
        )
        assert failed["errors"][0]["code"] == "knowledge_step_invalid", failed


def test_a_card_names_the_row_of_the_sheet_when_empty_rows_were_left_out(
    world: World, base: str, price_list: dict
) -> None:
    rows = [{**row, "_row": number} for row, number in zip(ROWS, (2, 9), strict=True)]
    saved = _step(
        base,
        "save_draft",
        **{**ORIGINAL, "cards": "state.numbered"},
        _={"file": {"artifact_id": price_list["artifact_id"]}, "numbered": rows},
    )
    places = {
        row["card_key"]: row["content_jsonb"]["sources"][0]["row"]
        for row in world.storage.draft_cards(saved["result"]["draft_id"])
    }
    assert places == {"P-1": 2, "P-2": 9}
    # A row that only moved is the same record.
    assert source_hash(rows[0]) == source_hash({**rows[0], "_row": 7}) == source_hash(ROWS[0])


def test_a_failure_names_its_reason(world: World, base: str) -> None:
    wrong = [{**ROWS[0], "Price EUR": "cheap"}]
    failed = runtime.execute_knowledge_base_step(
        {
            "action": "save_draft",
            "base_ids": [base],
            "cards": "state.rows",
            "card": COLUMNS,
            "entity_type": "Paint",
            "result_target": "state.saved",
        },
        {"job_id": "job-1", "rows": wrong},
        step_id="save",
        step_execution_id="exec-1",
    )
    assert failed["errors"][0]["code"] == "knowledge_card_invalid"
    assert "price" in str(failed["errors"][0]["details"])
    change_workflow_access(world.session, ADMIN, base, read=False, update=False)
    refused = _step(base, "list")
    assert refused["errors"][0]["code"] == "knowledge_workflow_read_off"


def test_the_record_of_the_run_decides_and_not_its_state(world: World, base: str) -> None:
    world.job["account_id"] = "00000000-0000-0000-0000-0000000000ff"
    assert _step(base, "list")["errors"][0]["code"] == "knowledge_base_not_found"
    unknown = runtime.execute_knowledge_base_step(
        {"action": "list", "base_ids": [base], "result_target": "state.x"},
        {"job_id": "job-2", "account_id": ACCOUNT},
        step_id="ask",
        step_execution_id="exec-1",
    )
    assert unknown["errors"][0]["code"] == "knowledge_run_unknown"


def test_a_test_run_is_known_by_its_record(world: World, base: str) -> None:
    world.job["meta"] = {"workflow_test_run": True}
    rows = {"cards": "state.rows.rows", "card": COLUMNS, "entity_type": "Paint"}
    saved = _step(base, "save_draft", **rows)
    assert saved["result"]["test_run"] is True
    assert runtime.step_summary(saved).startswith("Would save a draft: 2 new")
    assert world.storage.t["drafts"] == {}


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"action": "delete"}, "action"),
        ({"base_ids": ["state.base"]}, "base_ids"),
        ({"base_ids": BASE}, "base_ids"),
        ({"base_ids": [BASE, BASE.replace("1", "2")]}, "base_ids"),
        ({"result_target": ""}, "result_target"),
        ({"limit": 5000}, "limit"),
        ({"action": "search"}, "query"),
        ({"action": "get"}, "card_id"),
        ({"action": "get", "card_id": "a", "card_key": "b"}, "card_id"),
        ({"action": "save_draft"}, "cards"),
        ({"action": "save_draft", "cards": "state.a", "card": {"price": "x"}}, "card.price"),
        ({"action": "publish"}, "draft"),
    ],
)
def test_wrong_settings_are_named(change: dict, field: str) -> None:
    good = {"action": "list", "base_ids": [BASE], "result_target": "state.cards"}
    assert validate_knowledge_base_config(good, path_prefix="s") == []
    issues = validate_knowledge_base_config({**good, **change}, path_prefix="s")
    assert [issue["path"] for issue in issues] == [f"s.{field}"]


def test_a_file_carries_no_base() -> None:
    config = {"knowledge_base": {"action": "search", "base_ids": [BASE], "query": "state.q"}}
    batch = {"batch": {"steps": [{"step_id": "a", "override": config}]}}
    for override in (config, batch):
        assert BASE not in str(without_bases(override))
        assert BASE in str(override)
    assert without_bases(config)["knowledge_base"]["query"] == "state.q"


@pytest.mark.parametrize("name", ["missing", "not_allowed"])
def test_a_draft_may_wait_for_its_base_and_an_enabled_workflow_may_not(name):
    problem = {"code": f"workflow.step_knowledge_base_{name}", "message": "Not yet"}
    found = {"valid": False, "errors": [problem], "warnings": []}

    saved = normalize_disabled_workflow_validation(found, final_enabled=False)
    enabled = normalize_disabled_workflow_validation(found, final_enabled=True)

    assert (saved["valid"], saved["errors"]) == (True, [])
    assert enabled["errors"] == [problem]
