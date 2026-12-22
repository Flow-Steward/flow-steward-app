"""An assistant checks, tries and saves a dataset query; it never approves one."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp import Client

from core.application.datasets import saved_query_service
from core.application.management.scope import normalize_scope
from core.application.workflows.authoring.catalog import WorkflowAuthoringCatalog
from core.entrypoints.admin import datasets as datasets_routes
from core.entrypoints.mcp import server_dataset_query_tools as tools
from core.entrypoints.mcp import server_maintenance
from core.entrypoints.mcp.server import mcp
from core.entrypoints.mcp.server_api_client import MCP_TOOL_ROUTES, AppApiError
from tests.unit.test_workflow_authoring_catalog import SCOPE, CatalogDB

SQL = "SELECT country, count(*) AS arrivals FROM bookings WHERE day > :day GROUP BY country"
PARAMETERS = {"type": "object", "properties": {"day": {"type": "string"}}}
UNSAVED = {"dataset_id": "tourism", "sql": SQL, "parameters": PARAMETERS}
EXPLANATION = {"measure": "Every tourist once per arrival", "time_zone": "Europe/Vilnius"}


class _DB(CatalogDB):
    """The registry behind the real routes."""

    def __init__(self) -> None:
        super().__init__()
        self.datasets["tourism"] = {
            "dataset_id": "tourism",
            "account_id": SCOPE["account_id"],
            "display_name": "Tourism",
            "enabled": True,
            "metadata_jsonb": {},
            "resource_scope_jsonb": {"resources": [{"resource_id": "bookings"}]},
        }
        self.queries: dict[str, dict[str, Any]] = {}

    def get_dataset_query_template(self, query_id: str, include_trashed: bool = False):
        return self.queries.get(query_id)

    def get_dataset_query_version(self, query_id: str, version: int):
        """An older version than the row's: it read something else."""
        return {
            "query_language": "sql",
            "query_definition_jsonb": {"sql": f"SELECT {version}"},
            "params_schema_jsonb": {"properties": {f"day_v{version}": {}}},
            "output_schema_jsonb": {"properties": {"country": {}}},
            "explanation_jsonb": EXPLANATION | {"control_figure": "May: 214"},
        }

    def list_dataset_query_templates(self, dataset_id: str | None = None):
        return list(self.queries.values())

    def save_dataset_query_template(self, payload, author, *, approved_by, origin):
        previous = self.queries.get(payload["query_template_id"]) or {}
        row = {
            **payload,
            "explanation_jsonb": payload.get("explanation") or {},
            "version": int(previous.get("version") or 0) + 1,
            "approved_at": "now" if approved_by else None,
            "approved_version": previous.get("approved_version"),
        }
        self.queries[payload["query_template_id"]] = row
        return row


@pytest.fixture
def db(monkeypatch) -> _DB:
    """The tools talk to the real routes as an administrator's token does."""
    store = _DB()
    app = FastAPI()
    app.include_router(datasets_routes.router)
    monkeypatch.setattr(datasets_routes, "_get_db", lambda: store)
    monkeypatch.setattr(
        datasets_routes,
        "_request_scope",
        lambda _request: normalize_scope(
            account_id=SCOPE["account_id"],
            actor_id="assistant",
            principal_type="admin",
            auth_source="pat",
            token_scopes=frozenset({"admin:all"}),
        ),
    )
    http = TestClient(app)

    class App:
        def request(self, method: str, path: str, *, bearer: str, json_body: Any, **_kw: Any):
            assert bearer == "caller-token"
            answer = http.request(method, path, json=json_body)
            if answer.status_code >= 400:
                raise AppApiError(answer.status_code, answer.json())
            return answer.json()

    monkeypatch.setattr(tools, "AppApiClient", App)
    monkeypatch.setattr(tools, "current_caller_bearer", lambda: "caller-token")
    monkeypatch.setattr(
        server_maintenance.AppApiClient,
        "request_async",
        AsyncMock(return_value={"status": "disabled"}),
    )
    monkeypatch.setattr(
        "mcp.server.auth.middleware.auth_context.get_access_token",
        lambda: SimpleNamespace(scopes=["admin:all"], token="caller-token"),
    )
    return store


@pytest.fixture
def database(monkeypatch) -> dict[str, Any]:
    box: dict[str, Any] = {
        "answer": {
            "ok": True,
            "result": {
                "rows": [{"country": "Italy", "arrivals": 2}],
                "row_count": 1,
                "truncated": False,
                "output_schema": {"properties": {"country": {}, "arrivals": {}}},
            },
            "errors": [],
        }
    }

    def run(_db, query, action_id, **values):
        box.update(query=query, action=action_id, **values)
        return box["answer"]

    monkeypatch.setattr(saved_query_service, "run_saved_query_action", run)
    return box


def _call(name: str, **arguments: Any) -> Any:
    async def call():
        async with Client(mcp) as client:
            return await client.call_tool(name, arguments)

    result = asyncio.run(call())
    text = result.content[0].text
    answer = json.loads(text[text.index("{") :])
    return answer["error"] if result.is_error else answer["data"]


def test_preview_hides_rows_by_default(db, database) -> None:
    answer = _call("dataset_query_preview", **UNSAVED, values={"day": "x"})

    assert "Italy" not in json.dumps(answer)
    assert "result" in answer, answer
    result = answer["result"]
    assert result["rows_hidden"] is True
    assert result["returned_rows"] == result["total_rows"] == 1
    assert set(result["output_schema"]["properties"]) == {"country", "arrivals"}
    assert result["duration_ms"] >= 0
    assert database["params"] == {"day": "x"}

    db.datasets["tourism"]["metadata_jsonb"]["assistant_sample_rows"] = True
    shown = _call("dataset_query_preview", **UNSAVED)
    assert shown["result"]["rows"] == [{"country": "Italy", "arrivals": 2}]


