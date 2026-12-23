"""Regression contracts for project-bound reads through the mounted workflow registry."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.auth.permissions import OPERATOR_PERMISSIONS, VIEWER_PERMISSIONS
from core.application.management.scope import ScopeContext
from core.entrypoints.admin import (
    changelog,
    workflows,
    workflows_common,
    workflows_routes_history,
    workflows_scope,
)

_ALLOWED = "wf_allowed"
_VIEWER_ONLY = "wf_viewer_only"
_OTHER_WORKSPACE = "wf_other_workspace"
_UNLINKED = "wf_unlinked"


def _workflow(workflow_id):
    return {
        "workflow_id": workflow_id,
        "account_id": DEFAULT_ACCOUNT_ID,
        "display_name": f"Name of {workflow_id}",
        "enabled": True,
        "steps": [],
        "settings": {
            "callable": {
                "enabled": True,
                "trigger_channels": ["parent_workflow"],
                "expected_inputs": [{"name": "request", "type": "text"}],
            }
        },
    }


def _binding(workflow_id, workspace_id="home"):
    return {
        "workflow_id": workflow_id,
        "project_id": "101",
        "account_id": DEFAULT_ACCOUNT_ID,
        "workspace_id": workspace_id,
    }


@pytest.fixture
def registry(monkeypatch):
    rows = {
        workflow_id: _workflow(workflow_id)
        for workflow_id in (_ALLOWED, _VIEWER_ONLY, _OTHER_WORKSPACE, _UNLINKED)
    }

    def list_workflows(*, workflow_ids=None, **_kwargs):
        return [
            row
            for workflow_id, row in rows.items()
            if workflow_ids is None or workflow_id in workflow_ids
        ]

    def search_entities(query, *, entity_type, workflow_ids=None):
        assert entity_type == "workflow"
        return [
            {"entity_id": row["workflow_id"]}
            for row in list_workflows(workflow_ids=workflow_ids)
            if query.casefold() in row["display_name"].casefold()
        ]

    def list_workflows_summary(*, account_id, enabled_only):
        assert account_id == DEFAULT_ACCOUNT_ID and not enabled_only
        return list(rows.values())

    db = SimpleNamespace(
        list_workflows=Mock(side_effect=list_workflows),
        search_entities=Mock(side_effect=search_entities),
        list_workflows_summary=list_workflows_summary,
        get_workflow=Mock(side_effect=rows.get),
        get_entity_history=Mock(return_value=[]),
        get_entity_revision=Mock(),
        get_changelog_entry=Mock(),
        get_changelog=Mock(return_value=[]),
        diff_entity_history=Mock(),
    )
    links = [_binding(_ALLOWED), _binding(_VIEWER_ONLY), _binding(_OTHER_WORKSPACE, "away")]

    def get_bindings(*, account_id, workflow_id=None):
        assert account_id == DEFAULT_ACCOUNT_ID
        return [link for link in links if workflow_id is None or link["workflow_id"] == workflow_id]

    bindings = Mock(side_effect=get_bindings)
    stats = Mock()
    stats.return_value.get_workflow_stats.return_value = {"total_runs": 1}
    monkeypatch.setattr(changelog, "_get_db", lambda: db)
    monkeypatch.setattr(workflows_common, "_get_registry", lambda: SimpleNamespace(db_store=db))
    monkeypatch.setattr(
        workflows_scope,
        "_project_store_for_admin_import",
        lambda _db: SimpleNamespace(list_active_project_workflow_bindings=bindings),
    )
    monkeypatch.setattr(workflows_routes_history, "_platform_job_store_for_workflow_stats", stats)

    def client(scope):
        app = FastAPI()
        app.include_router(workflows.router)
        app.include_router(changelog.router)

        @app.middleware("http")
        async def bind_scope(request, call_next):
            request.state.scope_context = scope
            request.state.auth_user = {
                "account_id": scope.account_id,
                "roles": [scope.principal_type],
            }
            return await call_next(request)

        return TestClient(app)

    return SimpleNamespace(client=client, db=db, bindings=bindings, stats=stats)


@pytest.fixture
def limited_operator():
    return ScopeContext(
        account_id=DEFAULT_ACCOUNT_ID,
        auth_source="local",
        principal_type="operator",
        permissions=OPERATOR_PERMISSIONS,
        allowed_project_ids=frozenset({"101"}),
        allowed_workspace_ids=frozenset({"home"}),
        project_permissions={"101": OPERATOR_PERMISSIONS},
        workflow_permissions={"101": {_VIEWER_ONLY: VIEWER_PERMISSIONS}},
    )


@pytest.mark.parametrize("suffix", ["", "?search=Name"])
def test_registry_filters_definitions_before_materializing_them(registry, limited_operator, suffix):
    response = registry.client(limited_operator).get(f"/api/workflows{suffix}")

    assert response.status_code == 200, response.text
    assert [row["workflow_id"] for row in response.json()] == [_ALLOWED]
    registry.bindings.assert_called_once_with(account_id=DEFAULT_ACCOUNT_ID)
    assert registry.db.list_workflows.call_args.kwargs["workflow_ids"] == {_ALLOWED}
    if suffix:
        registry.db.search_entities.assert_called_once_with(
            "Name", entity_type="workflow", workflow_ids=frozenset({_ALLOWED})
        )


def test_callable_count_and_titles_only_include_registry_readable_bindings(
    registry, limited_operator
):
    response = registry.client(limited_operator).get("/api/workflows/meta/callable-workflows")

    assert response.status_code == 200, response.text
    assert response.json()["count"] == 1
    assert [row["display_name"] for row in response.json()["workflows"]] == [f"Name of {_ALLOWED}"]
    registry.bindings.assert_called_once_with(account_id=DEFAULT_ACCOUNT_ID)


def test_import_options_do_not_include_excluded_workflow_labels(registry, limited_operator):
    response = registry.client(limited_operator).get("/api/workflows/import/options")

    assert response.status_code == 200, response.text
    choices = response.json()["options"]["child_workflow"]
    assert [item["value"] for item in choices] == [_ALLOWED]
    registry.bindings.assert_called_once_with(account_id=DEFAULT_ACCOUNT_ID)


@pytest.mark.parametrize(
    "suffix",
    [
        "",
        "/dag",
        "/canvas-graph",
        "/contract",
        "/export-policy",
        "/history",
        "/history/2",
        "/diff?from_entry_id=entry-a&to_entry_id=entry-b",
        "/steps/a/outputs",
        "/kept-test-outputs",
    ],
)
def test_registry_refuses_unlinked_workflow_before_loading_definition_or_history(
    registry, limited_operator, suffix
):
    response = registry.client(limited_operator).get(f"/api/workflows/{_UNLINKED}{suffix}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Workflow not found."}
    registry.db.get_workflow.assert_not_called()
    registry.db.get_entity_history.assert_not_called()
    registry.db.get_entity_revision.assert_not_called()
    registry.db.get_changelog_entry.assert_not_called()


@pytest.mark.parametrize(
    "path",
    [
        f"?entity_type=workflow&entity_id={_UNLINKED}",
        f"/workflow/{_UNLINKED}/history",
        f"/workflow/{_UNLINKED}/history/2",
        f"/workflow/{_UNLINKED}/diff",
    ],
)
def test_changelog_workflow_alias_refuses_unlinked_definition_before_reading(
    registry, limited_operator, path
):
    response = registry.client(limited_operator).get(f"/api/changelog{path}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Workflow not found."}
    registry.db.get_workflow.assert_not_called()
    registry.db.get_changelog.assert_not_called()
    registry.db.get_entity_history.assert_not_called()
    registry.db.get_entity_revision.assert_not_called()
    registry.db.diff_entity_history.assert_not_called()


@pytest.mark.parametrize("suffix", ["", "?entity_type=workflow", f"?entity_id={_ALLOWED}"])
@pytest.mark.parametrize(
    "limit",
    [
        {"allowed_workflow_ids": {_ALLOWED}},
        {"allowed_project_ids": {"101"}},
        {"allowed_workspace_ids": {"home"}},
        {"project_permissions": {}},
    ],
)
def test_changelog_aggregate_refuses_restricted_admin_token_before_read(registry, suffix, limit):
    scope = ScopeContext(
        account_id=DEFAULT_ACCOUNT_ID,
        principal_type="admin",
        auth_source="pat",
        token_scopes={"registry.read"},
        **limit,
    )
    response = registry.client(scope).get(f"/api/changelog{suffix}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Changelog not found."}
    registry.db.get_changelog.assert_not_called()


def test_changelog_aggregate_allows_unrestricted_authenticated_admin(registry):
    scope = ScopeContext(
        account_id=DEFAULT_ACCOUNT_ID,
        principal_type="admin",
        auth_source="local",
    )
    response = registry.client(scope).get("/api/changelog")

    assert response.status_code == 200
    assert response.json() == []
    registry.db.get_changelog.assert_called_once_with(
        entity_type=None, entity_id=None, limit=50, account_id=DEFAULT_ACCOUNT_ID
    )


def test_changelog_allows_history_for_linked_workflow(registry, limited_operator):
    response = registry.client(limited_operator).get(f"/api/changelog/workflow/{_ALLOWED}/history")

    assert response.status_code == 200, response.text
    assert response.json() == []
    registry.db.get_entity_history.assert_called_once()


def test_registry_returns_definition_and_history_for_workflow_with_effective_registry_read(
    registry, limited_operator
):
    client = registry.client(limited_operator)
    response = client.get(f"/api/workflows/{_ALLOWED}")

    assert response.status_code == 200, response.text
    assert response.json()["display_name"] == f"Name of {_ALLOWED}"
    registry.bindings.assert_called_once_with(account_id=DEFAULT_ACCOUNT_ID, workflow_id=_ALLOWED)
    response = client.get(f"/api/workflows/{_ALLOWED}/history")
    assert response.status_code == 200, response.text
    assert response.json() == []
    registry.db.get_entity_history.assert_called_once()


@pytest.mark.parametrize("workflow_id", [_VIEWER_ONLY, _OTHER_WORKSPACE])
def test_detail_obeys_effective_workflow_role_and_workspace(
    registry, limited_operator, workflow_id
):
    response = registry.client(limited_operator).get(f"/api/workflows/{workflow_id}")

    assert response.status_code == 404
    registry.db.get_workflow.assert_not_called()


def test_project_limited_stats_do_not_read_account_wide_metrics(registry, limited_operator):
    response = registry.client(limited_operator).get(f"/api/workflows/{_ALLOWED}/stats")

    assert response.status_code == 404
    registry.stats.assert_not_called()
    registry.db.get_workflow.assert_not_called()


@pytest.mark.parametrize("workflow_only", [False, True])
def test_unlinked_editor_workflow_reads_for_account_wide_admin_and_workflow_only_pat(
    registry, workflow_only
):
    scope = ScopeContext(
        account_id=DEFAULT_ACCOUNT_ID,
        principal_type="admin",
        auth_source="personal_token" if workflow_only else "local",
        allowed_workflow_ids=frozenset({_UNLINKED}) if workflow_only else frozenset(),
    )
    client = registry.client(scope)
    response = client.get(f"/api/workflows/{_UNLINKED}")
    assert response.status_code == 200, response.text
    assert response.json()["display_name"] == f"Name of {_UNLINKED}"
    catalog = client.get("/api/workflows")
    assert catalog.status_code == 200, catalog.text
    workflow_ids = {row["workflow_id"] for row in catalog.json()}
    if workflow_only:
        assert workflow_ids == {_UNLINKED}
        restricted = client.get(f"/api/workflows/{_ALLOWED}")
        assert restricted.status_code == 404
    else:
        assert workflow_ids == {_ALLOWED, _VIEWER_ONLY, _OTHER_WORKSPACE, _UNLINKED}
        stats = client.get(f"/api/workflows/{_UNLINKED}/stats")
        assert stats.status_code == 200, stats.text
        assert stats.json() == {"total_runs": 1}
    registry.bindings.assert_not_called()


# --- kept test outputs read by a role of a place (ADR 0076 section 8c) ----------------------


@pytest.fixture
def kept_outputs(monkeypatch):
    from core.entrypoints.admin import workflows_kept_test_output_routes as kept_routes

    listed = Mock(return_value={"outputs": []})

    class _Service:
        def __init__(self, *_args, **_kwargs):
            self.list = listed

    manageable: set[str] = set()
    monkeypatch.setattr(kept_routes, "WorkflowKeptTestOutputService", _Service)
    monkeypatch.setattr(
        kept_routes,
        "_place_manageable_workflow_ids",
        lambda *_args: frozenset(manageable),
    )
    return SimpleNamespace(listed=listed, manageable=manageable)


def _place_client(scope, *, lifted: str = ""):
    from core.application.auth.auth_http_place_lift import PLACE_WORKFLOW_STATE

    app = FastAPI()
    app.include_router(workflows.router)

    @app.middleware("http")
    async def bind_scope(request, call_next):
        request.state.scope_context = scope
        request.state.auth_user = {"account_id": scope.account_id, "roles": ["viewer"]}
        if lifted:
            setattr(request.state, PLACE_WORKFLOW_STATE, lifted)
        return await call_next(request)

    return TestClient(app)


def _place_viewer():
    return ScopeContext(
        account_id=DEFAULT_ACCOUNT_ID,
        auth_source="local",
        principal_type="viewer",
        permissions=VIEWER_PERMISSIONS,
        allowed_project_ids=frozenset({"101"}),
        allowed_workspace_ids=frozenset({"home"}),
        project_permissions={"101": VIEWER_PERMISSIONS | {"workflows.manage"}},
    )


def test_a_place_author_reads_kept_outputs_of_a_workflow_lifted_within_their_places(
    registry, kept_outputs
):
    response = _place_client(_place_viewer(), lifted=_ALLOWED).get(
        f"/api/workflows/{_ALLOWED}/kept-test-outputs"
    )

    assert response.status_code == 200
    kept_outputs.listed.assert_called_once_with(
        account_id=DEFAULT_ACCOUNT_ID, workflow_id=_ALLOWED
    )


def test_an_unlifted_place_author_reads_kept_outputs_of_a_place_manageable_workflow(
    registry, kept_outputs, limited_operator
):
    kept_outputs.manageable.add(_ALLOWED)

    response = _place_client(limited_operator).get(f"/api/workflows/{_ALLOWED}/kept-test-outputs")

    assert response.status_code == 200
    kept_outputs.listed.assert_called_once()


@pytest.mark.parametrize("lifted", ["", _VIEWER_ONLY])
def test_other_limited_persons_still_get_no_kept_outputs(
    registry, kept_outputs, limited_operator, lifted
):
    kept_outputs.manageable.add(_VIEWER_ONLY)

    response = _place_client(limited_operator, lifted=lifted).get(
        f"/api/workflows/{_ALLOWED}/kept-test-outputs"
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Workflow not found."}
    kept_outputs.listed.assert_not_called()
    registry.db.get_workflow.assert_not_called()
