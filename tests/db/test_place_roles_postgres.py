"""Place roles and the place-level ceiling on the disposable audit database (ADR 0076 §8c).

A freelancer is a viewer in company A and a workflow administrator in one project of
A. Requests go through Core's authentication middleware and auth routes (see
``tests/db/_companies.py``); every test runs in a transaction that is rolled back.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from core.application.auth.permissions import (
    ACCOUNT_LEVEL_PERMISSION_KEYS,
    VIEWER_PERMISSIONS,
)
from core.application.auth.place_role_ports import PlaceRoleInvalidError, PlaceRoleNotFoundError
from core.application.auth.scoped_role_ports import ScopedRoleGrantInvalidError
from tests.db._companies import (
    World,
    client,
    companies_world,
    grant_places,
    last_scope,
    person,
    personal_token,
    place_role,
    scoped_roles_port,
    session,
)

WORKFLOW_ADMINISTRATOR = [
    "workflows.read",
    "workflows.run",
    "workflows.manage",
    "registry.read",
    "registry.manage",
    "jobs.read",
    "jobs.write",
    "reports.read",
    "reports.write",
    "extensions.use",
    "secrets.read",
    "secrets.bind",
    "projects.read",
    "approvals.decide",
]


@pytest.fixture
def world(disposable_db, disposable_db_conn) -> Iterator[World]:
    with companies_world(disposable_db.dsn, disposable_db_conn) as built:
        yield built


def _freelancer(world: World) -> tuple[str, str]:
    """A viewer of A (and of B) who administers the workflows of A's first project."""
    freelancer = person(
        world, "freelancer", world.a.id, {world.a.id: "viewer", world.b.id: "viewer"}
    )
    role = place_role(world, world.a.id, "Workflow administrator", WORKFLOW_ADMINISTRATOR)
    grant_places(
        world,
        world.a.id,
        freelancer,
        [
            {"scope": "account", "role": "viewer"},
            {"scope": "project", "id": world.a.project, "role": role},
        ],
    )
    return freelancer, role


def _draft(browser, project_id: str):
    return browser.post(f"/api/projects/{project_id}/workflow-authoring/drafts", json={})


def test_a_viewer_administers_workflows_in_one_project_only(world: World) -> None:
    world.place_roles_accounts = {world.a.id}
    freelancer, _role = _freelancer(world)
    owner = person(world, "owner", world.a.id, {world.a.id: "admin"})
    browser = client(world, cookie=session(world, freelancer, world.a.id))

    assert _draft(browser, world.a.project).status_code == 200
    scope = last_scope(browser)
    assert "workflows.manage" in scope.project_permissions[world.a.project]
    assert scope.project_permissions[world.a.second_project] <= VIEWER_PERMISSIONS
    assert not (scope.project_permissions[world.a.project] & ACCOUNT_LEVEL_PERMISSION_KEYS)
    # Every project of the company stays visible through the whole-account viewer grant.
    listed = browser.get("/api/projects")
    assert listed.status_code == 200
    assert set(listed.json()["projects"]) == {world.a.project, world.a.second_project}

    refused = _draft(browser, world.a.second_project)
    assert refused.status_code == 403
    # An account-wide definition, the people and the owner stay with the own role.
    assert browser.put(f"/api/workflows/{world.workflow}", json={}).status_code == 403
    assert browser.get("/api/auth/users").status_code == 403
    assert browser.put(f"/api/auth/users/{owner}", json={"role": "viewer"}).status_code == 403


def test_place_only_permissions_never_include_an_account_level_key(world: World) -> None:
    world.place_roles_accounts = {world.a.id}
    freelancer, role = _freelancer(world)
    # A row written past the port: an account-level key in a place role.
    world.conn.execute(
        """INSERT INTO role_permissions (role_id, permission_key)
           SELECT id, 'users.manage' FROM roles WHERE key = %s""",
        (role,),
    )
    browser = client(world, cookie=session(world, freelancer, world.a.id))

    assert _draft(browser, world.a.project).status_code == 200
    scope = last_scope(browser)
    assert "users.manage" not in scope.project_permissions[world.a.project]
    assert browser.get("/api/auth/users").status_code == 403


def test_changing_the_role_changes_what_its_holders_may_do(world: World) -> None:
    world.place_roles_accounts = {world.a.id}
    freelancer, role = _freelancer(world)
    browser = client(world, cookie=session(world, freelancer, world.a.id))
    assert _draft(browser, world.a.project).status_code == 200

    scoped_roles_port(world).save_place_role(
        world.a.id,
        role,
        label="Workflow administrator",
        permissions=[key for key in WORKFLOW_ADMINISTRATOR if key != "workflows.manage"],
        created_by="owner",
    )

    assert _draft(browser, world.a.project).status_code == 403
    audit = world.conn.execute(
        """SELECT count(*) FROM platform_action_log
            WHERE action_type = 'auth_place_role_save' AND result->>'key' = %s""",
        (role,),
    ).fetchone()[0]
    assert audit == 2


