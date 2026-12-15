"""Every account links its own workflows to its own projects (ADR 0084).

Two accounts own a workflow with the same key. The project workflow choices of each
account are its own; an administrator of either account links its own workflow to
its own project through the project command service, and the link names that
account. A link to a workflow only the other account owns is refused as an unknown
id, and another account's project is refused before anything is read. Every test
runs on the disposable audit database inside a transaction that is rolled back.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest

from core.application.management.command_models import ProjectWorkflowBindingsInput
from core.application.management.command_services import ProjectCommandService
from core.application.management.errors import (
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from core.application.management.scope import ScopeContext
from core.application.registry.db_store import RegistryDBStore
from core.application.workflows.serve_workflow_helpers import list_workflow_choices
from core.infrastructure.db import psycopg_runtime

TENANT_ID = "00000000-0000-0000-0000-000000000001"
KEY = "acme.order_intake"
A_ONLY = "acme.a_only_review"


@dataclass(frozen=True)
class Account:
    id: str
    project: str


@dataclass(frozen=True)
class Setup:
    conn: Any
    store: RegistryDBStore
    a: Account
    b: Account


def _account(conn) -> Account:
    account_id, workspace_id, project_id = (str(uuid.uuid4()) for _ in range(3))
    suffix = uuid.uuid4().hex[:8]
    conn.execute(
        """INSERT INTO accounts (id, tenant_id, account_key, display_name, is_active)
           VALUES (%s, %s, %s, %s, true)""",
        (account_id, TENANT_ID, f"acme-{suffix}", f"Acme {suffix}"),
    )
    conn.execute(
        """INSERT INTO workspaces (id, tenant_id, account_id, workspace_key, display_name)
           VALUES (%s, %s, %s, %s, 'Workspace')""",
        (workspace_id, TENANT_ID, account_id, f"ws-{suffix}"),
    )
    conn.execute(
        """INSERT INTO projects (id, tenant_id, workspace_id, account_id, name, description)
           VALUES (%s, %s, %s, %s, %s, '')""",
        (project_id, TENANT_ID, workspace_id, account_id, f"Orders {suffix}"),
    )
    return Account(account_id, project_id)


def _workflow(workflow_id: str, display_name: str) -> dict:
    return {
        "workflow_id": workflow_id,
        "display_name": display_name,
        "enabled": True,
        "groups": [],
        "for_each": [],
        "steps": [
            {
                "step_id": "check",
                "step_kind": "set_variable",
                "display_name": f"{display_name} check",
            }
        ],
    }


@pytest.fixture
def accounts(disposable_db) -> Iterator[Setup]:
    conn = psycopg_runtime.connect(disposable_db.dsn)
    conn.autocommit = False
    store = RegistryDBStore(disposable_db.dsn)
    # Every store read and write joins this one transaction, rolled back below.
    store._set_tx_conn(conn)
    try:
        a, b = _account(conn), _account(conn)
        store.save_workflow(_workflow(KEY, "A intake"), account_id=a.id)
        store.save_workflow(_workflow(A_ONLY, "A only"), account_id=a.id)
        store.save_workflow(_workflow(KEY, "B intake"), account_id=b.id)
        yield Setup(conn, store, a, b)
    finally:
        store._set_tx_conn(None)
        conn.rollback()
        conn.close()


def _rows(conn, sql: str, params: tuple = ()) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return [tuple(row) for row in cur.fetchall()]


class _ProjectStore:
    """The project store calls the service makes, on the test's transaction."""

    def __init__(self, setup: Setup) -> None:
        self.conn = setup.conn
        self._registry = setup.store

    def get_project(self, project_id: Any) -> dict[str, Any] | None:
        rows = _rows(
            self.conn,
            "SELECT id::text, account_id::text, name FROM projects WHERE id = %s",
            (str(project_id),),
        )
        if not rows:
            return None
        project_id, account_id, name = rows[0]
        return {"id": project_id, "account_id": account_id, "name": name}

    def get_workflow(self, workflow_id: str) -> dict[str, Any] | None:
        # Read in the account the service bound, as the platform store does.
        return self._registry.get_workflow(workflow_id)

    def save_project_workflows(
        self, project_id: str, workflow_ids: list[str], *, operator_default_workflow_id: str
    ) -> None:
        self.conn.execute("DELETE FROM project_workflows WHERE project_id = %s", (project_id,))
        for workflow_id in workflow_ids:
            self.conn.execute(
                """INSERT INTO project_workflows (project_id, workflow_id, is_default)
                   VALUES (%s, %s, %s)""",
                (project_id, workflow_id, workflow_id == operator_default_workflow_id),
            )

    def get_project_workflows(
        self, project_id: str, *, enabled_only: bool = True, include_deleted: bool = False
    ) -> list[dict[str, Any]]:
        return [
            {"workflow_id": workflow_id, "is_default": is_default, "enabled": enabled}
            for workflow_id, is_default, enabled in _rows(
                self.conn,
                """SELECT workflow_id, is_default, enabled FROM project_workflows
                   WHERE project_id = %s AND deleted_at IS NULL ORDER BY workflow_id""",
                (project_id,),
            )
        ]


