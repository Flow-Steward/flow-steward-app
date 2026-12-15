"""A workflow administrator of one project (ADR 0076 §8c) on the disposable audit database.

A freelancer is a viewer in company A and holds a "Workflow administrator" role of a
place in A's first project. The company's workflow is linked to both of A's projects:
it is shared, so it stays with the freelancer's own role. A workflow the freelancer
creates in their project is theirs to change while it is linked only to their places.
Requests go through Core's authentication middleware (``tests/db/_companies.py``). A
route the scenario app does not serve answers 404 once the middleware lets it through,
so 404 means "lifted" and 403 means "refused". Every test runs in a transaction that is
rolled back.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
import pytest

from core.application.auth.workflow_places import WORKFLOW_PLACES_LOCK, WORKFLOW_SHARED_MESSAGE
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceNotFoundError,
)
from core.application.secrets import repository
from core.application.secrets.service import SecretCatalogService
from core.application.secrets.service_project_secrets import (
    FOREIGN_SECRET_MESSAGE,
    SECRET_USED_ELSEWHERE_MESSAGE,
)
from tests.db._companies import (
    World,
    client,
    companies_world,
    grant_places,
    last_scope,
    person,
    place_role,
    session,
)

WORKFLOW_ADMINISTRATOR = [
    "workflows.read",
    "workflows.run",
    "workflows.manage",
    "jobs.read",
    "jobs.write",
    "reports.read",
    "reports.write",
    "approvals.decide",
    "extensions.use",
    "secrets.read",
    "secrets.project.manage",
    "projects.read",
]
OWN_ROLE_REFUSALS = {"Admin role required", "Operator role required"}
#: Changes a place role may make to a workflow of its places (path suffix, method).
WORKFLOW_EDITS = [
    ("PATCH", ""),
    ("DELETE", ""),
    ("PATCH", "/toggle"),
    ("POST", "/changes"),
    ("POST", "/edit-session/apply"),
    ("POST", "/restore"),
    ("PUT", "/canvas-layout"),
    ("PUT", "/annotations/n1"),
    ("GET", ""),
    ("GET", "/history"),
]


@pytest.fixture
def world(disposable_db, disposable_db_conn, monkeypatch) -> Iterator[World]:
    monkeypatch.setenv("ENCRYPTION_KEY", "unit-test-encryption-key")
    with companies_world(disposable_db.dsn, disposable_db_conn) as built:
        conn = built.conn

        @contextmanager
        def transaction(self) -> Iterator[Any]:
            with conn.transaction(), conn.cursor() as cur:
                yield conn, cur

        monkeypatch.setattr(SecretCatalogService, "_transaction", transaction)
        built.place_roles_accounts = {built.a.id}
        yield built


def _admin(world: World) -> str:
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
    return freelancer


def _create(browser, project_id: str, workflow_id: str | None = None):
    key = workflow_id or f"own_{uuid.uuid4().hex[:8]}"
    return browser.post("/api/workflows", json={"workflow_id": key, "project_id": project_id}), key


def _refused_shared(response) -> None:
    assert response.status_code == 403, response.text
    assert response.json()["error"] == WORKFLOW_SHARED_MESSAGE


def _scope_of(browser):
    assert browser.get("/api/projects").status_code == 200
    return last_scope(browser)


# --- workflows -------------------------------------------------------------------------------


def test_a_place_administrator_builds_and_changes_a_workflow_of_their_project(world: World) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))

    created, own = _create(browser, world.a.project)
    assert created.status_code == 200, created.text
    changed = browser.put(f"/api/workflows/{own}", json={})
    assert changed.status_code == 200, changed.text
    for method, suffix in WORKFLOW_EDITS:
        response = browser.request(method, f"/api/workflows/{own}{suffix}", json={})
        assert response.status_code != 403, (method, suffix, response.text)


def test_a_shared_workflow_is_refused_for_every_change(world: World) -> None:
    # The company workflow is linked to both of A's projects; the freelancer has one.
    browser = client(world, cookie=session(world, _admin(world), world.a.id))

    _refused_shared(browser.put(f"/api/workflows/{world.workflow}", json={}))
    for method, suffix in WORKFLOW_EDITS:
        _refused_shared(
            browser.request(method, f"/api/workflows/{world.workflow}{suffix}", json={})
        )


def test_a_workflow_linked_to_a_foreign_project_falls_back_to_the_own_role(world: World) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))
    _created, own = _create(browser, world.a.project)
    assert browser.put(f"/api/workflows/{own}", json={}).status_code == 200

    # An administrator links it to the second project as well.
    world.conn.execute(
        "INSERT INTO project_workflows (project_id, workflow_id) VALUES (%s, %s)",
        (world.a.second_project, own),
    )

    _refused_shared(browser.put(f"/api/workflows/{own}", json={}))


def test_an_unlinked_workflow_is_nobodys_place(world: World) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))
    _created, own = _create(browser, world.a.project)
    world.conn.execute(
        "UPDATE project_workflows SET deleted_at = now() WHERE workflow_id = %s", (own,)
    )

    _refused_shared(browser.put(f"/api/workflows/{own}", json={}))


def test_creating_needs_a_project_of_the_places(world: World) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))

    elsewhere, _key = _create(browser, world.a.second_project)
    assert elsewhere.status_code == 403
    nowhere = browser.post("/api/workflows", json={"workflow_id": "orphan"})
    assert nowhere.status_code == 403
    other_company, _key = _create(browser, world.b.project)
    assert other_company.status_code == 403


@pytest.mark.parametrize(
    ("method", "suffix"),
    [
        # Linking, hooks, slots and imports stay with the own role.
        ("POST", "/workflows/{own}/hooks/h/bind"),
        ("POST", "/workflows/{own}/hooks/h/create-and-bind"),
        ("PUT", "/workflows/{own}/connection-slots/s"),
        ("POST", "/workflow-imports"),
        ("PUT", ""),
        ("POST", "/history/1/restore"),
    ],
)
def test_links_hooks_slots_and_imports_stay_with_the_own_role(
    world: World, method: str, suffix: str
) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))
    _created, own = _create(browser, world.a.project)

    for project in (world.a.project, world.a.second_project):
        response = browser.request(
            method, f"/api/projects/{project}{suffix.format(own=own)}", json={}
        )
        assert response.status_code == 403, response.text
        assert response.json()["error"] in OWN_ROLE_REFUSALS


def test_secret_defaults_clones_and_test_runs_stay_with_the_own_role(world: World) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))
    _created, own = _create(browser, world.a.project)

    for method, suffix in (
        ("PUT", "/inputs/api_key/secret"),
        ("POST", "/clone"),
        ("POST", "/test-run"),
        ("POST", "/groups/g/convert-to-child"),
    ):
        response = browser.request(method, f"/api/workflows/{own}{suffix}", json={})
        assert response.status_code == 403, (suffix, response.text)
        assert response.json()["error"] in OWN_ROLE_REFUSALS


def test_without_the_feature_or_in_another_company_the_own_role_decides(world: World) -> None:
    freelancer = _admin(world)
    browser = client(world, cookie=session(world, freelancer, world.a.id))
    _created, own = _create(browser, world.a.project)

    world.place_roles_accounts = set()
    refused = browser.put(f"/api/workflows/{own}", json={})
    assert refused.status_code == 403
    assert refused.json()["error"] in OWN_ROLE_REFUSALS

    world.place_roles_accounts = {world.a.id, world.b.id}
    in_b = client(world, cookie=session(world, freelancer, world.b.id))
    assert in_b.put(f"/api/workflows/{own}", json={}).status_code == 403
    assert _create(in_b, world.b.project)[0].status_code == 403


def test_a_failing_places_check_fails_closed(world: World) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))
    _created, own = _create(browser, world.a.project)
    world.conn.execute("ALTER TABLE public.project_workflows RENAME COLUMN deleted_at TO gone")

    assert browser.put(f"/api/workflows/{own}", json={}).status_code == 503


def test_a_new_link_waits_for_a_change_in_progress_and_then_fails_closed(
    world: World, disposable_db
) -> None:
    from core.application.auth.workflow_places import lock_workflow_places

    # The scenario's rows are uncommitted in the test transaction, so the second
    # session links into a table of its own that carries the same trigger function.
    workflow = f"probe_{uuid.uuid4().hex[:8]}"
    key = (WORKFLOW_PLACES_LOCK, f"{world.a.id}/{workflow}")
    # A change in progress holds the workflow's places lock (shared) until it ends.
    with world.conn.cursor() as cur:
        lock_workflow_places(cur, world.a.id, workflow)
    with psycopg.connect(disposable_db.dsn) as other:
        other.execute("CREATE TEMP TABLE links (LIKE public.project_workflows INCLUDING DEFAULTS)")
        other.execute(
            """CREATE TRIGGER links_places_lock BEFORE INSERT OR UPDATE ON links
               FOR EACH ROW EXECUTE FUNCTION public.project_workflows_lock_places()"""
        )
        other.commit()
        deleted = """INSERT INTO links (project_id, workflow_id, account_id, deleted_at)
                     VALUES (gen_random_uuid(), %s, %s, now())"""
        live = """INSERT INTO links (project_id, workflow_id, account_id)
                  VALUES (gen_random_uuid(), %s, %s)"""
        # Another check of the same workflow does not wait: the lock is shared.
        held = other.execute(
            "SELECT pg_try_advisory_xact_lock_shared(hashtext(%s), hashtext(%s))", key
        ).fetchone()
        assert held == (True,)
        other.rollback()
        # A deleted link only narrows: no lock.
        other.execute(deleted, (workflow, world.a.id))
        # A live link waits for the change, then fails closed.
        with pytest.raises(psycopg.errors.LockNotAvailable):
            other.execute(live, (workflow, world.a.id))
        other.rollback()
        # Bringing a deleted link back makes it live again: it must take the lock too.
        other.execute(deleted, (workflow, world.a.id))
        with pytest.raises(psycopg.errors.LockNotAvailable):
            other.execute("UPDATE links SET deleted_at = NULL")
        other.rollback()


# --- a project's own secrets ----------------------------------------------------------------


def _service() -> SecretCatalogService:
    return SecretCatalogService(lambda: object(), encrypt=lambda value: f"enc:{value}")


def _company_secret(world: World) -> str:
    with world.conn.cursor() as cur:
        row = repository.insert_secret(
            cur, account_id=world.a.id, name="Company key", description="", actor="admin"
        )
    return str(row["id"])


def test_a_place_administrator_keeps_the_secrets_of_their_project(world: World) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))
    scope = _scope_of(browser)
    service = _service()

    created = service.create_project_secret(world.a.project, scope, name="API key", value="v1")
    assert created["project_id"] == world.a.project
    service.replace_project_secret_value(world.a.project, created["id"], scope, value="v2")
    listed = service.list_project_secrets(world.a.project, scope)
    assert [item["id"] for item in listed] == [created["id"]]

    with pytest.raises(ServiceForbiddenError):
        service.create_project_secret(world.a.second_project, scope, name="X", value="v")
    # Another project's or the company's secret is not this project's.
    company = _company_secret(world)
    with pytest.raises(ServiceNotFoundError):
        service.replace_project_secret_value(world.a.project, company, scope, value="v")
    service.delete_project_secret(world.a.project, created["id"], scope)
    assert service.list_project_secrets(world.a.project, scope) == []


def test_choosing_a_secret_follows_its_owner_and_the_workflow_places(world: World) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))
    _created, own = _create(browser, world.a.project)
    scope = _scope_of(browser)
    service = _service()
    mine = service.create_project_secret(world.a.project, scope, name="Mine", value="v")["id"]
    company = _company_secret(world)
    with world.conn.cursor() as cur:
        other = repository.insert_secret(
            cur,
            account_id=world.a.id,
            name="Payroll key",
            description="",
            actor="admin",
            project_id=world.a.second_project,
        )["id"]

    places = service._place_choice(scope, world.a.project, own)
    assert places == {world.a.project}
    with world.conn.transaction(), world.conn.cursor() as cur:
        service._check_place_choice(cur, scope, places, own, mine)
    for secret in (company, other):
        with (
            pytest.raises(ServiceForbiddenError, match=FOREIGN_SECRET_MESSAGE),
            world.conn.transaction(),
            world.conn.cursor() as cur,
        ):
            service._check_place_choice(cur, scope, places, own, secret)
    # The shared company workflow: refused even with the project's own secret.
    shared = service._place_choice(scope, world.a.project, world.workflow)
    with (
        pytest.raises(ServiceForbiddenError, match="outside your places"),
        world.conn.transaction(),
        world.conn.cursor() as cur,
    ):
        service._check_place_choice(cur, scope, shared, world.workflow, mine)
    # In a project outside the places the choice is refused (the own role has no bind).
    with pytest.raises(ServiceForbiddenError):
        service._place_choice(scope, world.a.second_project, own)


def test_a_secret_binding_route_is_lifted_only_for_a_project_of_the_places(world: World) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))
    _created, own = _create(browser, world.a.project)
    path = "/api/projects/{project}/workflows/{workflow}/secret-bindings/api_key"

    lifted = browser.put(path.format(project=world.a.project, workflow=own), json={})
    assert lifted.status_code == 404  # past the middleware; its service re-checks
    for project in (world.a.second_project,):
        refused = browser.put(path.format(project=project, workflow=own), json={})
        assert refused.status_code == 403
    typed = browser.put(path.format(project=world.a.project, workflow=own) + "/value", json={})
    assert typed.status_code == 403
    company = browser.post("/api/secrets", json={"name": "x", "value": "y"})
    assert company.status_code == 403


def _secret_project(world: World, secret_id: str) -> str | None:
    row = world.conn.execute(
        "SELECT project_id::text FROM catalog_secrets WHERE id::text = %s", (secret_id,)
    ).fetchone()
    return row[0] if row else "missing"


def test_a_trashed_projects_secrets_stay_its_own_and_out_of_reach(world: World) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))
    scope = _scope_of(browser)
    service = _service()
    secret = service.create_project_secret(world.a.project, scope, name="Key", value="v")["id"]

    world.conn.execute("UPDATE projects SET deleted_at = now() WHERE id = %s", (world.a.project,))

    assert _secret_project(world, secret) == world.a.project
    with pytest.raises(ServiceNotFoundError):
        service.replace_project_secret_value(world.a.project, secret, scope, value="v2")
    with pytest.raises(ServiceNotFoundError):
        service.delete_project_secret(world.a.project, secret, scope)


def test_a_project_secret_is_handed_to_the_company_when_its_project_is_deleted(
    world: World,
) -> None:
    project = str(uuid.uuid4())
    world.conn.execute(
        """INSERT INTO projects (id, tenant_id, workspace_id, account_id, name, description)
           SELECT %s, p.tenant_id, p.workspace_id, p.account_id, 'Short-lived', ''
             FROM projects AS p WHERE p.id = %s""",
        (project, world.a.project),
    )
    with world.conn.cursor() as cur:
        secret = str(
            repository.insert_secret(
                cur,
                account_id=world.a.id,
                name="Key",
                description="",
                actor="admin",
                project_id=project,
            )["id"]
        )
    # Bound outside its project by an administrator: it must outlive the project.
    world.conn.execute(
        """INSERT INTO catalog_secret_bindings (account_id, secret_id, consumer_kind,
               workflow_id, consumer_project_id, field_name)
           VALUES (%s, %s, 'workflow_input', %s, %s, 'api_key')""",
        (world.a.id, secret, world.workflow, world.a.second_project),
    )

    world.conn.execute("DELETE FROM projects WHERE id = %s", (project,))

    assert _secret_project(world, secret) is None
    bindings = world.conn.execute(
        "SELECT count(*) FROM catalog_secret_bindings WHERE secret_id::text = %s", (secret,)
    ).fetchone()
    assert bindings[0] == 1


def test_a_project_of_another_company_never_owns_a_secret(world: World) -> None:
    with (
        pytest.raises(psycopg.errors.ForeignKeyViolation),
        world.conn.transaction(),
        world.conn.cursor() as cur,
    ):
        repository.insert_secret(
            cur,
            account_id=world.a.id,
            name="Cross",
            description="",
            actor="admin",
            project_id=world.b.project,
        )


def test_a_used_project_secret_is_never_deleted_by_a_role_of_the_place(world: World) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))
    _created, own = _create(browser, world.a.project)
    scope = _scope_of(browser)
    service = _service()
    secret = service.create_project_secret(world.a.project, scope, name="Key", value="v")
    assert "value" not in secret and "storage_ref_key" not in secret
    world.conn.execute(
        """INSERT INTO catalog_secret_bindings (account_id, secret_id, consumer_kind,
               workflow_id, consumer_project_id, field_name)
           VALUES (%s, %s, 'workflow_input', %s, %s, 'api_key')""",
        (world.a.id, secret["id"], own, world.a.project),
    )

    with pytest.raises(ServiceConflictError):
        service.delete_project_secret(world.a.project, secret["id"], scope)
    assert _secret_project(world, secret["id"]) == world.a.project
    for item in service.list_project_secrets(world.a.project, scope):
        assert "value" not in item and "storage_ref_key" not in item


def test_a_value_used_outside_the_places_is_changed_only_by_an_administrator(
    world: World,
) -> None:
    browser = client(world, cookie=session(world, _admin(world), world.a.id))
    _created, own = _create(browser, world.a.project)
    scope = _scope_of(browser)
    service = _service()
    secret = service.create_project_secret(world.a.project, scope, name="Key", value="v")["id"]
    bind = """INSERT INTO catalog_secret_bindings (account_id, secret_id, consumer_kind,
                  workflow_id, consumer_project_id, field_name)
              VALUES (%s, %s, 'workflow_input', %s, %s, %s)"""

    # Used by the person's own workflow only: theirs to change.
    world.conn.execute(bind, (world.a.id, secret, own, world.a.project, "api_key"))
    service.replace_project_secret_value(world.a.project, secret, scope, value="v2")

    # An administrator also binds it to the company workflow, shared with a project
    # outside the places: a new value would reach that project.
    world.conn.execute(bind, (world.a.id, secret, world.workflow, world.a.project, "api_key"))
    with pytest.raises(ServiceForbiddenError, match=SECRET_USED_ELSEWHERE_MESSAGE):
        service.replace_project_secret_value(world.a.project, secret, scope, value="v3")