def test_an_unavailable_database_is_not_an_empty_answer(db, database) -> None:
    database["answer"] = {
        "ok": False,
        "result": {},
        "errors": [{"code": "connection_failed", "message": "The database is unavailable"}],
    }

    answer = _call("dataset_query_preview", **UNSAVED)

    assert answer["ok"] is False
    assert answer["errors"][0]["code"] == "connection_failed"
    assert "returned_rows" not in answer["result"]


@pytest.mark.parametrize("tool", ["dataset_query_validate", "dataset_query_preview"])
def test_only_reading_queries_over_the_datasets_tables_are_tried(db, database, tool) -> None:
    for sql in ("DELETE FROM bookings WHERE id = 1", "SELECT * FROM salaries WHERE id = 1"):
        assert _call(tool, dataset_id="tourism", sql=sql)["status_code"] == 422
    assert _call(tool, **UNSAVED | {"dataset_id": "hidden"})["status_code"] == 404
    assert "action" not in database


def test_a_saved_query_waits_for_a_person_and_a_change_is_a_new_version(db) -> None:
    values = {
        "dataset_id": "tourism",
        "display_name": "Arrivals",
        "description": "Tourists by country",
        "explanation": EXPLANATION,
        "sql": SQL,
        "parameters": PARAMETERS,
    }
    saved = _call("dataset_query_save", **values)

    assert saved["approved"] is False
    assert saved["query_version"] == 1
    assert saved["approval_url"].endswith("/registry/datasets/tourism?tab=saved-queries")
    stored = db.queries[saved["query_template_id"]]
    assert stored["explanation"] == EXPLANATION
    assert stored["query_language"] == "sql"

    changed = _call(
        "dataset_query_save", **values | {"query_template_id": saved["query_template_id"]}
    )
    assert (changed["query_template_id"], changed["query_version"]) == (
        saved["query_template_id"],
        2,
    )


def test_no_tool_approves_a_query() -> None:
    assert not [route for route in MCP_TOOL_ROUTES.values() if "approve" in route.path]


# --- capability_describe -----------------------------------------------------------------


def _describe(db: _DB, role: str, scopes: set[str] | None = None) -> list[dict[str, Any]]:
    scope = normalize_scope(
        account_id=SCOPE["account_id"],
        principal_type=role,
        auth_source="pat" if scopes else "local",
        token_scopes=frozenset(scopes or ()),
    )
    described = WorkflowAuthoringCatalog(db).describe(
        scope=scope, project_id="project", ref="dataset:tourism"
    )
    return described["queries"]


def _query(query_id: str, **values: Any) -> dict[str, Any]:
    return {
        "query_template_id": query_id,
        "dataset_id": "tourism",
        "display_name": query_id,
        "description": "Tourists by country",
        "query_language": "sql",
        "query_definition_jsonb": {"sql": SQL},
        "params_schema_jsonb": {"properties": {"day": {}}},
        "output_schema_jsonb": {"properties": {"country": {}}},
        "explanation_jsonb": EXPLANATION,
        "enabled": True,
        "version": 3,
        "approved_at": None,
        "approved_version": 2,
        **values,
    }


def test_everyone_sees_what_a_ready_query_answers_and_only_a_manager_sees_its_sql() -> None:
    db = _DB()
    db.queries = {
        "ready": _query("ready"),
        "waiting": _query("waiting", version=1, approved_version=None),
        "off": _query("off", enabled=False),
    }

    for viewer in (_describe(db, "viewer"), _describe(db, "admin", {"read:*"})):
        assert viewer == [
            {
                "query_template_id": "ready",
                "display_name": "ready",
                "description": "Tourists by country",
                "parameters": {"properties": {"day_v2": {}}},
                "outputs": {"properties": {"country": {}}},
                "query_version": 2,
                "explanation": EXPLANATION,
            }
        ]
    managed = {row["query_template_id"]: row for row in _describe(db, "admin", {"admin:all"})}
    assert set(managed) == {"ready", "waiting", "off"}
    assert managed["ready"]["definition"] == {"sql": "SELECT 2"}
    assert managed["ready"]["query_version"] == 2
    assert managed["ready"]["latest_version"] == 3
    # A figure of one checked period helps the reviewer; to others it reads as an answer.
    assert managed["ready"]["explanation"]["control_figure"] == "May: 214"
    assert managed["ready"]["knowledge_cards"] == []
    assert managed["waiting"]["approved"] is False


def test_only_who_manages_datasets_sees_how_the_tables_are_linked() -> None:
    db = _DB()
    db.datasets["tourism"]["schema_snapshot_jsonb"] = {
        "resources": [
            {
                "resource_id": "bookings",
                "columns": [{"name": "country"}],
                "constraints": {"foreign_keys": [{"referenced_resource_id": "customers"}]},
            }
        ]
    }

    def tables(role: str, token_scopes: set[str]) -> str:
        scope = normalize_scope(
            account_id=SCOPE["account_id"],
            principal_type=role,
            auth_source="pat",
            token_scopes=frozenset(token_scopes),
        )
        described = WorkflowAuthoringCatalog(db).describe(
            scope=scope, project_id="project", ref="dataset:tourism"
        )
        return json.dumps(described["schema_snapshot"])

    assert "customers" not in tables("viewer", {"read:*"})
    assert "country" in tables("viewer", {"read:*"})
    assert "customers" in tables("admin", {"admin:all"})
