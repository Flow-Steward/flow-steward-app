"""No access below a place that gives it (ADR 0076 section 8c, 2026-12-16).

A grant whose place role holds no permission takes its place out of reach; the
nearest grant still decides. These tests build limits through the loader with a fake
connection (``load_scope_limit``), so the folding of the whole-account role, the
workspace projects and the live workflows of a project are those of production.
"""

from __future__ import annotations

from typing import Any

from core.application.auth.project_scope_limit import scoped_places
from core.application.auth.scoped_assignments import grants_no_access, load_scope_limit

ACCOUNT = "00000000-0000-0000-0000-000000000002"
ACCOUNTING = "aaaaaaaa-0000-4000-8000-00000000000a"
MARKETING = "bbbbbbbb-0000-4000-8000-00000000000b"
LEDGER = "11111111-0000-4000-8000-000000000001"
PAYROLL = "22222222-0000-4000-8000-000000000002"
CAMPAIGNS = "33333333-0000-4000-8000-000000000003"
INVOICE = "wf-invoice"
REPORT = "wf-report"
PAYSLIP = "wf-payslip"
#: The company's role without any permission (No access) and a role that runs work.
NOTHING = "place_" + "0" * 32
RUNNER = "place_" + "1" * 32

ROLE_PERMISSIONS = {
    "viewer": {"projects.read", "workflows.read", "jobs.read"},
    "operator": {"projects.read", "workflows.read", "jobs.read", "workflows.run"},
}
OPERATOR = frozenset(ROLE_PERMISSIONS["operator"])


class _Conn:
    """A limit row, the given grants, the account role, workspaces and their projects."""

    def __init__(
        self,
        grants: list[dict[str, Any]],
        *,
        account_role: str = "",
        links: dict[str, list[str]] | None = None,
    ) -> None:
        self.grants = grants
        self.account_role = account_role
        self.links = links or {}
        self.statements: list[str] = []

    def cursor(self) -> Any:
        conn = self

        class _Cursor:
            description = None

            def __enter__(self) -> Any:
                return self

            def __exit__(self, *_exc: object) -> bool:
                return False

            def execute(self, sql: str, params: Any = None) -> None:
                text = " ".join(sql.split())
                conn.statements.append(text)
                if text.startswith("SELECT 1 AS present"):
                    self._rows = [{"present": 1}]
                elif "FROM public.user_roles ur" in text:
                    self._rows = [{"user_id": "u", **grant} for grant in conn.grants]
                elif "JOIN public.roles r ON r.id = s.account_role_id" in text:
                    self._rows = (
                        [{"user_id": "u", "role_key": conn.account_role}]
                        if conn.account_role
                        else []
                    )
                elif "FROM public.role_permissions" in text or "rp.permission_key" in text:
                    self._rows = [{"role_key": RUNNER, "permission_key": "workflows.run"}]
                elif "FROM public.project_workflows" in text:
                    self._rows = [
                        {"project_id": project, "workflow_id": workflow}
                        for project, workflows in conn.links.items()
                        if project in params[1]
                        for workflow in workflows
                    ]
                elif text.startswith("SELECT id::text AS workspace_id"):
                    self._rows = [{"workspace_id": ACCOUNTING}, {"workspace_id": MARKETING}]
                else:  # the projects of granted workspaces
                    self._rows = [
                        {"project_id": LEDGER, "workspace_id": ACCOUNTING},
                        {"project_id": PAYROLL, "workspace_id": ACCOUNTING},
                        {"project_id": CAMPAIGNS, "workspace_id": MARKETING},
                    ]

            def fetchall(self) -> list[dict[str, Any]]:
                return list(self._rows)

        return _Cursor()


def _load(conn: _Conn) -> Any:
    limit = load_scope_limit(conn, account_id=ACCOUNT, user_id="u")
    assert limit is not None
    return limit


def test_only_a_place_role_without_permissions_is_no_access() -> None:
    places = {NOTHING: frozenset(), RUNNER: frozenset({"workflows.run"})}

    assert grants_no_access([NOTHING], places)
    assert not grants_no_access([RUNNER], places)
    assert not grants_no_access(["viewer"], places)
    assert not grants_no_access([NOTHING, "viewer"], places)
    assert not grants_no_access([], places)


