"""Place roles and the place-level ceiling (ADR 0076 section 8c).

Pure checks of the permission classes, the per-place computation, the routes a
place role may reach, the fail-closed entitlement check, the place role validation
and the migration. The scenarios on a real database are in
``tests/db/test_place_roles_postgres.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.application.auth.auth_http_runtime import _place_roles_enabled, entitled_place_roles
from core.application.auth.effective_permissions import place_role_cap
from core.application.auth.permissions import (
    ACCOUNT_LEVEL_PERMISSION_KEYS,
    ALL_PERMISSION_KEYS,
    OPERATOR_PERMISSIONS,
    PLACE_LEVEL_PERMISSION_KEYS,
    VIEWER_PERMISSIONS,
)
from core.application.auth.place_role_ports import (
    PlaceRoleInvalidError,
    is_place_role_key,
    permission_catalogue,
    place_role_permission_keys,
    save_place_role,
)
from core.application.auth.project_scope_limit import (
    place_only_route_allowed,
    principal_places_payload,
    scoped_places,
)
from core.application.auth.scoped_assignments import PLACE_ROLES_FEATURE, ScopeLimit
from core.application.tooling.db import migration_runner, upgrade_db
from core.entrypoints.api.app_bootstrap import _user_summary
from core.infrastructure.db.schema_contract_catalog import (
    _REQUIRED_RUNTIME_INDEX_DEFINITIONS,
    REQUIRED_RUNTIME_COLUMNS,
    REQUIRED_RUNTIME_INDEXES,
)
from core.infrastructure.db.schema_state import canonical_schema_fingerprint, split_sql_statements

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = "20261128090000_place_roles.sql"
SLICES = ROOT / "infra" / "docker" / "source-slices"

WORKSPACE = "11111111-1111-4111-8111-111111111111"
PROJECT_X = "22222222-2222-4222-8222-222222222222"
PROJECT_Y = "33333333-3333-4333-8333-333333333333"
ADMINISTER = "place_" + "a" * 32
STORED = {"viewer": VIEWER_PERMISSIONS, "operator": OPERATOR_PERMISSIONS}
WORKFLOW_ADMINISTRATOR = frozenset(
    {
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
    }
)


# --- the two classes ----------------------------------------------------------------------


def test_every_permission_is_of_exactly_one_class() -> None:
    assert PLACE_LEVEL_PERMISSION_KEYS | ACCOUNT_LEVEL_PERMISSION_KEYS == ALL_PERMISSION_KEYS
    assert not PLACE_LEVEL_PERMISSION_KEYS & ACCOUNT_LEVEL_PERMISSION_KEYS


def test_the_account_level_permissions_are_the_people_settings_and_secret_catalogue() -> None:
    assert {
        "account.self",
        "account.profile.write",
        "platform.read",
        "platform.manage",
        "users.manage",
        "settings.manage",
        "extensions.manage",
        "secrets.value.write",
        "secrets.delete",
        "secrets.approve",
    } == ACCOUNT_LEVEL_PERMISSION_KEYS
    assert WORKFLOW_ADMINISTRATOR <= PLACE_LEVEL_PERMISSION_KEYS
    assert {"workspaces.manage", "projects.write", "jobs.manage"} <= PLACE_LEVEL_PERMISSION_KEYS


def test_the_catalogue_view_names_area_and_class() -> None:
    by_key = {item["key"]: item for item in permission_catalogue()}

    assert by_key["workflows.manage"] == {
        "key": "workflows.manage",
        "area": "workflows",
        "description": by_key["workflows.manage"]["description"],
        "place_level": True,
    }
    assert by_key["users.manage"]["place_level"] is False
    assert set(by_key) == ALL_PERMISSION_KEYS


# --- the ceiling ----------------------------------------------------------------------------


def _limit() -> ScopeLimit:
    """Viewer on the whole account (folded into the workspace), a place role on project X."""
    return ScopeLimit(
        project_roles={PROJECT_X: frozenset({ADMINISTER})},
        workspace_roles={WORKSPACE: frozenset({"viewer"})},
        project_workspaces={PROJECT_X: WORKSPACE, PROJECT_Y: WORKSPACE},
        account_roles=frozenset({"viewer"}),
        place_role_permissions={ADMINISTER: WORKFLOW_ADMINISTRATOR | {"users.manage"}},
    )


def test_with_the_feature_a_place_role_reaches_above_the_own_role_in_its_place_only() -> None:
    places = scoped_places(
        VIEWER_PERMISSIONS, _limit(), STORED, place_role_cap=PLACE_LEVEL_PERMISSION_KEYS
    )

    assert places.project_permissions[PROJECT_X] == WORKFLOW_ADMINISTRATOR
    assert places.project_permissions[PROJECT_Y] == VIEWER_PERMISSIONS
    assert places.place_only_permissions == WORKFLOW_ADMINISTRATOR - VIEWER_PERMISSIONS
    # An account-level key stored in a place role is never held anywhere.
    assert "users.manage" not in places.project_permissions[PROJECT_X]
    assert principal_places_payload(places)["place_only_permissions"] == sorted(
        WORKFLOW_ADMINISTRATOR - VIEWER_PERMISSIONS
    )


def test_without_the_feature_a_place_role_is_capped_like_a_system_role() -> None:
    places = scoped_places(VIEWER_PERMISSIONS, _limit(), STORED)

    assert places.project_permissions[PROJECT_X] == WORKFLOW_ADMINISTRATOR & VIEWER_PERMISSIONS
    assert places.place_only_permissions == frozenset()


def test_a_system_role_grant_is_still_capped_by_the_own_role() -> None:
    limit = ScopeLimit(
        project_roles={PROJECT_X: frozenset({"operator"})},
        project_workspaces={PROJECT_X: WORKSPACE},
    )

    places = scoped_places(
        VIEWER_PERMISSIONS, limit, STORED, place_role_cap=PLACE_LEVEL_PERMISSION_KEYS
    )

    assert places.project_permissions[PROJECT_X] == VIEWER_PERMISSIONS
    assert places.place_only_permissions == frozenset()


def test_a_personal_token_reaches_only_what_its_scopes_grant() -> None:
    reader = {"auth_source": "pat", "principal_type": "viewer", "scopes": ["read:*"]}

    cap = place_role_cap(reader)

    assert "workflows.manage" not in cap
    assert "jobs.read" in cap
    assert cap <= PLACE_LEVEL_PERMISSION_KEYS
    assert place_role_cap({"auth_source": "machine"}) == frozenset()
    assert place_role_cap({"auth_source": "local", "principal_type": "viewer"}) == (
        PLACE_LEVEL_PERMISSION_KEYS
    )


# --- the routes ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "allowed"),
    [
        ("POST", f"/api/projects/{PROJECT_X}/workflow-authoring/drafts", True),
        ("POST", f"/api/projects/{PROJECT_Y}/workflow-authoring/drafts", True),  # checked next
        ("POST", "/api/workflows/invoices/run", True),  # its service checks the project
        ("PUT", "/api/workflows/invoices", False),  # an account-wide definition
        ("POST", "/api/agents", False),
        ("POST", "/api/projects", False),  # creating a project acts on the account
    ],
)
def test_a_place_only_permission_reaches_only_routes_that_name_their_place(
    method: str, path: str, allowed: bool
) -> None:
    places = scoped_places(
        VIEWER_PERMISSIONS, _limit(), STORED, place_role_cap=PLACE_LEVEL_PERMISSION_KEYS
    )

    permission = "workflows.run" if path.endswith("/run") else "workflows.manage"
    assert place_only_route_allowed(method, path, permission, places) is allowed


def test_an_account_level_or_absent_permission_never_goes_on() -> None:
    places = scoped_places(
        VIEWER_PERMISSIONS, _limit(), STORED, place_role_cap=PLACE_LEVEL_PERMISSION_KEYS
    )

    assert not place_only_route_allowed("GET", "/api/auth/users", "users.manage", places)
    assert not place_only_route_allowed(
        "PUT", f"/api/projects/{PROJECT_X}/x", "users.manage", places
    )
    assert not place_only_route_allowed("POST", f"/api/projects/{PROJECT_X}", None, places)
    assert not place_only_route_allowed(
        "POST", f"/api/projects/{PROJECT_X}/x", "workflows.manage", None
    )


def test_a_workspace_path_goes_on_only_where_its_workspace_holds_the_permission() -> None:
    limit = ScopeLimit(
        workspace_roles={WORKSPACE: frozenset({ADMINISTER})},
        project_workspaces={PROJECT_X: WORKSPACE},
        place_role_permissions={ADMINISTER: frozenset({"workspaces.manage", "projects.read"})},
    )
    places = scoped_places(
        VIEWER_PERMISSIONS, limit, STORED, place_role_cap=PLACE_LEVEL_PERMISSION_KEYS
    )
    other = "44444444-4444-4444-8444-444444444444"

    assert place_only_route_allowed(
        "PATCH", f"/api/workspaces/{WORKSPACE}", "workspaces.manage", places
    )
    assert not place_only_route_allowed(
        "PATCH", f"/api/workspaces/{other}", "workspaces.manage", places
    )
    assert not place_only_route_allowed("POST", "/api/workspaces", "workspaces.manage", places)


# --- the entitlement check fails closed ---------------------------------------------------


def test_the_entitlement_check_fails_closed() -> None:
    def failing(_request, _account):
        raise RuntimeError("entitlement source down")

    assert _place_roles_enabled(None, object(), "acc") is False
    assert _place_roles_enabled(lambda _r, _a: True, object(), "") is False
    assert _place_roles_enabled(failing, object(), "acc") is False
    assert _place_roles_enabled(lambda _r, _a: True, object(), "acc") is True


def test_the_production_check_reads_the_entitlement_service() -> None:
    asked: list[tuple[str, str]] = []

    class _Service:
        def is_entitled(self, account_id: str, feature: str) -> bool:
            asked.append((account_id, feature))
            return account_id == "acc-a"

    container = SimpleNamespace(
        registries={"platform_contracts": {"entitlement_service": _Service()}}
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(runtime_container=container))
    )

    assert entitled_place_roles(request, "acc-a") is True
    assert entitled_place_roles(request, "acc-b") is False
    assert asked == [("acc-a", PLACE_ROLES_FEATURE), ("acc-b", PLACE_ROLES_FEATURE)]
    bare = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    assert entitled_place_roles(bare, "acc-a") is False


# --- place role validation -----------------------------------------------------------------


def test_a_place_role_holds_only_known_place_level_permissions() -> None:
    assert place_role_permission_keys(["jobs.read", "jobs.read", " workflows.run "]) == [
        "jobs.read",
        "workflows.run",
    ]
    with pytest.raises(PlaceRoleInvalidError, match="whole account"):
        place_role_permission_keys(["jobs.read", "users.manage"])
    with pytest.raises(PlaceRoleInvalidError, match="Unknown"):
        place_role_permission_keys(["jobs.everything"])


@pytest.mark.parametrize(
    ("label", "permissions", "message"),
    [
        ("", ["jobs.read"], "needs a name"),
        ("x" * 81, ["jobs.read"], "at most"),
        ("Fine", ["settings.manage"], "whole account"),
    ],
)
def test_saving_a_bad_place_role_is_refused_before_any_write(
    label: str, permissions: list[str], message: str
) -> None:
    with pytest.raises(PlaceRoleInvalidError, match=message):
        save_place_role(None, "acc", None, label=label, description="", permissions=permissions)


def test_place_role_keys_are_cores_own() -> None:
    assert is_place_role_key(ADMINISTER)
    for key in ("admin", "operator", "viewer", "place_", "place_XYZ", ADMINISTER + "0"):
        assert not is_place_role_key(key)


# --- the bootstrap --------------------------------------------------------------------------


def test_the_bootstrap_sends_place_only_permissions_for_a_limited_person_only() -> None:
    unlimited = _user_summary({"id": "u", "roles": ["viewer"], "permissions": ["jobs.read"]})
    limited = _user_summary(
        {
            "id": "u",
            "roles": ["viewer"],
            "project_permissions": {PROJECT_X: ["workflows.manage"]},
            "place_only_permissions": ["workflows.manage"],
        }
    )

    assert unlimited["place_only_permissions"] is None
    assert limited["place_only_permissions"] == ["workflows.manage"]


# --- the migration --------------------------------------------------------------------------


def _normalized(sql: str) -> list[str]:
    statements = []
    for statement in split_sql_statements(sql):
        code = "\n".join(
            line for line in statement.splitlines() if not line.lstrip().startswith("--")
        )
        normalized = " ".join(code.split()).rstrip(";").strip()
        if normalized:
            statements.append(normalized)
    return statements


def _migration_sql() -> str:
    return (ROOT / "db" / "migrations" / MIGRATION).read_text(encoding="utf-8")


def test_the_migration_runs_inside_the_runner_transaction() -> None:
    sql = _migration_sql()

    assert migration_runner.is_valid_migration_filename(MIGRATION)
    assert migration_runner.parse_transactional(sql) is True
    assert migration_runner.find_explicit_transaction_control(sql) == []
    assert upgrade_db.pre_release_migrations([MIGRATION]) == []


def test_every_statement_is_safe_to_run_again() -> None:
    for statement in _normalized(_migration_sql()):
        assert (
            "IF NOT EXISTS" in statement
            or "DROP CONSTRAINT IF EXISTS" in statement
            or ("ADD CONSTRAINT" in statement)
        ), statement


def test_the_migration_makes_the_change_of_the_baseline() -> None:
    baseline = {
        statement
        for path in sorted((ROOT / "db" / "schema").glob("001_schema_part_*.sql"))
        for statement in _normalized(path.read_text(encoding="utf-8"))
    }
    for statement in _normalized(_migration_sql()):
        assert statement in baseline, statement
    block = (ROOT / "db" / "schema" / "001_schema_part_12.sql").read_text(encoding="utf-8")
    assert f"-- End of block: migration {MIGRATION}." in block


def test_a_place_role_is_never_a_system_role_and_its_name_is_unique_per_account() -> None:
    joined = "\n".join(_normalized(_migration_sql()))

    assert "CHECK ((account_id IS NULL) OR (NOT is_system))" in joined
    assert (
        "REFERENCES public.accounts(id) ON DELETE CASCADE" in joined
        and "REFERENCES public.roles(id) ON DELETE SET NULL" in joined
    )
    assert ("roles", "account_id") in REQUIRED_RUNTIME_COLUMNS
    assert ("scoped_role_users", "account_role_id") in REQUIRED_RUNTIME_COLUMNS
    assert "ux_roles_account_label" in REQUIRED_RUNTIME_INDEXES
    assert _REQUIRED_RUNTIME_INDEX_DEFINITIONS["ux_roles_account_label"][2] == (
        "(account_id, lower(label))"
    )


def test_the_migration_and_the_baseline_are_recorded() -> None:
    manifest = json.loads((ROOT / "db" / "released_migrations.json").read_text(encoding="utf-8"))

    assert manifest["migrations"][MIGRATION] == migration_runner.migration_checksum(
        _migration_sql()
    )
    assert manifest["baseline_schema_fingerprint"] == canonical_schema_fingerprint(ROOT)


def test_every_source_slice_ships_the_migration_and_the_port() -> None:
    for name in ("app.json", "compact.json", "control.json", "worker.json"):
        payload = json.loads((SLICES / name).read_text(encoding="utf-8"))
        paths = {str(item.get("path")) for item in payload.get("package_data_paths") or ()}
        assert f"db/migrations/{MIGRATION}" in paths, name
    for name in ("app.json", "compact.json"):
        text = (SLICES / name).read_text(encoding="utf-8")
        assert "core/application/auth/place_role_ports.py" in text, name


# --- a stored secret chosen in a place -------------------------------------------------------


def _limited_viewer(held: frozenset[str]) -> SimpleNamespace:
    return SimpleNamespace(
        auth_source="local",
        principal_type="viewer",
        permissions=VIEWER_PERMISSIONS,
        project_permissions={PROJECT_X: held, PROJECT_Y: VIEWER_PERMISSIONS},
        workflow_permissions={},
        project_workflow_ids={},
    )


def test_choosing_a_stored_secret_follows_the_place_role_in_its_project_only() -> None:
    from core.application.management.errors import ServiceForbiddenError
    from core.application.secrets.authority import require_secret_bind

    scope = _limited_viewer(VIEWER_PERMISSIONS | {"secrets.bind"})

    require_secret_bind(scope, project_id=PROJECT_X, workflow_id="invoices")
    for project in (PROJECT_Y, None):
        with pytest.raises(ServiceForbiddenError):
            require_secret_bind(scope, project_id=project)
    # Without a limit the person's own role decides, as before.
    unlimited = SimpleNamespace(
        auth_source="local", principal_type="viewer", permissions=VIEWER_PERMISSIONS
    )
    with pytest.raises(ServiceForbiddenError):
        require_secret_bind(unlimited, project_id=PROJECT_X)
