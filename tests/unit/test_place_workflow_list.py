"""The workflow list for a role of a place (ADR 0076 section 8c).

A person limited to places whose ``workflows.manage`` comes only from a role of a
place lists, beside what their own ``registry.read`` shows, the workflows whose every
linked project holds that permission for them; each row says whether the caller may
change it (``can_manage``). A workflow linked to no project, or shared with a project
outside those, is not added. An admin and an unlimited person are unchanged.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.auth.permissions import OPERATOR_PERMISSIONS, VIEWER_PERMISSIONS
from core.application.management.guards import place_manageable_workflow_ids
from core.application.management.scope import ScopeContext
from core.entrypoints.admin import workflows_routes_listing_import as listing
from core.entrypoints.admin import workflows_scope

PROJECT_X = "22222222-2222-4222-8222-222222222222"
PROJECT_Y = "33333333-3333-4333-8333-333333333333"
WORKSPACE = "44444444-4444-4444-8444-444444444444"

#: Workflow -> the projects it is linked to (links not deleted, disabled ones too).
PLACES = {
    "own_x": {PROJECT_X},
    "shared_xy": {PROJECT_X, PROJECT_Y},
    "own_y": {PROJECT_Y},
}
ROWS = [
    {"workflow_id": workflow_id, "account_id": DEFAULT_ACCOUNT_ID, "display_name": workflow_id}
    for workflow_id in ("own_x", "shared_xy", "own_y", "unlinked")
]
TEMPLATE = {"workflow_id": "platform_template", "account_id": "", "scope_kind": "system"}

PLACE_MANAGER = VIEWER_PERMISSIONS | {"workflows.run", "workflows.manage"}


class _Store:
    """The project store: every live link, and the active bindings with their project."""

    def list_workflow_place_links(self, *, account_id: str) -> list[dict[str, Any]]:
        assert account_id == DEFAULT_ACCOUNT_ID
        return [
            {"workflow_id": workflow_id, "project_id": project_id}
            for workflow_id, projects in PLACES.items()
            for project_id in sorted(projects)
        ]

    def list_active_project_workflow_bindings(self, *, account_id: str, workflow_id=None):
        return [
            {
                "workflow_id": linked,
                "project_id": project_id,
                "account_id": account_id,
                "workspace_id": WORKSPACE,
            }
            for linked, projects in PLACES.items()
            if workflow_id in (None, linked)
            for project_id in sorted(projects)
        ]


class _Db:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def list_workflows(self, *, workflow_ids=None, **_kwargs):
        return [
            dict(row)
            for row in self.rows
            if workflow_ids is None or row["workflow_id"] in set(workflow_ids)
        ]


class _Portability:
    def list_catalog_extension_associations(self, rows, *, account_id):
        return [[] for _ in rows]

    def redact_protected_workflow(self, row):
        return dict(row)


@pytest.fixture
def route(monkeypatch):
    rows = [*ROWS, TEMPLATE]
    monkeypatch.setattr(listing, "_get_db", lambda: _Db(rows))
    monkeypatch.setattr(workflows_scope, "_project_store_for_admin_import", lambda _db: _Store())
    monkeypatch.setattr(
        listing, "_get_workflow_portability_service", lambda *_a, **_k: _Portability()
    )
    monkeypatch.setattr(
        listing, "projection_aware_catalog_rows", lambda _db, _t, _k, items, **_kw: items
    )
    monkeypatch.setattr(listing, "workflow_workspaces", lambda *_a: {})
    monkeypatch.setattr(listing, "scope_rows_to_workspace", lambda items, *_a: items)

    def call(scope: ScopeContext, *, place_only=(), roles=()) -> dict[str, bool]:
        request = SimpleNamespace(
            state=SimpleNamespace(
                scope_context=scope,
                auth_user={"place_only_permissions": list(place_only), "roles": list(roles)},
            )
        )
        result = listing.list_workflows(
            request, enabled_only=False, search=None, view="summary", workspace_id=None
        )
        return {row["workflow_id"]: row["can_manage"] for row in result}

    return call


def _limited(permissions, project_permissions) -> ScopeContext:
    return ScopeContext(
        account_id=DEFAULT_ACCOUNT_ID,
        actor_id="freelancer",
        principal_type="user",
        auth_source="local",
        allowed_project_ids=frozenset(project_permissions),
        permissions=frozenset(permissions),
        project_permissions={key: frozenset(value) for key, value in project_permissions.items()},
    )


def test_a_viewer_lists_only_the_workflows_whose_every_place_they_manage(route) -> None:
    scope = _limited(VIEWER_PERMISSIONS, {PROJECT_X: PLACE_MANAGER})

    assert route(scope, place_only={"workflows.manage", "workflows.run"}) == {"own_x": True}


def test_an_operator_also_keeps_what_their_registry_read_shows(route) -> None:
    # Operator by their own role in project Y, workflow administrator by a place role in X.
    scope = _limited(
        OPERATOR_PERMISSIONS,
        {PROJECT_X: PLACE_MANAGER, PROJECT_Y: OPERATOR_PERMISSIONS},
    )

    assert route(scope, place_only={"workflows.manage"}) == {
        "own_x": True,
        "shared_xy": False,
        "own_y": False,
    }


def test_without_a_place_role_the_list_is_what_it_was(route) -> None:
    scope = _limited(OPERATOR_PERMISSIONS, {PROJECT_Y: OPERATOR_PERMISSIONS})

    assert route(scope) == {"shared_xy": False, "own_y": False}


def test_an_admin_lists_everything_and_manages_everything_but_a_platform_template(route) -> None:
    admin = ScopeContext(
        account_id=DEFAULT_ACCOUNT_ID,
        principal_type="admin",
        auth_source="local",
        permissions=frozenset(OPERATOR_PERMISSIONS | {"workflows.manage", "settings.manage"}),
    )

    assert route(admin, roles={"admin"}) == {
        "own_x": True,
        "shared_xy": True,
        "own_y": True,
        "unlinked": True,
        "platform_template": False,
    }


def test_an_unlimited_operator_lists_everything_and_manages_nothing(route) -> None:
    operator = ScopeContext(
        account_id=DEFAULT_ACCOUNT_ID,
        principal_type="operator",
        auth_source="local",
        permissions=frozenset(OPERATOR_PERMISSIONS),
    )

    listed = route(operator)
    assert len(listed) == 5
    assert set(listed.values()) == {False}


def test_a_service_account_keeps_the_admin_role_rule(route) -> None:
    machine = ScopeContext(account_id=DEFAULT_ACCOUNT_ID, principal_type="service_account")

    assert route(machine, roles={"admin"})["own_y"] is True
    assert route(machine, roles={"operator"})["own_y"] is False


@pytest.mark.parametrize(
    ("permissions", "place_only", "expected"),
    [
        (VIEWER_PERMISSIONS, {"workflows.manage"}, {"own_x"}),
        # The permission is not held only through a place: no change goes through one.
        (VIEWER_PERMISSIONS, set(), set()),
        (VIEWER_PERMISSIONS | {"workflows.manage"}, {"workflows.manage"}, set()),
    ],
)
def test_the_manageable_workflows_follow_the_rule_of_a_change(
    permissions, place_only, expected
) -> None:
    scope = _limited(permissions, {PROJECT_X: PLACE_MANAGER})

    assert place_manageable_workflow_ids(scope, _Store(), place_only) == expected


def test_a_workflow_grant_decides_in_its_project_and_a_token_allowlist_narrows() -> None:
    scope = _limited(VIEWER_PERMISSIONS, {PROJECT_X: PLACE_MANAGER, PROJECT_Y: PLACE_MANAGER})
    assert place_manageable_workflow_ids(scope, _Store(), {"workflows.manage"}) == {
        "own_x",
        "shared_xy",
        "own_y",
    }

    narrowed = scope.model_copy(
        update={"workflow_permissions": {PROJECT_Y: {"shared_xy": frozenset(VIEWER_PERMISSIONS)}}}
    )
    assert place_manageable_workflow_ids(narrowed, _Store(), {"workflows.manage"}) == {
        "own_x",
        "own_y",
    }

    token = scope.model_copy(update={"allowed_workflow_ids": frozenset({"own_y"})})
    assert place_manageable_workflow_ids(token, _Store(), {"workflows.manage"}) == {"own_y"}


def test_an_unlimited_person_or_a_store_without_links_adds_nothing() -> None:
    unlimited = ScopeContext(account_id=DEFAULT_ACCOUNT_ID, permissions=VIEWER_PERMISSIONS)
    assert place_manageable_workflow_ids(unlimited, _Store(), {"workflows.manage"}) == set()

    scope = _limited(VIEWER_PERMISSIONS, {PROJECT_X: PLACE_MANAGER})
    assert place_manageable_workflow_ids(scope, object(), {"workflows.manage"}) == set()


# --- the editor's reads a role of a place lifts as a catalogue ------------------------------


def _lifted_request(scope: ScopeContext, *, place_only=("workflows.manage",), lifted=True):
    from core.application.auth.auth_http_place_lift import PLACE_CATALOGUE_STATE

    state = SimpleNamespace(
        scope_context=scope,
        auth_user={"place_only_permissions": list(place_only), "roles": ["viewer"]},
    )
    if lifted:
        setattr(state, PLACE_CATALOGUE_STATE, True)
    return SimpleNamespace(state=state, method="GET")


def test_a_pick_list_keeps_only_the_fields_a_choice_needs() -> None:
    from core.entrypoints.admin._registry_scope import place_pick_list

    rows = [{"agent_id": "writer", "display_name": "Writer", "prompts": {"system": "secret"}}]
    scope = _limited(VIEWER_PERMISSIONS, {PROJECT_X: PLACE_MANAGER})

    assert place_pick_list(_lifted_request(scope), rows, ("agent_id", "display_name")) == [
        {"agent_id": "writer", "display_name": "Writer"}
    ]
    assert place_pick_list(_lifted_request(scope, lifted=False), rows, ("agent_id",)) is rows


def test_the_agent_list_answers_a_lifted_read_as_a_pick_list_and_refuses_otherwise(
    monkeypatch,
) -> None:
    from fastapi import HTTPException

    from core.entrypoints.admin import agents

    class _Service:
        def list_agents(self, **_kwargs):
            return [
                {
                    "agent_id": "writer",
                    "display_name": "Writer",
                    "enabled": True,
                    "prompts": {"system": "do not show"},
                    "config": {"model": "x"},
                }
            ]

    monkeypatch.setattr(agents, "_agent_command_service", lambda: _Service())
    scope = _limited(VIEWER_PERMISSIONS, {PROJECT_X: PLACE_MANAGER})

    rows = agents.list_agents(_lifted_request(scope), enabled_only=False, search=None, usage=None)
    assert rows == [{"agent_id": "writer", "display_name": "Writer", "enabled": True}]
    with pytest.raises(HTTPException) as refused:
        agents.list_agents(
            _lifted_request(scope, lifted=False), enabled_only=False, search=None, usage=None
        )
    assert refused.value.status_code == 403


def test_a_lifted_catalogue_read_reaches_only_a_workflow_within_the_places(monkeypatch) -> None:
    from fastapi import HTTPException

    monkeypatch.setattr(workflows_scope, "_project_store_for_admin_import", lambda _db: _Store())
    scope = _limited(VIEWER_PERMISSIONS, {PROJECT_X: PLACE_MANAGER})

    workflows_scope._require_registry_workflow_read(object(), _lifted_request(scope), "own_x")
    for workflow_id in ("shared_xy", "own_y", "unlinked"):
        with pytest.raises(HTTPException) as hidden:
            workflows_scope._require_registry_workflow_read(
                object(), _lifted_request(scope), workflow_id
            )
        assert hidden.value.status_code == 404
    # Without the lift the person's own registry read decides: nothing here.
    with pytest.raises(HTTPException):
        workflows_scope._require_registry_workflow_read(
            object(), _lifted_request(scope, lifted=False), "own_x"
        )


def test_callable_workflows_add_the_workflows_within_the_places(monkeypatch) -> None:
    from core.entrypoints.admin import workflows_routes_read

    monkeypatch.setattr(workflows_scope, "_project_store_for_admin_import", lambda _db: _Store())
    monkeypatch.setattr(workflows_routes_read, "_get_db", lambda: _Db(list(ROWS)))
    monkeypatch.setattr(
        workflows_routes_read,
        "_callable_workflow_row",
        lambda row, *_a: {"workflow_id": row["workflow_id"], "display_name": row["workflow_id"]},
    )
    scope = _limited(VIEWER_PERMISSIONS, {PROJECT_X: PLACE_MANAGER})

    result = workflows_routes_read.list_callable_workflows(
        _lifted_request(scope), enabled_only=True, exclude_workflow_id=None
    )
    assert [row["workflow_id"] for row in result["workflows"]] == ["own_x"]
