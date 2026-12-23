"""Place roles and the place-level ceiling (ADR 0076 section 8c).

Pure checks of the permission classes, the per-place computation, the routes a
place role may reach, the fail-closed entitlement check, the place role validation
and the migration. The scenarios on a real database are in
``tests/db/test_place_roles_postgres.py``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.application.auth.auth_http_place_lift import workflow_lifted_within_places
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
MIGRATION = "20261215130000_place_roles.sql"
SLICES = ROOT / "infra" / "docker" / "source-slices"

WORKSPACE = "11111111-1111-4111-8111-111111111111"
PROJECT_X = "22222222-2222-4222-8222-222222222222"
PROJECT_Y = "33333333-3333-4333-8333-333333333333"
OPERATE = "place_" + "a" * 32
STORED = {"viewer": VIEWER_PERMISSIONS, "operator": OPERATOR_PERMISSIONS}
#: What a "Workflow operator" place role holds.
WORKFLOW_OPERATOR = frozenset(
    {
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
    }
)
#: Keys that act on more than one place, stored in a place role past the port.
NEVER_IN_A_PLACE = frozenset(
    {
        "users.manage",
        "projects.write",
        "secrets.bind",
        "registry.manage",
        "jobs.manage",
        "workspaces.manage",
    }
)


# --- the two classes ----------------------------------------------------------------------


def test_every_permission_is_of_exactly_one_class() -> None:
    assert PLACE_LEVEL_PERMISSION_KEYS | ACCOUNT_LEVEL_PERMISSION_KEYS == ALL_PERMISSION_KEYS
    assert not PLACE_LEVEL_PERMISSION_KEYS & ACCOUNT_LEVEL_PERMISSION_KEYS


def test_only_the_work_in_a_place_and_its_reads_are_place_level() -> None:
    # What several places share (the registry, project or workspace configuration,
    # company secrets, recovering workers) stays with the own role. A workflow and a
    # project's own secrets are place level, within the workflow's places (§8c).
    assert {
        "jobs.read",
        "projects.read",
        "workflows.read",
        "reports.read",
        "notify.read",
        "secrets.read",
        "workflows.run",
        "approvals.decide",
        "jobs.write",
        "reports.write",
        "notify.dispatch",
        "extensions.use",
        # The company sections a workflow is built from, and its extension catalog.
        "extensions.request",
        *COMPANY_SECTION_KEYS,
        "workflows.manage",
        "secrets.project.manage",
    } == PLACE_LEVEL_PERMISSION_KEYS
    assert NEVER_IN_A_PLACE <= ACCOUNT_LEVEL_PERMISSION_KEYS
    # An installed extension is the account's; nothing reads it in a place.
    assert "extensions.read" in ACCOUNT_LEVEL_PERMISSION_KEYS


def test_the_catalogue_view_names_area_and_class() -> None:
    by_key = {item["key"]: item for item in permission_catalogue()}

    assert by_key["workflows.run"] == {
        "key": "workflows.run",
        "area": "workflows",
        "description": by_key["workflows.run"]["description"],
        "place_level": True,
    }
    assert by_key["users.manage"]["place_level"] is False
    assert by_key["secrets.bind"]["place_level"] is False
    assert by_key["workflows.manage"]["place_level"] is True
    assert set(by_key) == ALL_PERMISSION_KEYS


# --- the ceiling ----------------------------------------------------------------------------


def _limit() -> ScopeLimit:
    """Viewer on the whole account (folded into the workspace), a place role on project X."""
    return ScopeLimit(
        project_roles={PROJECT_X: frozenset({OPERATE})},
        workspace_roles={WORKSPACE: frozenset({"viewer"})},
        project_workspaces={PROJECT_X: WORKSPACE, PROJECT_Y: WORKSPACE},
        account_roles=frozenset({"viewer"}),
        place_role_permissions={OPERATE: WORKFLOW_OPERATOR | NEVER_IN_A_PLACE},
    )


def _places():
    return scoped_places(
        VIEWER_PERMISSIONS, _limit(), STORED, place_role_cap=PLACE_LEVEL_PERMISSION_KEYS
    )


def test_with_the_feature_a_place_role_reaches_above_the_own_role_in_its_place_only() -> None:
    places = _places()

    assert places.project_permissions[PROJECT_X] == WORKFLOW_OPERATOR
    assert places.project_permissions[PROJECT_Y] == VIEWER_PERMISSIONS
    assert places.place_only_permissions == WORKFLOW_OPERATOR - VIEWER_PERMISSIONS
    # Keys stored in a place role past the port are never held anywhere.
    assert not places.project_permissions[PROJECT_X] & NEVER_IN_A_PLACE
    assert principal_places_payload(places)["place_only_permissions"] == sorted(
        WORKFLOW_OPERATOR - VIEWER_PERMISSIONS
    )


def test_the_places_name_the_workspace_of_each_reachable_project() -> None:
    # The interface keeps "may do this somewhere" to the selected workspace (item 11).
    places = _places()

    assert places.project_workspace_ids == {PROJECT_X: WORKSPACE, PROJECT_Y: WORKSPACE}
    assert principal_places_payload(places)["project_workspace_ids"] == {
        PROJECT_X: WORKSPACE,
        PROJECT_Y: WORKSPACE,
    }


def test_without_the_feature_a_place_role_is_capped_like_a_system_role() -> None:
    places = scoped_places(VIEWER_PERMISSIONS, _limit(), STORED)

    assert places.project_permissions[PROJECT_X] == WORKFLOW_OPERATOR & VIEWER_PERMISSIONS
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

    assert "workflows.run" not in cap
    assert "jobs.read" in cap
    assert cap <= PLACE_LEVEL_PERMISSION_KEYS
    assert place_role_cap({"auth_source": "machine"}) == frozenset()
    assert place_role_cap({"auth_source": "local", "principal_type": "viewer"}) == (
        PLACE_LEVEL_PERMISSION_KEYS
    )


# --- the routes a place role lifts ----------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "permission", "allowed"),
    [
        ("POST", f"/api/projects/{PROJECT_X}/workflow-preview", "workflows.run", True),
        ("POST", f"/api/projects/{PROJECT_Y}/workflow-preview", "workflows.run", True),
        ("POST", "/api/workflows/invoices/run", "workflows.run", True),
        ("POST", "/api/workflow-runs", "workflows.run", True),
        ("POST", "/api/approvals/thread-1", "approvals.decide", True),
        ("POST", "/api/jobs/job-1/cancel", "jobs.write", True),
        ("POST", "/api/reports/generate", "reports.write", True),
        ("POST", f"/api/projects/{PROJECT_X}/notifications/dispatch", "notify.dispatch", True),
        # Listed routes lift only the permission they are listed with.
        ("POST", f"/api/projects/{PROJECT_X}/workflow-preview", "jobs.write", False),
        ("POST", "/api/jobs/job-1/cancel", "workflows.run", False),
        # A project path is not trusted as a whole.
        ("POST", f"/api/projects/{PROJECT_X}/schedules", "workflows.run", False),
        ("PUT", f"/api/projects/{PROJECT_X}", "workflows.run", False),
        ("POST", f"/api/projects/{PROJECT_X}/history/3/restore", "workflows.run", False),
        ("POST", "/api/projects", "workflows.run", False),
        # A decoded '?' or '#' is never lifted.
        ("POST", f"/api/projects/{PROJECT_X}/workflow-preview?x", "workflows.run", False),
        ("POST", "/api/jobs/job-1#/cancel", "jobs.write", False),
    ],
)
def test_a_place_role_lifts_only_listed_routes_with_their_permission(
    method: str, path: str, permission: str, allowed: bool
) -> None:
    assert bool(place_only_route_allowed(method, path, permission, _places())) is allowed


def test_an_account_level_or_absent_permission_never_goes_on() -> None:
    places = _places()

    for permission in sorted(NEVER_IN_A_PLACE):
        for path in (
            f"/api/projects/{PROJECT_X}",
            f"/api/projects/{PROJECT_X}/workflow-authoring/drafts",
            f"/api/projects/{PROJECT_X}/history/3/restore",
            f"/api/projects/{PROJECT_X}/workflows/w/hooks/h/bind",
            f"/api/workspaces/{WORKSPACE}",
        ):
            assert not place_only_route_allowed("POST", path, permission, places)
    assert not place_only_route_allowed("POST", f"/api/projects/{PROJECT_X}/x", None, places)
    assert not place_only_route_allowed(
        "POST", f"/api/projects/{PROJECT_X}/workflow-preview", "workflows.run", None
    )


def test_the_decoded_router_path_decides_the_lift() -> None:
    from core.application.auth.auth_http_runtime import _decoded_scope_path

    same = SimpleNamespace(scope={"path": "/api/jobs/j/cancel"})
    other = SimpleNamespace(scope={"path": "/api/jobs/j/cancel?/x"})

    assert _decoded_scope_path(same, "/api/jobs/j/cancel") == "/api/jobs/j/cancel"
    assert _decoded_scope_path(other, "/api/jobs/j/cancel") == "?"
    assert _decoded_scope_path(SimpleNamespace(), "/p") == "/p"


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
        ("Fine", ["registry.manage"], "whole account"),
        ("Fine", ["secrets.bind"], "whole account"),
        ("Fine", ["projects.write"], "whole account"),
    ],
)
def test_saving_a_bad_place_role_is_refused_before_any_write(
    label: str, permissions: list[str], message: str
) -> None:
    with pytest.raises(PlaceRoleInvalidError, match=message):
        save_place_role(None, "acc", None, label=label, description="", permissions=permissions)


def test_place_role_keys_are_cores_own() -> None:
    assert is_place_role_key(OPERATE)
    for key in ("admin", "operator", "viewer", "place_", "place_XYZ", OPERATE + "0"):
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


# --- workflows of the person's places and a project's own secrets ---------------------------

WORKFLOW_ADMINISTRATOR = WORKFLOW_OPERATOR | {"workflows.manage", "secrets.project.manage"}


def _admin_places():
    limit = ScopeLimit(
        project_roles={PROJECT_X: frozenset({OPERATE})},
        workspace_roles={WORKSPACE: frozenset({"viewer"})},
        project_workspaces={PROJECT_X: WORKSPACE, PROJECT_Y: WORKSPACE},
        account_roles=frozenset({"viewer"}),
        place_role_permissions={OPERATE: WORKFLOW_ADMINISTRATOR},
    )
    return scoped_places(
        VIEWER_PERMISSIONS, limit, STORED, place_role_cap=PLACE_LEVEL_PERMISSION_KEYS
    )


@pytest.mark.parametrize(
    ("method", "path", "permission", "kind"),
    [
        ("GET", "/api/workflows/invoices", "registry.read", "workflow"),
        ("GET", "/api/workflows/invoices/history/4", "registry.read", "workflow"),
        ("PUT", "/api/workflows/invoices", "workflows.manage", "workflow"),
        ("PATCH", "/api/workflows/invoices/toggle", "workflows.manage", "workflow"),
        ("DELETE", "/api/workflows/invoices", "workflows.manage", "workflow"),
        ("POST", "/api/workflows/invoices/changes", "workflows.manage", "workflow"),
        ("POST", "/api/workflows/invoices/restore", "workflows.manage", "workflow"),
        ("PUT", "/api/workflows/invoices/annotations/n1", "workflows.manage", "workflow"),
        ("POST", "/api/workflows", "workflows.manage", "create"),
        ("GET", "/api/workflows", "registry.read", "list"),
        ("GET", "/api/workflows/meta/agent-skill-pairs", "registry.read", "catalogue"),
        ("POST", f"/api/projects/{PROJECT_X}/secrets", "secrets.project.manage", "project"),
        (
            "PUT",
            f"/api/projects/{PROJECT_X}/workflows/invoices/secret-bindings/api_key",
            "secrets.bind",
            "project",
        ),
        # Not lifted: secret defaults, cloning, test runs, other projects' links, hooks,
        # slots, imports, the registry, the catalogue of workflows, a typed secret
        # value, a company secret.
        ("PUT", "/api/workflows/invoices/inputs/api_key/secret", "workflows.manage", None),
        ("POST", "/api/workflows/invoices/clone", "workflows.manage", None),
        ("POST", "/api/workflows/invoices/test-run", "workflows.manage", "workflow"),
        ("POST", "/api/workflows/invoices/reactions", "workflows.manage", "workflow"),
        ("GET", "/api/workflows/invoices/export-policy", "registry.read", "workflow"),
        ("GET", "/api/workflows/test-runs/t1", "registry.read", "catalogue"),
        ("POST", "/api/workflows/invoices/groups/g/convert-to-child", "workflows.manage", None),
        ("PUT", "/api/workflows/invoices/triggers/webhooks/k", "workflows.manage", None),
        ("GET", "/api/workflows/meta/callable-workflows", "registry.read", "catalogue"),
        ("GET", "/api/workflows/catalog", "registry.read", None),
        ("POST", "/api/workflows/import/apply", "workflows.manage", None),
        (
            "PUT",
            f"/api/projects/{PROJECT_X}/workflows/invoices/secret-bindings/api_key/value",
            "secrets.bind",
            None,
        ),
        ("PUT", f"/api/projects/{PROJECT_X}/connections/c/secret-bindings/f", "secrets.bind", None),
        ("POST", f"/api/projects/{PROJECT_X}/workflows/w/hooks/h/bind", "workflows.manage", None),
        (
            "PUT",
            f"/api/projects/{PROJECT_X}/workflows/w/connection-slots/s",
            "workflows.manage",
            None,
        ),
        ("POST", f"/api/projects/{PROJECT_X}/workflow-imports", "workflows.manage", None),
        # The builder reads a project's workflow links; changing them stays the admin's.
        ("GET", f"/api/projects/{PROJECT_X}/workflows", "workflows.manage", "project"),
        ("PUT", f"/api/projects/{PROJECT_X}/workflows", "workflows.manage", None),
        ("PUT", f"/api/projects/{PROJECT_X}", "projects.write", None),
        ("POST", "/api/agents", "registry.manage", None),
        ("GET", "/api/agents", "registry.manage", "catalogue"),
        ("GET", "/api/agents/a1", "registry.manage", None),
        ("GET", "/api/published-blocks", "registry.manage", "catalogue"),
        ("GET", "/api/datasets/query-templates", "registry.manage", "catalogue"),
        ("GET", "/api/datasets", "registry.manage", None),
        ("POST", "/api/secrets", "secrets.value.write", None),
        # The decoded path decides; a '?' or '#' is never lifted.
        ("PUT", "/api/workflows/invoices?", "workflows.manage", None),
    ],
)
def test_a_workflow_administrator_lifts_exactly_the_listed_routes(
    method: str, path: str, permission: str, kind: str | None
) -> None:
    lifted = place_only_route_allowed(method, path, permission, _admin_places())

    assert (lifted.kind if lifted else None) == kind


def test_a_workflow_route_names_its_workflow_and_never_a_reserved_path() -> None:
    lifted = place_only_route_allowed(
        "PUT", "/api/workflows/invoices", "workflows.manage", _admin_places()
    )
    assert lifted is not None
    assert lifted.workflow_id("/api/workflows/invoices") == "invoices"
    for reserved in ("meta", "catalog", "import", "test-runs"):
        assert not place_only_route_allowed(
            "GET", f"/api/workflows/{reserved}", "registry.read", _admin_places()
        )


class _PlacesCursor:
    """``project_workflows`` of one workflow, and the statements run."""

    def __init__(self, places: list[str]) -> None:
        self.places = places
        self.statements: list[str] = []
        self._rows: list[tuple[str]] = []

    def execute(self, sql: str, params: object = None) -> None:
        text = " ".join(sql.split())
        self.statements.append(text)
        self._rows = [(place,) for place in self.places] if "project_workflows" in text else []

    def fetchall(self) -> list[tuple[str]]:
        return list(self._rows)


@pytest.mark.parametrize(
    ("places", "allowed", "within"),
    [
        ([PROJECT_X], {PROJECT_X}, True),
        ([PROJECT_X, PROJECT_Y], {PROJECT_X, PROJECT_Y}, True),
        # Shared with a project outside the person's places.
        ([PROJECT_X, PROJECT_Y], {PROJECT_X}, False),
        # Linked to no project: nobody's place.
        ([], {PROJECT_X}, False),
        ([PROJECT_X], set(), False),
    ],
)
def test_a_workflow_is_within_the_places_only_when_every_link_is(
    places: list[str], allowed: set[str], within: bool
) -> None:
    from core.application.auth.workflow_places import workflow_within_places

    cur = _PlacesCursor(places)

    assert workflow_within_places(cur, "acc", "invoices", allowed) is within
    if allowed:
        # The places lock is taken before the links are read.
        assert cur.statements[0].startswith("SELECT pg_advisory_xact_lock")


def test_the_projects_holding_a_permission_follow_the_most_specific_grant() -> None:
    from core.application.auth.workflow_places import projects_holding

    held = projects_holding(
        {PROJECT_X: frozenset({"workflows.manage"}), PROJECT_Y: frozenset({"jobs.read"})},
        {PROJECT_Y: {"invoices": frozenset({"workflows.manage"})}},
        {},
        "invoices",
        "workflows.manage",
    )

    assert held == {PROJECT_X, PROJECT_Y}
    # A project reached only through another workflow's grant: out of reach.
    assert not projects_holding(
        {PROJECT_Y: frozenset({"workflows.manage"})},
        {PROJECT_Y: {"other": frozenset({"workflows.manage"})}},
        {PROJECT_Y: frozenset({"other"})},
        "invoices",
        "workflows.manage",
    )


def _run_lifted(lifted, places, *, guard=None, body: bytes = b"{}", state=None):
    import asyncio

    from core.application.auth.auth_http_place_lift import lifted_place_request

    calls: list[str] = []

    async def call_next(_request):
        calls.append("route")
        return "ok"

    async def read_body() -> bytes:
        return body

    request = SimpleNamespace(
        headers={"content-type": "application/json", "content-length": str(len(body))},
        body=read_body,
        state=SimpleNamespace() if state is None else state,
    )
    response = asyncio.run(
        lifted_place_request(
            request,
            call_next,
            lifted,
            places,
            decoded_path="/api/workflows/invoices",
            account_id="acc",
            place_workflow_guard_fn=guard,
        )
    )
    return response, calls


def test_a_lifted_workflow_change_runs_only_inside_its_places_lock() -> None:
    from contextlib import contextmanager

    lifted = place_only_route_allowed(
        "PUT", "/api/workflows/invoices", "workflows.manage", _admin_places()
    )
    events: list[str] = []

    def guard(answer):
        @contextmanager
        def hold(_request, account, workflow, allowed):
            assert (account, workflow, set(allowed)) == ("acc", "invoices", {PROJECT_X})
            events.append("lock")
            yield answer
            events.append("unlock")

        return hold

    within = SimpleNamespace()
    response, calls = _run_lifted(lifted, _admin_places(), guard=guard(True), state=within)
    assert response == "ok" and calls == ["route"] and events == ["lock", "unlock"]
    # The route learns the workflow was found within the places, and for which one.
    assert workflow_lifted_within_places(SimpleNamespace(state=within), "invoices")
    assert not workflow_lifted_within_places(SimpleNamespace(state=within), "other")

    events.clear()
    outside = SimpleNamespace()
    response, calls = _run_lifted(lifted, _admin_places(), guard=guard(False), state=outside)
    assert response.status_code == 403 and calls == [] and events == ["lock", "unlock"]
    assert not workflow_lifted_within_places(SimpleNamespace(state=outside), "invoices")

    # No guard, or a failing one: closed.
    response, calls = _run_lifted(lifted, _admin_places(), guard=None)
    assert response.status_code == 403 and calls == []

    def broken(*_args):
        raise RuntimeError("database down")

    response, calls = _run_lifted(lifted, _admin_places(), guard=broken)
    assert response.status_code == 503 and calls == []


def test_creating_a_workflow_needs_a_project_of_the_places_in_the_body() -> None:
    import json as _json

    lifted = place_only_route_allowed("POST", "/api/workflows", "workflows.manage", _admin_places())

    ok, calls = _run_lifted(
        lifted, _admin_places(), body=_json.dumps({"project_id": PROJECT_X}).encode()
    )
    assert ok == "ok" and calls == ["route"]
    for body in ({"project_id": PROJECT_Y}, {}, {"project_id": ""}):
        refused, calls = _run_lifted(lifted, _admin_places(), body=_json.dumps(body).encode())
        assert refused.status_code == 403 and calls == []


def _operator_with_company_admin(*, project_grant: bool):
    """An operator whose company grant is a workflow administrator, overridden to the
    operator system role on the workspace; optionally a workflow administrator grant on
    PROJECT_X itself (the narrowest grant decides)."""
    from core.application.auth.scoped_assignments import _Builder

    builder = _Builder()
    builder.account_roles.add(OPERATE)
    builder.add({"role_key": "operator", "workspace_id": WORKSPACE})
    if project_grant:
        builder.add(
            {"role_key": OPERATE, "project_id": PROJECT_X, "project_workspace_id": WORKSPACE}
        )
    builder.fold_account_role([WORKSPACE])
    limit = builder.build({WORKSPACE: {PROJECT_X: WORKSPACE}}, {OPERATE: WORKFLOW_ADMINISTRATOR})
    return scoped_places(
        OPERATOR_PERMISSIONS, limit, STORED, place_role_cap=PLACE_LEVEL_PERMISSION_KEYS
    )


@pytest.mark.parametrize("project_grant", [False, True])
def test_create_reads_and_the_bootstrap_follow_the_narrowest_grant(project_grant) -> None:
    import json as _json

    places = _operator_with_company_admin(project_grant=project_grant)
    # The bootstrap's per-project keys are the same function the checks read.
    assert ("workflows.manage" in places.project_permissions[PROJECT_X]) is project_grant
    assert _user_summary_places(places)[PROJECT_X] == sorted(places.project_permissions[PROJECT_X])

    created = place_only_route_allowed("POST", "/api/workflows", "workflows.manage", places)
    if not project_grant:
        # The workspace override takes workflows.manage out of every place: nothing
        # lifts the create, so the person's own role (an operator) refuses it.
        assert created is None
        return
    assert created is not None and created.kind == "create"
    response, calls = _run_lifted(
        created, places, body=_json.dumps({"project_id": PROJECT_X}).encode()
    )
    # A project grant holding workflows.manage (narrower than the workspace) allows it.
    assert response == "ok" and calls == ["route"]


def _user_summary_places(places) -> dict[str, list[str]]:
    return principal_places_payload(places)["project_permissions"]


def _run_own_role_read(places, guard):
    import asyncio

    from core.application.auth.auth_http_place_lift import lifted_place_request

    calls: list[str] = []

    async def call_next(_request):
        calls.append("route")
        return "ok"

    async def own_role():
        calls.append("own-role")
        return "own"

    lifted = place_only_route_allowed("GET", "/api/workflows/invoices", "registry.read", places)
    state = SimpleNamespace()
    response = asyncio.run(
        lifted_place_request(
            SimpleNamespace(headers={}, state=state),
            call_next,
            lifted,
            places,
            decoded_path="/api/workflows/invoices",
            account_id="acc",
            place_workflow_guard_fn=guard,
            own_role_fallback=own_role,
        )
    )
    return response, calls, state


def test_a_read_the_own_role_allows_is_served_within_the_places_when_it_is() -> None:
    # An operator (registry.read of their own) who created a workflow through a role of
    # a place reads it as that role: the route serves it (ADR 0076 section 8c).
    from contextlib import contextmanager

    places = _operator_with_company_admin(project_grant=True)

    def guard(answer):
        @contextmanager
        def hold(*_args):
            yield answer

        return hold

    response, calls, state = _run_own_role_read(places, guard(True))
    assert response == "ok" and calls == ["route"]
    assert workflow_lifted_within_places(SimpleNamespace(state=state), "invoices")

    # Not within the places: the person's own role decides, never a refusal here.
    response, calls, state = _run_own_role_read(places, guard(False))
    assert response == "own" and calls == ["own-role"]
    assert not workflow_lifted_within_places(SimpleNamespace(state=state), "invoices")
    response, calls, _state = _run_own_role_read(places, None)
    assert response == "own" and calls == ["own-role"]


def test_the_workflow_list_goes_on_without_a_places_lock_or_a_body() -> None:
    lifted = place_only_route_allowed("GET", "/api/workflows", "registry.read", _admin_places())
    assert lifted is not None and lifted.kind == "list"

    from core.application.auth.auth_http_place_lift import place_catalogue_lifted

    marked = SimpleNamespace()
    response, calls = _run_lifted(lifted, _admin_places(), guard=None, body=b"", state=marked)
    assert response == "ok" and calls == ["route"]
    # The route learns the read was lifted: it answers within the places only.
    assert place_catalogue_lifted(SimpleNamespace(state=marked))
    assert not place_catalogue_lifted(SimpleNamespace(state=SimpleNamespace()))
    # No place role: the list keeps the person's own refusal.
    refused, calls = _run_lifted(lifted, None)
    assert refused.status_code == 403 and calls == []


def _body_text(body: bytes, headers: dict[str, str]):
    import asyncio

    from core.application.auth.auth_http_place_lift import request_body_text

    async def read_body() -> bytes:
        return body

    request = SimpleNamespace(headers=headers, body=read_body)
    return asyncio.run(request_body_text(request, "project_id"))


@pytest.mark.parametrize(
    ("body", "headers", "expected"),
    [
        (b'{"project_id": "p"}', {"content-type": "application/json"}, "p"),
        (b'{"project_id": "p"}', {"content-type": "application/json; charset=utf-8"}, "p"),
        # The route parses the same bytes: the last of two keys, for both.
        (b'{"project_id": "q", "project_id": "p"}', {"content-type": "application/json"}, "p"),
        # The route would use a value with blanks untrimmed: not taken.
        (b'{"project_id": " p"}', {"content-type": "application/json"}, None),
        (b'{"project_id": 7}', {"content-type": "application/json"}, None),
        (b'["p"]', {"content-type": "application/json"}, None),
        (b'{"project_id": "p"}', {"content-type": "text/plain; x=json"}, None),
        (b'{"project_id": "p"}', {}, None),
        (
            b'{"project_id": "p"}',
            {"content-type": "application/json", "content-encoding": "gzip"},
            None,
        ),
        (b'{"project_id": "p"}', {"content-type": "application/json", "content-length": "x"}, None),
        # Larger than the limit, declared or not.
        (
            b'{"project_id": "p", "pad": "' + b"x" * 1_000_001 + b'"}',
            {"content-type": "application/json"},
            None,
        ),
    ],
)
def test_the_body_a_lifted_create_names_its_project_in_is_read_strictly(
    body: bytes, headers: dict[str, str], expected: str | None
) -> None:
    assert _body_text(body, headers) == expected


def test_a_failing_guard_on_entry_or_exit_never_lets_a_change_through_unchecked() -> None:
    from contextlib import contextmanager

    lifted = place_only_route_allowed(
        "PUT", "/api/workflows/invoices", "workflows.manage", _admin_places()
    )

    @contextmanager
    def failing_on_entry(*_args):
        raise RuntimeError("database down")
        yield True  # pragma: no cover

    response, calls = _run_lifted(lifted, _admin_places(), guard=failing_on_entry)
    assert response.status_code == 503 and calls == []

    @contextmanager
    def failing_on_exit(*_args):
        yield True
        raise RuntimeError("commit failed")

    # The request already ran under the lock; ending it badly is logged, not raised.
    response, calls = _run_lifted(lifted, _admin_places(), guard=failing_on_exit)
    assert response == "ok" and calls == ["route"]

    # Only a guard answering exactly True lets the change go on.
    @contextmanager
    def truthy(*_args):
        yield "yes"

    response, calls = _run_lifted(lifted, _admin_places(), guard=truthy)
    assert response.status_code == 403 and calls == []


def test_a_workflow_id_with_blanks_is_never_checked_as_another_workflow() -> None:
    from core.application.auth.workflow_places import workflow_within_places

    cur = _PlacesCursor([PROJECT_X])

    assert workflow_within_places(cur, "acc", " invoices", {PROJECT_X}) is False
    assert cur.statements == []


def test_the_places_lock_key_is_the_triggers_key() -> None:
    from core.application.auth.workflow_places import lock_workflow_places

    class _Cursor:
        params: object = None

        def execute(self, sql: str, params: object = None) -> None:
            self.sql, self.params = sql, params

    cur = _Cursor()
    lock_workflow_places(cur, "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA", "invoices")

    # Shared, so checks do not wait for each other; the trigger takes it exclusively.
    assert "pg_advisory_xact_lock_shared" in cur.sql
    assert cur.params == (
        "flow-steward:workflow-places",
        "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/invoices",
    )


def test_a_token_scope_never_stands_in_for_a_role_its_owner_lacks() -> None:
    from core.application.secrets.authority import holds_secret_permission

    token = SimpleNamespace(
        principal_type="viewer",
        auth_source="pat",
        token_scopes=("secrets:bind",),
        permissions=frozenset({"secrets.read"}),
    )
    person_ = SimpleNamespace(
        principal_type="admin", auth_source="local", permissions=frozenset({"secrets.bind"})
    )

    assert holds_secret_permission(person_, "secrets.bind") is True
    assert holds_secret_permission(token, "secrets.bind") is False


# --- every route of the application is classified -------------------------------------------

_W = "/api/workflows/{workflow_id}"
#: The keys that open a section of the company's registry (ADR 0076 §8c).
COMPANY_SECTION_KEYS = {
    "agents.manage",
    "skills.manage",
    "tools.manage",
    "guardrails.manage",
    "datasets.manage",
}
#: Every route a role of a place may lift, with the permission that lifts it and how its
#: place is checked. A route not listed keeps the refusal of the person's own role; a new
#: route a place role could lift fails this test until it is reviewed and listed here.
PLACE_SAFE_ROUTES: dict[tuple[str, str], tuple[str, str]] = {
    # The work in a project (the middleware checks the project or workflow).
    ("POST", "/api/projects/{project_id}/workflow-preview"): ("workflows.run", "project"),
    # The workflows a project links, read by the builder; the links are changed by an
    # administrator only (PUT stays unlisted).
    ("GET", "/api/projects/{project_id}/workflows"): ("workflows.manage", "project"),
    ("POST", "/api/projects/{project_id}/notifications/dispatch"): ("notify.dispatch", "project"),
    (
        "POST",
        "/api/projects/{project_id}/extensions/{install_id}/external-effects/{effect_id}"
        "/resolution",
    ): ("extensions.use", "project"),
    # Writes whose service checks the project they act on.
    ("POST", "/api/workflow-runs"): ("workflows.run", "service"),
    ("POST", f"{_W}/run"): ("workflows.run", "service"),
    ("POST", "/api/approvals/{thread_id}"): ("approvals.decide", "service"),
    ("POST", "/api/jobs/{job_id}/decision-overrides"): ("approvals.decide", "service"),
    **{
        ("POST", f"/api/jobs/{{job_id}}/{action}"): ("jobs.write", "service")
        for action in ("acknowledge", "unacknowledge", "cancel", "restart", "retry-step")
    },
    ("POST", "/api/reports/generate"): ("reports.write", "service"),
    ("POST", "/api/extensions/{extension_id}/action/{action_id}"): ("extensions.use", "service"),
    ("POST", "/api/extensions/{extension_id}/query/{query_id}"): ("extensions.use", "service"),
    # A project's own secrets; the binding service re-checks owner and workflow places.
    ("POST", "/api/projects/{project_id}/secrets"): ("secrets.project.manage", "project"),
    ("PUT", "/api/projects/{project_id}/secrets/{secret_id}/value"): (
        "secrets.project.manage",
        "project",
    ),
    ("DELETE", "/api/projects/{project_id}/secrets/{secret_id}"): (
        "secrets.project.manage",
        "project",
    ),
    ("PUT", "/api/projects/{project_id}/workflows/{workflow_id}/secret-bindings/{field}"): (
        "secrets.project.manage",
        "project",
    ),
    ("DELETE", "/api/projects/{project_id}/workflows/{workflow_id}/secret-bindings/{field}"): (
        "secrets.project.manage",
        "project",
    ),
    # A workflow whose every place is the person's, under its places lock.
    **{
        ("GET", f"{_W}{suffix}"): ("workflows.manage", "workflow")
        for suffix in (
            "",
            "/canvas-graph",
            "/canvas-layout",
            "/annotations",
            "/annotations/{annotation_id}/image",
            "/available-variables",
            "/contract",
            "/contract-validation",
            "/dag",
            "/diff",
            "/history",
            "/history/{revision}",
            "/kept-test-outputs",
            "/stats",
            "/step-contract-preview",
            "/steps/{step_id}/available-outputs",
            "/steps/{step_id}/available-variables",
            "/steps/{step_id}/input-defaults",
            "/steps/{step_id}/io-validation",
            "/steps/{step_id}/outputs",
            "/suggestions",
            "/transform-actions",
            "/validate",
            "/export-policy",
            "/linked-projects",
            "/reactions",
            "/triggers",
            "/triggers/catalog",
            "/triggers/webhooks/{entry_key}/deliveries",
        )
    },
    **{
        (method, f"{_W}{suffix}"): ("workflows.manage", "workflow")
        for method, suffix in (
            ("PUT", ""),
            ("PATCH", ""),
            ("DELETE", ""),
            ("PATCH", "/toggle"),
            ("POST", "/changes"),
            ("POST", "/edit-session/compare"),
            ("POST", "/edit-session/apply"),
            ("POST", "/restore"),
            ("POST", "/validate"),
            ("PUT", "/canvas-layout"),
            ("PUT", "/annotations/{annotation_id}"),
            ("DELETE", "/annotations/{annotation_id}"),
            ("PUT", "/annotations/{annotation_id}/image"),
            ("DELETE", "/annotations/{annotation_id}/image"),
            ("POST", "/test-run"),
            ("POST", "/steps/{step_id}/test-run"),
            ("POST", "/simulate"),
            ("POST", "/transform-preview"),
            ("PUT", "/kept-test-outputs/{step_id}"),
            ("DELETE", "/kept-test-outputs/{step_id}"),
            ("POST", "/reactions"),
            ("POST", "/triggers/webhooks"),
            ("PATCH", "/triggers/webhooks/{entry_key}"),
            ("DELETE", "/triggers/webhooks/{entry_key}"),
            ("POST", "/triggers/webhooks/{entry_key}/rotate-secret"),
            ("POST", "/triggers/webhooks/{entry_key}/regenerate-entry-key"),
            ("POST", "/triggers/webhooks/{entry_key}/dry-run"),
            ("POST", "/triggers/providers"),
            ("PATCH", "/triggers/providers/{trigger_id}"),
            ("DELETE", "/triggers/providers/{trigger_id}"),
        )
    },
    # Creating a workflow linked to a project of the places, in one transaction.
    ("POST", "/api/workflows"): ("workflows.manage", "create"),
    # The workflow list; the route adds only the workflows whose every place holds it.
    ("GET", "/api/workflows"): ("workflows.manage", "list"),
    # The step catalogue the editor reads; never a secret value.
    **{
        ("GET", f"/api/workflows/meta/{name}"): ("workflows.manage", "catalogue")
        for name in (
            "agent-file-formats",
            "agent-skill-pairs",
            "callable-workflows",
            "connector-catalog",
            "extension-form-schema",
            "extension-install-contract",
        )
    },
    # A test run the editor started; the route checks its workflow.
    ("GET", "/api/workflows/test-runs/{thread_id}"): ("workflows.manage", "catalogue"),
    # Pick lists of the step editor, cut to the fields a choice needs.
    ("GET", "/api/published-blocks"): ("workflows.manage", "catalogue"),
    # The sections of the company's registry and its extension catalog.
    **dict.fromkeys(
        (
            ("GET", "/api/agents"),
            ("POST", "/api/agents"),
            ("POST", "/api/agents/contract-validation/batch"),
            ("DELETE", "/api/agents/{agent_id}"),
            ("GET", "/api/agents/{agent_id}"),
            ("PATCH", "/api/agents/{agent_id}"),
            ("PUT", "/api/agents/{agent_id}"),
            ("POST", "/api/agents/{agent_id}/clone"),
            ("GET", "/api/agents/{agent_id}/contract-validation"),
            ("GET", "/api/agents/{agent_id}/diff"),
            ("GET", "/api/agents/{agent_id}/effective-io"),
            ("GET", "/api/agents/{agent_id}/effective-tools"),
            ("POST", "/api/agents/{agent_id}/generate-output-format"),
            ("GET", "/api/agents/{agent_id}/history"),
            ("GET", "/api/agents/{agent_id}/history/{revision}"),
            ("GET", "/api/agents/{agent_id}/inputs"),
            ("PUT", "/api/agents/{agent_id}/inputs"),
            ("GET", "/api/agents/{agent_id}/outputs"),
            ("PUT", "/api/agents/{agent_id}/outputs"),
            ("GET", "/api/agents/{agent_id}/own-inputs"),
            ("PUT", "/api/agents/{agent_id}/own-inputs"),
            ("GET", "/api/agents/{agent_id}/own-outputs"),
            ("PUT", "/api/agents/{agent_id}/own-outputs"),
            ("GET", "/api/agents/{agent_id}/performance"),
            ("PUT", "/api/agents/{agent_id}/relationships"),
            ("GET", "/api/agents/{agent_id}/skills"),
            ("POST", "/api/agents/{agent_id}/skills"),
            ("PUT", "/api/agents/{agent_id}/skills/reorder"),
            ("DELETE", "/api/agents/{agent_id}/skills/{skill_id}"),
            ("PUT", "/api/agents/{agent_id}/skills/{skill_id}/prompt"),
            ("GET", "/api/agents/{agent_id}/template-variables"),
            ("PATCH", "/api/agents/{agent_id}/toggle"),
            ("GET", "/api/agents/{agent_id}/tools"),
            ("POST", "/api/agents/{agent_id}/tools"),
            ("DELETE", "/api/agents/{agent_id}/tools/{tool_id}"),
            ("GET", "/api/catalog-categories"),
            ("GET", "/api/data-contracts"),
            ("GET", "/api/fields"),
            ("GET", "/api/model-selection/options"),
        ),
        ("agents.manage", "company"),
    ),
    **dict.fromkeys((("GET", "/api/datasets/data-connections"),), ("datasets.manage", "catalogue")),
    **dict.fromkeys(
        (
            ("GET", "/api/datasets"),
            ("POST", "/api/datasets"),
            ("GET", "/api/datasets/connectors"),
            ("POST", "/api/datasets/data-connections/{connection_id}/introspect"),
            ("GET", "/api/datasets/query-templates"),
            ("POST", "/api/datasets/query-templates"),
            ("DELETE", "/api/datasets/query-templates/{query_template_id}"),
            ("PUT", "/api/datasets/query-templates/{query_template_id}"),
            ("POST", "/api/datasets/query-templates/{query_template_id}/infer-output-schema"),
            ("POST", "/api/datasets/query-templates/{query_template_id}/preview"),
            ("PATCH", "/api/datasets/query-templates/{query_template_id}/toggle"),
            ("POST", "/api/datasets/query-templates/{query_template_id}/validate"),
            ("DELETE", "/api/datasets/{dataset_id}"),
            ("GET", "/api/datasets/{dataset_id}"),
            ("PATCH", "/api/datasets/{dataset_id}"),
            ("PUT", "/api/datasets/{dataset_id}"),
            ("GET", "/api/datasets/{dataset_id}/projects"),
            ("PUT", "/api/datasets/{dataset_id}/projects"),
            ("PATCH", "/api/datasets/{dataset_id}/toggle"),
        ),
        ("datasets.manage", "company"),
    ),
    **dict.fromkeys(
        (
            ("GET", "/api/extensions"),
            ("GET", "/api/extensions/capabilities/archive-lifecycle"),
            ("GET", "/api/extensions/catalog"),
            ("GET", "/api/extensions/catalog/availability"),
            ("GET", "/api/extensions/catalog/updates"),
            ("GET", "/api/extensions/catalog/{extension_id}/icon"),
            ("GET", "/api/extensions/install-requests"),
            ("POST", "/api/extensions/install-requests"),
            ("POST", "/api/extensions/install-requests/{request_id}/cancel"),
            ("POST", "/api/extensions/{extension_id}/account-enablement/enable"),
            ("GET", "/api/extensions/{extension_id}/icon"),
        ),
        ("extensions.request", "company"),
    ),
    **dict.fromkeys(
        (
            ("GET", "/api/guardrails"),
            ("POST", "/api/guardrails"),
            ("DELETE", "/api/guardrails/{guardrail_id}"),
            ("GET", "/api/guardrails/{guardrail_id}"),
            ("PATCH", "/api/guardrails/{guardrail_id}"),
            ("PUT", "/api/guardrails/{guardrail_id}"),
            ("PUT", "/api/guardrails/{guardrail_id}/agents"),
            ("GET", "/api/guardrails/{guardrail_id}/diff"),
            ("GET", "/api/guardrails/{guardrail_id}/history"),
            ("GET", "/api/guardrails/{guardrail_id}/history/{revision}"),
            ("PATCH", "/api/guardrails/{guardrail_id}/toggle"),
        ),
        ("guardrails.manage", "company"),
    ),
    **dict.fromkeys(
        (
            ("GET", "/api/skills"),
            ("POST", "/api/skills"),
            ("POST", "/api/skills/contract-validation/batch"),
            ("DELETE", "/api/skills/{skill_id}"),
            ("GET", "/api/skills/{skill_id}"),
            ("PATCH", "/api/skills/{skill_id}"),
            ("PUT", "/api/skills/{skill_id}"),
            ("GET", "/api/skills/{skill_id}/agents"),
            ("POST", "/api/skills/{skill_id}/clone"),
            ("GET", "/api/skills/{skill_id}/contract-validation"),
            ("GET", "/api/skills/{skill_id}/diff"),
            ("GET", "/api/skills/{skill_id}/history"),
            ("GET", "/api/skills/{skill_id}/history/{revision}"),
            ("GET", "/api/skills/{skill_id}/inputs"),
            ("PUT", "/api/skills/{skill_id}/inputs"),
            ("GET", "/api/skills/{skill_id}/outputs"),
            ("PUT", "/api/skills/{skill_id}/outputs"),
            ("PATCH", "/api/skills/{skill_id}/toggle"),
        ),
        ("skills.manage", "company"),
    ),
    **dict.fromkeys(
        (
            ("GET", "/api/tools"),
            ("POST", "/api/tools"),
            ("GET", "/api/tools/health"),
            ("DELETE", "/api/tools/{tool_id}"),
            ("GET", "/api/tools/{tool_id}"),
            ("PATCH", "/api/tools/{tool_id}"),
            ("PUT", "/api/tools/{tool_id}"),
            ("GET", "/api/tools/{tool_id}/agents"),
            ("POST", "/api/tools/{tool_id}/clone"),
            ("GET", "/api/tools/{tool_id}/contract-validation"),
            ("POST", "/api/tools/{tool_id}/delete"),
            ("GET", "/api/tools/{tool_id}/delete-plan"),
            ("GET", "/api/tools/{tool_id}/diff"),
            ("GET", "/api/tools/{tool_id}/history"),
            ("GET", "/api/tools/{tool_id}/history/{revision}"),
            ("PATCH", "/api/tools/{tool_id}/toggle"),
        ),
        ("tools.manage", "company"),
    ),
}


def _sample(template: str) -> str:
    """A concrete path: a project id a UUID, any other path parameter ``x``."""
    parts = []
    for part in template.split("/"):
        if part == "{project_id}":
            parts.append(PROJECT_X)
        elif part.startswith("{") and part.endswith("}"):
            parts.append("x")
        else:
            parts.append(part)
    return "/".join(parts)


def test_every_route_of_the_application_is_classified_for_place_roles() -> None:
    from core.application.auth.route_permissions import route_permission
    from tests.unit.test_route_permission_parity import _routes

    everything = scoped_places(
        VIEWER_PERMISSIONS,
        ScopeLimit(
            project_roles={PROJECT_X: frozenset({OPERATE})},
            project_workspaces={PROJECT_X: WORKSPACE},
            place_role_permissions={OPERATE: PLACE_LEVEL_PERMISSION_KEYS},
        ),
        STORED,
        place_role_cap=PLACE_LEVEL_PERMISSION_KEYS,
    )
    lifted: dict[tuple[str, str], tuple[str, str]] = {}
    for route in _routes():
        method, template = route["method"], route["path"]
        sample = _sample(template)
        match = route_permission(method, sample)
        permission = match.permission if match is not None else None
        decision = place_only_route_allowed(method, sample, permission, everything)
        if decision is not None:
            lifted[(method, template)] = (decision.lifted_by, decision.kind)

    assert lifted == PLACE_SAFE_ROUTES


def test_every_place_route_entry_is_a_real_route_with_its_route_table_permission() -> None:
    from core.application.auth.place_routes import PLACE_ROUTES
    from core.application.auth.route_permissions import route_permission
    from tests.unit.test_route_permission_parity import _routes

    routes = [(row["method"], row["path"], _sample(row["path"])) for row in _routes()]
    # The changelog names the entity type in its path; a section reads only its own type.
    routes += [
        ("GET", template, template.format(entity_type=kind, entity_id="x"))
        for _method, template, _sampled in list(routes)
        if re.fullmatch(r"/api/changelog/\{entity_type\}/\{entity_id\}/(?:history|diff)", template)
        and _method == "GET"
        for kind in ("agent", "skill", "tool", "guardrail")
    ]
    unused = []
    for entry in PLACE_ROUTES:
        assert entry.lifted_by in PLACE_LEVEL_PERMISSION_KEYS, entry
        assert entry.kind in {
            "project",
            "service",
            "workflow",
            "create",
            "catalogue",
            "list",
            "company",
        }, entry
        # A route is lifted by its own permission, except the editor's reads of a
        # workflow it may change, choosing a project's own secret for a workflow, and
        # the company's registry sections and extension catalog.
        section = entry.lifted_by in COMPANY_SECTION_KEYS and entry.permission in {
            "registry.read",
            "registry.manage",
        }
        catalog = entry.lifted_by == "extensions.request" and entry.kind == "company"
        assert (
            section
            or catalog
            or (entry.permission, entry.lifted_by, entry.kind)
            in {
                (entry.lifted_by, entry.lifted_by, entry.kind),
                ("registry.read", "workflows.manage", "workflow"),
                ("registry.read", "workflows.manage", "catalogue"),
                ("registry.read", "workflows.manage", "list"),
                ("registry.manage", "workflows.manage", "catalogue"),
                ("secrets.bind", "secrets.project.manage", "project"),
            }
        ), entry
        matched = [
            (method, template, sample)
            for method, template, sample in routes
            if method == entry.method and entry.pattern.match(sample)
        ]
        if not matched:
            unused.append(entry.pattern.pattern)
        for method, template, sample in matched:
            match = route_permission(method, sample)
            assert match is not None and match.permission == entry.permission, (
                method,
                template,
                entry.permission,
            )
    assert unused == []


def test_no_route_outside_the_list_is_lifted_whatever_a_place_role_holds() -> None:
    from core.application.auth.place_routes import place_route
    from core.application.auth.route_permissions import route_permission
    from tests.unit.test_route_permission_parity import _routes

    for route in _routes():
        method, template = route["method"], route["path"]
        sample = _sample(template)
        match = route_permission(method, sample)
        permission = match.permission if match is not None else None
        listed = place_route(method, sample, permission)
        assert (listed is not None) is ((method, template) in PLACE_SAFE_ROUTES), (method, template)
        if listed is not None:
            # The list's entry decides the permission that lifts it, never the caller.
            assert (listed.lifted_by, listed.kind) == PLACE_SAFE_ROUTES[(method, template)]


# --- the workflow places lock migration ------------------------------------------------------

LOCK_MIGRATION = "20261215140000_workflow_places_lock.sql"


def _lock_sql() -> str:
    return (ROOT / "db" / "migrations" / LOCK_MIGRATION).read_text(encoding="utf-8")


def test_the_lock_migration_is_safe_to_run_again_and_is_the_baseline() -> None:
    sql = _lock_sql()
    assert migration_runner.is_valid_migration_filename(LOCK_MIGRATION)
    assert migration_runner.parse_transactional(sql) is True
    assert migration_runner.find_explicit_transaction_control(sql) == []
    statements = _normalized(sql)
    assert statements[0].startswith(
        "CREATE OR REPLACE FUNCTION public.project_workflows_lock_places"
    )
    assert statements[1] == (
        "DROP TRIGGER IF EXISTS trg_project_workflows_places_lock ON public.project_workflows"
    )
    baseline = {
        statement
        for path in sorted((ROOT / "db" / "schema").glob("001_schema_part_*.sql"))
        for statement in _normalized(path.read_text(encoding="utf-8"))
    }
    for statement in statements:
        assert statement in baseline, statement
    manifest = json.loads((ROOT / "db" / "released_migrations.json").read_text(encoding="utf-8"))
    assert manifest["migrations"][LOCK_MIGRATION] == migration_runner.migration_checksum(sql)
    for name in ("app.json", "compact.json", "control.json", "worker.json"):
        payload = json.loads((SLICES / name).read_text(encoding="utf-8"))
        paths = {str(item.get("path")) for item in payload.get("package_data_paths") or ()}
        assert f"db/migrations/{LOCK_MIGRATION}" in paths, name


def test_a_live_link_takes_the_same_lock_as_a_change() -> None:
    from core.application.auth.workflow_places import WORKFLOW_PLACES_LOCK

    joined = " ".join(_normalized(_lock_sql()))
    # Only a link that becomes live locks; a deleted one only narrows.
    assert "IF NEW.deleted_at IS NOT NULL THEN RETURN NEW" in joined
    assert f"hashtext('{WORKFLOW_PLACES_LOCK}')" in joined
    assert "COALESCE(NEW.account_id::text, '') || '/' || NEW.workflow_id" in joined
    assert "ERRCODE = '55P03'" in joined
    assert "BEFORE INSERT OR UPDATE ON public.project_workflows" in joined
