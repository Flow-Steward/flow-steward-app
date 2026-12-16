"""Place roles and the place-level ceiling on the disposable audit database (ADR 0076 §8c).

A freelancer is a viewer in company A and a workflow operator in one project of A.
Requests go through Core's authentication middleware and auth routes (see
``tests/db/_companies.py``); every test runs in a transaction that is rolled back.

A request the middleware refuses never reaches a probe route, so no scope is
recorded for it: the scope is read through the project listing instead.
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

WORKFLOW_OPERATOR = [
    "workflows.read",
    "workflows.run",
    "jobs.read",
    "jobs.write",
    "reports.read",
    "reports.write",
    "extensions.use",
    "secrets.read",
    "projects.read",
    "approvals.decide",
    "notify.read",
    "notify.dispatch",
]
#: Keys that act on what several places share; written into a role past the port.
SHARED = ["projects.write", "secrets.bind", "users.manage", "registry.manage"]
OWN_ROLE_REFUSALS = {"Admin role required", "Operator role required"}


@pytest.fixture
def world(disposable_db, disposable_db_conn) -> Iterator[World]:
    with companies_world(disposable_db.dsn, disposable_db_conn) as built:
        yield built


def _freelancer(world: World) -> tuple[str, str]:
    """A viewer of A (and of B) who operates the workflows of A's first project."""
    freelancer = person(
        world, "freelancer", world.a.id, {world.a.id: "viewer", world.b.id: "viewer"}
    )
    role = place_role(world, world.a.id, "Workflow operator", WORKFLOW_OPERATOR)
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


def _run(browser, world: World, project_id: str):
    return browser.post(f"/api/workflows/{world.workflow}/run", json={"project_id": project_id})


def _scope_of(browser):
    listed = browser.get("/api/projects")
    assert listed.status_code == 200, listed.text
    return last_scope(browser)


def _refused_by_own_role(response) -> None:
    """Refused by the person's own role before any place is looked at."""
    assert response.status_code == 403, response.text
    assert response.json()["error"] in OWN_ROLE_REFUSALS, response.text


def test_a_viewer_runs_workflows_in_one_project_only(world: World) -> None:
    world.place_roles_accounts = {world.a.id}
    freelancer, _role = _freelancer(world)
    owner = person(world, "owner", world.a.id, {world.a.id: "admin"})
    browser = client(world, cookie=session(world, freelancer, world.a.id))

    started = _run(browser, world, world.a.project)
    assert started.status_code == 200, started.text
    scope = _scope_of(browser)
    assert "workflows.run" in scope.project_permissions[world.a.project]
    assert scope.project_permissions[world.a.second_project] <= VIEWER_PERMISSIONS
    assert not (scope.project_permissions[world.a.project] & ACCOUNT_LEVEL_PERMISSION_KEYS)
    # Every project of the company stays visible through the whole-account viewer grant.
    assert set(browser.get("/api/projects").json()["projects"]) == {
        world.a.project,
        world.a.second_project,
    }

    # The other project: the run service refuses it for the place.
    assert _run(browser, world, world.a.second_project).status_code == 403
    # A draft, an account-wide definition, the people and the owner stay own-role.
    _refused_by_own_role(
        browser.post(f"/api/projects/{world.a.project}/workflow-authoring/drafts", json={})
    )
    _refused_by_own_role(browser.put(f"/api/workflows/{world.workflow}", json={}))
    _refused_by_own_role(browser.get("/api/auth/users"))
    _refused_by_own_role(browser.put(f"/api/auth/users/{owner}", json={"role": "viewer"}))


@pytest.mark.parametrize(
    ("method", "suffix"),
    [
        # H2: restoring a revision (workflow links, policy, providers, workspace).
        ("POST", "/history/1/restore"),
        # M1: the project itself (data connections, model providers).
        ("PUT", ""),
        # M2: hooks and connection slots of a workflow shared with other projects.
        ("POST", "/workflows/{workflow}/hooks/h/bind"),
        ("POST", "/workflows/{workflow}/hooks/h/create-and-bind"),
        ("PUT", "/workflows/{workflow}/connection-slots/s"),
        # H1: which stored secret a shared workflow's input or a connection uses.
        ("PUT", "/workflows/{workflow}/secret-bindings/api_key"),
        ("DELETE", "/workflows/{workflow}/secret-bindings/api_key"),
        ("PUT", "/connections/c/secret-bindings/token"),
        ("POST", "/workflow-imports"),
    ],
)
def test_shared_configuration_is_never_lifted_by_a_place_role(
    world: World, method: str, suffix: str
) -> None:
    world.place_roles_accounts = {world.a.id}
    freelancer, role = _freelancer(world)
    # Keys written into the role past the port: they are never held in a place.
    for key in SHARED:
        world.conn.execute(
            """INSERT INTO role_permissions (role_id, permission_key)
               SELECT id, %s FROM roles WHERE key = %s""",
            (key, role),
        )
    browser = client(world, cookie=session(world, freelancer, world.a.id))
    path = f"/api/projects/{world.a.project}{suffix.format(workflow=world.workflow)}"

    _refused_by_own_role(browser.request(method, path, json={}))
    assert not set(SHARED) & _scope_of(browser).project_permissions[world.a.project]