def test_an_account_level_permission_cannot_be_put_in_a_place_role(world: World) -> None:
    port = scoped_roles_port(world)
    for key in ("users.manage", "settings.manage", "secrets.delete", "account.self"):
        with pytest.raises(PlaceRoleInvalidError, match="whole account"):
            port.save_place_role(
                world.a.id, None, label=f"Role {key}", permissions=[key], created_by="owner"
            )
    assert port.list_place_roles(world.a.id) == []


def test_without_the_feature_a_place_role_stays_under_the_own_role(world: World) -> None:
    freelancer, _role = _freelancer(world)
    world.place_roles_accounts = set()
    browser = client(world, cookie=session(world, freelancer, world.a.id))

    assert _draft(browser, world.a.project).status_code == 403
    scope = last_scope(browser)
    assert scope.project_permissions[world.a.project] <= VIEWER_PERMISSIONS


def test_a_failing_entitlement_check_narrows(world: World) -> None:
    freelancer, _role = _freelancer(world)
    world.place_roles_accounts = None
    browser = client(world, cookie=session(world, freelancer, world.a.id))

    assert _draft(browser, world.a.project).status_code == 403
    assert last_scope(browser).project_permissions[world.a.project] <= VIEWER_PERMISSIONS


def test_a_personal_token_keeps_its_scopes(world: World) -> None:
    world.place_roles_accounts = {world.a.id}
    freelancer, _role = _freelancer(world)
    api = client(world, bearer=personal_token(world, freelancer, world.a.id))

    assert _draft(api, world.a.project).status_code == 200
    assert _draft(api, world.a.second_project).status_code == 403
    assert api.get("/api/auth/users").status_code == 403


def test_another_company_neither_lends_its_role_nor_sees_the_grant(world: World) -> None:
    world.place_roles_accounts = {world.a.id, world.b.id}
    freelancer, role_of_a = _freelancer(world)
    role_of_b = place_role(world, world.b.id, "Workflow administrator", WORKFLOW_ADMINISTRATOR)
    other = person(world, "other", world.a.id, {world.a.id: "viewer"})

    with pytest.raises(PlaceRoleNotFoundError):
        grant_places(
            world,
            world.a.id,
            other,
            [{"scope": "project", "id": world.a.project, "role": role_of_b}],
        )
    with pytest.raises(PlaceRoleNotFoundError):
        scoped_roles_port(world).save_place_role(
            world.b.id, role_of_a, label="Taken over", permissions=[], created_by="b-admin"
        )
    # Acting in B, the freelancer is B's viewer only.
    browser = client(world, cookie=session(world, freelancer, world.b.id))
    assert _draft(browser, world.b.project).status_code == 403
    assert [item["key"] for item in scoped_roles_port(world).list_place_roles(world.b.id)] == [
        role_of_b
    ]


def test_an_administrator_is_never_given_a_place_role(world: World) -> None:
    owner = person(world, "owner", world.a.id, {world.a.id: "admin"})
    role = place_role(world, world.a.id, "Read only", ["projects.read", "jobs.read"])

    with pytest.raises(ScopedRoleGrantInvalidError, match="administrator"):
        grant_places(
            world, world.a.id, owner, [{"scope": "project", "id": world.a.project, "role": role}]
        )


def test_a_role_still_granted_cannot_be_deleted(world: World) -> None:
    freelancer, role = _freelancer(world)
    port = scoped_roles_port(world)

    with pytest.raises(PlaceRoleInvalidError, match="still given"):
        port.delete_place_role(world.a.id, role, created_by="owner")
    port.lift_limit(world.a.id, freelancer, created_by="owner")
    port.delete_place_role(world.a.id, role, created_by="owner")
    assert port.list_place_roles(world.a.id) == []


def test_the_grants_list_names_the_whole_account_and_the_role(world: World) -> None:
    freelancer, role = _freelancer(world)

    grants = scoped_roles_port(world).list_grants(world.a.id, user_id=freelancer)

    assert {(item["scope"], item["role"]) for item in grants} == {
        ("account", "viewer"),
        ("project", role),
    }


def test_a_failed_grant_read_fails_closed(world: World) -> None:
    world.place_roles_accounts = {world.a.id}
    freelancer, _role = _freelancer(world)
    browser = client(world, cookie=session(world, freelancer, world.a.id))
    world.conn.execute(
        "ALTER TABLE public.scoped_role_users RENAME COLUMN account_role_id TO account_role_gone"
    )

    response = _draft(browser, world.a.project)

    assert response.status_code == 503
