"""An assigned approver outside the run's places (ADR 0076 section 8c, 2026-12-16).

A person listed among the approvers of the Approval step a run waits on receives
that approval and decides it even where their place grants do not reach the run;
nothing else of the run is opened. Only a signed-in person; a token-scoped caller
never, and an unrestricted step (no approver rows) never.
"""

from __future__ import annotations

from typing import Any

from core.application.management.approval_assignees import assigned_approver_of_step
from core.application.management.command_services_approval import _assigned_approver_of_row
from core.application.management.query_services_job_queue_mixin import _approver_only_rows
from core.application.management.scope import ScopeContext

ACCOUNT = "00000000-0000-0000-0000-000000000002"
OTHER_ACCOUNT = "00000000-0000-0000-0000-000000000003"
ANN = "11111111-1111-4111-8111-111111111111"
BEN = "22222222-2222-4222-8222-222222222222"


class _Conn:
    """``approval_step_approvers``: ``{(workflow, step): [user ids]}`` of the account."""

    def __init__(self, approvers: dict[tuple[str, str], list[str]]) -> None:
        self.approvers = approvers

    def cursor(self) -> Any:
        conn = self

        class _Cursor:
            description = None

            def __enter__(self) -> Any:
                return self

            def __exit__(self, *_exc: object) -> bool:
                return False

            def execute(self, sql: str, params: Any = None) -> None:
                assert params[-1] == ACCOUNT
                if "workflow_id = ANY" in sql:
                    wanted = set(params[0])
                    self._rows = [
                        {"workflow_id": workflow, "step_id": step, "user_id": user}
                        for (workflow, step), users in conn.approvers.items()
                        if workflow in wanted
                        for user in users
                    ]
                else:
                    workflow, step = params[0], params[1]
                    self._rows = [
                        {"user_id": user} for user in conn.approvers.get((workflow, step), [])
                    ]

            def fetchall(self) -> list[dict[str, Any]]:
                return list(self._rows)

        return _Cursor()


class _Store:
    def __init__(self, conn: _Conn) -> None:
        self.conn = conn


def _person(user: str = ANN, **extra: Any) -> ScopeContext:
    fields = {"auth_source": "local", "principal_type": "user", **extra}
    return ScopeContext(account_id=ACCOUNT, user_id=user, **fields)


CONN = _Conn({("wf-invoice", "sign"): [ANN], ("wf-invoice", "check"): []})


def test_a_listed_person_is_the_steps_approver() -> None:
    assert assigned_approver_of_step(
        CONN, _person(), workflow_ids=["wf-invoice"], step_id="sign", account_id=ACCOUNT
    )


def test_another_person_an_unrestricted_or_unknown_step_is_not() -> None:
    assert not assigned_approver_of_step(
        CONN, _person(BEN), workflow_ids=["wf-invoice"], step_id="sign", account_id=ACCOUNT
    )
    assert not assigned_approver_of_step(
        CONN, _person(), workflow_ids=["wf-invoice"], step_id="check", account_id=ACCOUNT
    )
    assert not assigned_approver_of_step(
        CONN, _person(), workflow_ids=["wf-invoice"], step_id="", account_id=ACCOUNT
    )


def test_a_token_never_passes_as_an_approver_outside_its_reach() -> None:
    token = _person(auth_source="pat", principal_type="personal_access_token")

    assert not assigned_approver_of_step(
        CONN, token, workflow_ids=["wf-invoice"], step_id="sign", account_id=ACCOUNT
    )


def test_the_decision_reads_the_current_step_of_the_job_row() -> None:
    row = ("p-1", ACCOUNT, "w-1", "wf-invoice", "job-1", "sign", "wf-invoice", "", "")

    assert _assigned_approver_of_row(_Store(CONN), _person(), row, "wf-invoice")
    assert not _assigned_approver_of_row(_Store(CONN), _person(BEN), row, "wf-invoice")
    # An older row without the step names no step: never an approver.
    assert not _assigned_approver_of_row(_Store(CONN), _person(), row[:5], "wf-invoice")


def test_the_queue_adds_only_rows_whose_waiting_step_lists_the_person() -> None:
    rows = [
        {"account_id": ACCOUNT, "selected_workflow": "wf-invoice", "approval_step_id": "sign"},
        {"account_id": ACCOUNT, "selected_workflow": "wf-invoice", "approval_step_id": "check"},
        {
            "account_id": OTHER_ACCOUNT,
            "selected_workflow": "wf-invoice",
            "approval_step_id": "sign",
        },
        {"account_id": ACCOUNT, "selected_workflow": "wf-invoice", "approval_step_id": ""},
    ]

    assert _approver_only_rows(_Store(CONN), _person(), rows) == {0}
    assert _approver_only_rows(_Store(CONN), _person(BEN), rows) == set()
    token = _person(auth_source="pat", principal_type="personal_access_token")
    assert _approver_only_rows(_Store(CONN), token, rows) == set()