def test_changing_the_role_changes_what_its_holders_may_do(world: World) -> None:
    world.place_roles_accounts = {world.a.id}
    freelancer, role = _freelancer(world)
    browser = client(world, cookie=session(world, freelancer, world.a.id))
    assert _run(browser, world, world.a.project).status_code == 200

    scoped_roles_port(world).save_place_role(
        world.a.id,
        role,
        label="Workflow operator",
        permissions=[key for key in WORKFLOW_OPERATOR if key != "workflows.run"],
        created_by="owner",
    )

    _refused_by_own_role(_run(browser, world, world.a.project))
    assert "workflows.run" not in _scope_of(browser).project_permissions[world.a.project]
    audit = world.conn.execute(
        """SELECT count(*) FROM platform_action_log
            WHERE action_type = 'auth_place_role_save' AND result->>'key' = %s""",
        (role,),
    ).fetchone()[0]
    assert audit == 2


def test_a_shared_permission_cannot_be_put_in_a_place_role(world: World) -> None:
    port = scoped_roles_port(world)
    for key in (*SHARED, "settings.manage", "secrets.delete", "account.self", "jobs.manage"):
        with pytest.raises(PlaceRoleInvalidError, match="whole account"):
            port.save_place_role(
                world.a.id, None, label=f"Role {key}", permissions=[key], created_by="owner"
            )
    assert port.list_place_roles(world.a.id) == []


def test_without_the_feature_a_place_role_stays_under_the_own_role(world: World) -> None:
    freelancer, _role = _freelancer(world)
    world.place_roles_accounts = set()
    browser = client(world, cookie=session(world, freelancer, world.a.id))

    _refused_by_own_role(_run(browser, world, world.a.project))
    assert _scope_of(browser).project_permissions[world.a.project] <= VIEWER_PERMISSIONS


def test_a_failing_entitlement_check_narrows(world: World) -> None:
    freelancer, _role = _freelancer(world)
    world.place_roles_accounts = None
    browser = client(world, cookie=session(world, freelancer, world.a.id))

    _refused_by_own_role(_run(browser, world, world.a.project))
    assert _scope_of(browser).project_permissions[world.a.project] <= VIEWER_PERMISSIONS


def test_a_personal_token_keeps_its_scopes(world: World) -> None:
    world.place_roles_accounts = {world.a.id}
    freelancer, _role = _freelancer(world)
    api = client(world, bearer=personal_token(world, freelancer, world.a.id))

    assert _run(api, world, world.a.project).status_code == 200
    assert _run(api, world, world.a.second_project).status_code == 403
    assert api.get("/api/auth/users").status_code == 403


def test_another_company_neither_lends_its_role_nor_sees_the_grant(world: World) -> None:
    world.place_roles_accounts = {world.a.id, world.b.id}
    freelancer, role_of_a = _freelancer(world)
    role_of_b = place_role(world, world.b.id, "Workflow operator", WORKFLOW_OPERATOR)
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
    _refused_by_own_role(_run(browser, world, world.b.project))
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

    response = _run(browser, world, world.a.project)

    assert response.status_code == 503


def test_a_stored_extension_details_read_leaves_place_roles_with_the_migration(
    world: World,
) -> None:
    """extensions.read is account level (ADR 0076 §8c, 2026-12-16)."""
    from pathlib import Path

    world.place_roles_accounts = {world.a.id}
    freelancer, role = _freelancer(world)
    # Saved before extensions.read became account level: past the port today.
    world.conn.execute(
        """INSERT INTO role_permissions (role_id, permission_key)
           SELECT id, 'extensions.read' FROM roles WHERE key = %s""",
        (role,),
    )
    browser = client(world, cookie=session(world, freelancer, world.a.id))
    # Never held in the place, whatever the row says.
    assert "extensions.read" not in _scope_of(browser).project_permissions[world.a.project]
    port = scoped_roles_port(world)
    stored = next(item for item in port.list_place_roles(world.a.id) if item["key"] == role)
    with pytest.raises(PlaceRoleInvalidError, match="whole account"):
        port.save_place_role(
            world.a.id,
            role,
            label="Workflow operator",
            permissions=stored["permissions"],
            created_by="owner",
        )

    migration = Path(__file__).resolve().parents[2] / (
        "db/migrations/20261216120000_place_roles_without_extension_details.sql"
    )
    world.conn.execute(migration.read_text(encoding="utf-8"))
    world.conn.execute(migration.read_text(encoding="utf-8"))

    stored = next(item for item in port.list_place_roles(world.a.id) if item["key"] == role)
    assert sorted(stored["permissions"]) == sorted(WORKFLOW_OPERATOR)
    port.save_place_role(
        world.a.id,
        role,
        label="Workflow operator",
        permissions=stored["permissions"],
        created_by="owner",
    )
    # The system roles keep it: an own role still reads an extension's details.
    kept = world.conn.execute(
        """SELECT count(*) FROM role_permissions rp JOIN roles r ON r.id = rp.role_id
            WHERE r.is_system AND rp.permission_key = 'extensions.read'"""
    ).fetchone()[0]
    assert kept >= 2
