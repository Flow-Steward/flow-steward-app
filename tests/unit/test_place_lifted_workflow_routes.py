"""Workflow routes a role of a place lifts serve the workflow found within its places.

ADR 0076 section 8c: the middleware lets a ``workflow`` entry of ``PLACE_ROUTES``
through only after every project the workflow is linked to was found among the
person's places for ``workflows.manage``, under the workflow's places lock, and marks
the request (``workflow_lifted_within_places``). Routes that otherwise send a person
limited to places to a project-qualified path (validation, contract validation,
suggestions, canvas notes) serve that workflow then, and only that one.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from core.application.auth.auth_http_place_lift import PLACE_WORKFLOW_STATE
from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.auth.permissions import VIEWER_PERMISSIONS
from core.application.management.scope import ScopeContext
from core.entrypoints.admin import workflows_routes_read

PROJECT_X = "22222222-2222-4222-8222-222222222222"
WORKFLOW = "invoices"


def _limited() -> ScopeContext:
    """A viewer whose place role manages the workflows of project X."""
    return ScopeContext(
        account_id=DEFAULT_ACCOUNT_ID,
        actor_id="freelancer",
        principal_type="viewer",
        auth_source="local",
        allowed_project_ids=frozenset({PROJECT_X}),
        permissions=VIEWER_PERMISSIONS,
        project_permissions={PROJECT_X: VIEWER_PERMISSIONS | {"workflows.manage"}},
    )


def _app(scope: ScopeContext, lifted: str | None) -> FastAPI:
    app = FastAPI()

    @app.middleware("http")
    async def place_lift(request, call_next):
        request.state.scope_context = scope
        if lifted is not None:
            # What lifted_place_request records after the places check.
            setattr(request.state, PLACE_WORKFLOW_STATE, lifted)
        return await call_next(request)

    return app


@pytest.fixture
def validated(monkeypatch) -> Iterator[list[str]]:
    calls: list[str] = []
    workflow = {"workflow_id": WORKFLOW, "account_id": DEFAULT_ACCOUNT_ID}
    monkeypatch.setattr(workflows_routes_read, "_get_db", lambda: object())
    monkeypatch.setattr(
        workflows_routes_read,
        "_resolve_workflow_scope_target",
        lambda _db, request, workflow_id: (workflow, workflows_routes_read._request_scope(request)),
    )

    def payload(_db, workflow_id, **_kwargs):
        calls.append(workflow_id)
        return {"issues": [{"type": "warning"}], "validation": {"valid": True}}

    monkeypatch.setattr(workflows_routes_read, "_workflow_validation_payload_for_admin", payload)
    yield calls


def _client(scope: ScopeContext, lifted: str | None) -> TestClient:
    app = _app(scope, lifted)
    app.add_api_route(
        "/api/workflows/{workflow_id}/validate",
        workflows_routes_read.validate_workflow,
        methods=["POST"],
    )
    app.add_api_route(
        "/api/workflows/{workflow_id}/contract-validation",
        workflows_routes_read.get_workflow_contract_validation,
        methods=["GET"],
    )
    return TestClient(app)


def test_a_workflow_within_the_places_is_validated(validated: list[str]) -> None:
    client = _client(_limited(), WORKFLOW)

    response = client.post(f"/api/workflows/{WORKFLOW}/validate", json={})
    assert response.status_code == 200, response.text
    assert response.json() == {"workflow_id": WORKFLOW, "issues": [{"type": "warning"}]}
    checked = client.get(f"/api/workflows/{WORKFLOW}/contract-validation")
    assert checked.status_code == 200, checked.text
    assert validated == [WORKFLOW, WORKFLOW]


@pytest.mark.parametrize(
    "lifted",
    [None, "another-workflow", ""],
    ids=["not-lifted", "another-workflow", "empty"],
)
def test_a_limited_person_without_the_lift_still_gets_404(
    validated: list[str], lifted: str | None
) -> None:
    client = _client(_limited(), lifted)

    for response in (
        client.post(f"/api/workflows/{WORKFLOW}/validate", json={}),
        client.get(f"/api/workflows/{WORKFLOW}/contract-validation"),
    ):
        assert response.status_code == 404
        assert response.json() == {"detail": "Workflow not found. Use the project workflow route."}
    assert validated == []


def test_a_person_without_a_limit_is_unchanged(validated: list[str]) -> None:
    unlimited = ScopeContext(account_id=DEFAULT_ACCOUNT_ID, principal_type="admin")

    response = _client(unlimited, None).post(f"/api/workflows/{WORKFLOW}/validate", json={})

    assert response.status_code == 200
    assert validated == [WORKFLOW]


def test_the_operator_diagnostic_routes_follow_the_same_rule() -> None:
    from core.entrypoints.api.workflow_operator import create_workflow_operator_router

    served: list[str] = []

    class Service:
        def workflow_validate(self, workflow_id):
            served.append(workflow_id)
            return SimpleNamespace(dump=lambda: {"workflow_id": workflow_id, "issues": []})

        def workflow_suggestions(self, workflow_id):
            served.append(workflow_id)
            return SimpleNamespace(dump=lambda: {"workflow_id": workflow_id, "suggestions": []})

    def build(lifted: str | None) -> TestClient:
        app = _app(_limited(), lifted)
        app.include_router(
            create_workflow_operator_router(
                workflow_operator_service=Service,
                request_scope=lambda request, **_kwargs: request.state.scope_context,
                service_error_response=lambda exc: JSONResponse(
                    {"detail": str(exc)}, status_code=exc.status_code
                ),
                api_error_response=lambda _exc: JSONResponse({"error": "x"}, status_code=500),
            )
        )
        return TestClient(app)

    for suffix in ("validate", "suggestions"):
        path = f"/api/workflows/{WORKFLOW}/{suffix}"
        assert build(WORKFLOW).get(path).status_code == 200
        assert build(None).get(path).status_code == 404
        assert build("another-workflow").get(path).status_code == 404
    assert served == [WORKFLOW, WORKFLOW]


# --- the editor's reads (registry.read visibility) ------------------------------------------


def _gate_request(scope: ScopeContext, lifted: str | None) -> SimpleNamespace:
    state = SimpleNamespace(scope_context=scope)
    if lifted is not None:
        setattr(state, PLACE_WORKFLOW_STATE, lifted)
    return SimpleNamespace(state=state)


@pytest.fixture
def no_links(monkeypatch) -> None:
    """The workflow is linked to no project the limited person reads the registry in."""
    from core.entrypoints.admin import workflows_scope

    monkeypatch.setattr(
        workflows_scope,
        "_project_store_for_admin_import",
        lambda _db: SimpleNamespace(list_active_project_workflow_bindings=lambda **_kw: []),
    )


def test_the_registry_read_gate_lets_the_lifted_workflow_through(no_links) -> None:
    from fastapi import HTTPException

    from core.entrypoints.admin.workflows_scope import _require_registry_workflow_read

    _require_registry_workflow_read(object(), _gate_request(_limited(), WORKFLOW), WORKFLOW)
    for lifted in (None, "another-workflow", ""):
        with pytest.raises(HTTPException) as refused:
            _require_registry_workflow_read(object(), _gate_request(_limited(), lifted), WORKFLOW)
        assert refused.value.status_code == 404
    # Without a limit nothing is filtered, as before.
    unlimited = ScopeContext(account_id=DEFAULT_ACCOUNT_ID, principal_type="admin")
    _require_registry_workflow_read(object(), _gate_request(unlimited, None), WORKFLOW)


@pytest.mark.parametrize(
    ("lifted", "status"), [(WORKFLOW, 200), (None, 404), ("another-workflow", 404)]
)
def test_the_workflow_history_follows_the_lift(monkeypatch, no_links, lifted, status) -> None:
    from core.entrypoints.admin import workflows_routes_history

    store = SimpleNamespace(get_entity_history=lambda **_kw: [{"revision": 1}])
    monkeypatch.setattr(workflows_routes_history, "_get_db", lambda: store)
    monkeypatch.setattr(
        workflows_routes_history,
        "_resolve_workflow_scope_target",
        lambda _db, request, _wf: ({"workflow_id": WORKFLOW}, request.state.scope_context),
    )
    monkeypatch.setattr(
        workflows_routes_history,
        "_get_workflow_portability_service",
        lambda *_a, **_kw: SimpleNamespace(redact_workflow_history=lambda entries, **_kw: entries),
    )
    app = _app(_limited(), lifted)
    app.add_api_route(
        "/api/workflows/{workflow_id}/history",
        workflows_routes_history.get_workflow_history,
        methods=["GET"],
    )

    response = TestClient(app).get(f"/api/workflows/{WORKFLOW}/history")

    assert response.status_code == status, response.text
    if status == 200:
        assert response.json() == [{"revision": 1}]


def test_stats_stay_closed_to_a_lifted_person(monkeypatch) -> None:
    from core.entrypoints.admin import workflows_routes_history

    monkeypatch.setattr(workflows_routes_history, "_get_db", lambda: object())
    app = _app(_limited(), WORKFLOW)
    app.add_api_route(
        "/api/workflows/{workflow_id}/stats",
        workflows_routes_history.get_workflow_stats,
        methods=["GET"],
    )

    assert TestClient(app).get(f"/api/workflows/{WORKFLOW}/stats").status_code == 404