def _choices(setup: Setup):
    def choices(**kwargs: Any) -> list[dict[str, Any]]:
        return list_workflow_choices(
            logger=logging.getLogger(__name__),
            registry_manager_factory=lambda: SimpleNamespace(db_store=setup.store),
            **kwargs,
        )

    return choices


def _service(setup: Setup) -> ProjectCommandService:
    store = _ProjectStore(setup)
    return ProjectCommandService(
        get_logger=lambda: store,
        resolve_workflow_selection=lambda selected, *_args, **_kwargs: (selected, "explicit"),
        list_workflow_choices=_choices(setup),
    )


def _admin(account: Account) -> ScopeContext:
    return ScopeContext(account_id=account.id, actor_id="admin", principal_type="admin")


def test_each_account_is_offered_its_own_workflows(accounts: Setup) -> None:
    choices = _choices(accounts)

    offered_b = {
        row["workflow_id"]: row for row in choices(enabled_only=False, account_id=accounts.b.id)
    }
    offered_a = {
        row["workflow_id"] for row in choices(enabled_only=False, account_id=accounts.a.id)
    }

    assert set(offered_b) == {KEY}
    assert offered_b[KEY]["display_name"] == "B intake"
    assert offered_a == {KEY, A_ONLY}


def test_a_second_account_links_its_own_workflow_to_its_own_project(accounts: Setup) -> None:
    service = _service(accounts)

    result = service.update_project_workflows(
        accounts.b.project,
        ProjectWorkflowBindingsInput(workflow_ids=[KEY], operator_default_workflow_id=KEY),
        scope=_admin(accounts.b),
    ).dump()

    assert result["workflow_ids"] == [KEY]
    assert result["operator_default_workflow_id"] == KEY
    # The link names B's account, so it is B's workflow, not A's with the same key.
    assert _rows(
        accounts.conn,
        "SELECT workflow_id, account_id::text FROM project_workflows WHERE project_id = %s",
        (accounts.b.project,),
    ) == [(KEY, accounts.b.id)]
    # A's project is untouched.
    assert (
        _rows(
            accounts.conn,
            "SELECT workflow_id FROM project_workflows WHERE project_id = %s",
            (accounts.a.project,),
        )
        == []
    )


def test_a_workflow_only_another_account_owns_is_an_unknown_id(accounts: Setup) -> None:
    service = _service(accounts)

    with pytest.raises(ServiceValidationError, match="Unknown workflow_id"):
        service.update_project_workflows(
            accounts.b.project,
            ProjectWorkflowBindingsInput(workflow_ids=[A_ONLY], operator_default_workflow_id=""),
            scope=_admin(accounts.b),
        )

    assert (
        _rows(
            accounts.conn,
            "SELECT workflow_id FROM project_workflows WHERE project_id = %s",
            (accounts.b.project,),
        )
        == []
    )


def test_another_accounts_project_is_refused(accounts: Setup) -> None:
    service = _service(accounts)

    with pytest.raises((ServiceForbiddenError, ServiceNotFoundError)):
        service.update_project_workflows(
            accounts.a.project,
            ProjectWorkflowBindingsInput(workflow_ids=[KEY], operator_default_workflow_id=""),
            scope=_admin(accounts.b),
        )

    assert (
        _rows(
            accounts.conn,
            "SELECT workflow_id FROM project_workflows WHERE project_id = %s",
            (accounts.a.project,),
        )
        == []
    )