def test_no_access_on_a_workspace_hides_it_below_the_whole_company_role() -> None:
    limit = _load(
        _Conn([{"workspace_id": MARKETING, "role_key": NOTHING}], account_role="operator")
    )

    assert limit.project_ids == {LEDGER, PAYROLL}
    assert MARKETING not in limit.workspace_ids
    assert limit.project_level_roles(CAMPAIGNS) is None


def test_a_project_inside_a_hidden_workspace_can_be_given_back() -> None:
    limit = _load(
        _Conn(
            [
                {"workspace_id": MARKETING, "role_key": NOTHING},
                {"project_id": CAMPAIGNS, "project_workspace_id": MARKETING, "role_key": "viewer"},
            ],
            account_role="operator",
        )
    )

    assert CAMPAIGNS in limit.project_ids
    assert limit.project_level_roles(CAMPAIGNS) == {"viewer"}
    # The workspace is visible only because a project in it is reachable.
    assert MARKETING in limit.workspace_ids


def test_no_access_on_a_project_keeps_its_workspace_siblings() -> None:
    limit = _load(
        _Conn(
            [
                {"workspace_id": ACCOUNTING, "role_key": "operator"},
                {"project_id": PAYROLL, "project_workspace_id": ACCOUNTING, "role_key": NOTHING},
            ]
        )
    )

    assert limit.project_ids == {LEDGER}
    assert limit.project_level_roles(PAYROLL) is None
    assert limit.project_level_roles(LEDGER) == {"operator"}


def test_a_workflow_of_a_hidden_project_can_be_given_back_alone() -> None:
    limit = _load(
        _Conn(
            [
                {"workspace_id": ACCOUNTING, "role_key": "operator"},
                {"project_id": PAYROLL, "project_workspace_id": ACCOUNTING, "role_key": NOTHING},
                {
                    "project_id": PAYROLL,
                    "project_workspace_id": ACCOUNTING,
                    "workflow_id": PAYSLIP,
                    "role_key": RUNNER,
                },
            ]
        )
    )

    assert PAYROLL in limit.project_ids
    assert limit.workflow_only_projects() == {PAYROLL: {PAYSLIP}}
    assert limit.workflow_level_roles(PAYROLL, PAYSLIP) == {RUNNER}


def test_no_access_on_a_workflow_keeps_the_projects_other_workflows() -> None:
    conn = _Conn(
        [
            {"project_id": LEDGER, "project_workspace_id": ACCOUNTING, "role_key": "operator"},
            {
                "project_id": LEDGER,
                "project_workspace_id": ACCOUNTING,
                "workflow_id": INVOICE,
                "role_key": NOTHING,
            },
        ],
        links={LEDGER: [INVOICE, REPORT]},
    )
    limit = _load(conn)

    # The project is reached through its other live workflows, with the covering role.
    assert limit.workflow_only_projects() == {LEDGER: {REPORT}}
    assert limit.workflow_level_roles(LEDGER, REPORT) == {"operator"}
    assert limit.workflow_level_roles(LEDGER, INVOICE) is None
    places = scoped_places(OPERATOR, limit, ROLE_PERMISSIONS)
    assert places.project_workflow_ids == {LEDGER: {REPORT}}
    assert "workflows.run" in places.workflow_permissions[LEDGER][REPORT]
    assert INVOICE not in places.workflow_permissions[LEDGER]
    # The links are read on every request, bound to the account.
    assert any("FROM public.project_workflows" in sql for sql in conn.statements)


def test_no_access_for_the_whole_company_gives_only_the_places_below() -> None:
    limit = _load(
        _Conn(
            [{"project_id": LEDGER, "project_workspace_id": ACCOUNTING, "role_key": "viewer"}],
            account_role=NOTHING,
        )
    )

    assert limit.project_ids == {LEDGER}
    assert limit.account_roles == frozenset()
    assert limit.workspace_roles == {}


def test_a_workflow_no_access_in_an_unreached_project_adds_nothing() -> None:
    limit = _load(
        _Conn(
            [
                {
                    "project_id": CAMPAIGNS,
                    "project_workspace_id": MARKETING,
                    "workflow_id": INVOICE,
                    "role_key": NOTHING,
                }
            ],
            links={CAMPAIGNS: [INVOICE, REPORT]},
        )
    )

    assert limit.project_ids == frozenset()
    assert limit.workflow_roles == {}
