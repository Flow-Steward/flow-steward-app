"""Extension workflow projections in an account that enabled the extension (ADR 0084, section 10)."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from core.application.management.command_services_project_workflow_bindings_mixin import (
    ENABLED_INSTALL_DERIVATION,
    _account_owns_install,
)
from core.application.registry.projected_artifact_rows import (
    _durable_projection_install_id,
    list_projections_reaching_account,
)

INSTALL = "pi_acme"
OWNER = "00000000-0000-0000-0000-000000000002"
COMPANY = "66666666-6666-4666-8666-666666666666"


class _Store:
    def __init__(self, owners: dict[str, str]) -> None:
        self.owners = owners
        self.queries: list[tuple] = []

    @contextmanager
    def _cursor(self):
        store = self

        class _Cursor:
            def execute(self, _sql: str, params: tuple) -> None:
                store.queries.append(params)
                self.params = params

            def fetchone(self):
                install_id, account_id = self.params
                return (1,) if store.owners.get(install_id) == account_id else None

        yield _Cursor()


def test_only_the_installs_own_account_owns_it():
    store = _Store({INSTALL: OWNER})
    assert _account_owns_install(store, install_id=INSTALL, account_id=OWNER)
    assert not _account_owns_install(store, install_id=INSTALL, account_id=COMPANY)


def test_an_enabled_accounts_anchor_is_tied_to_its_install_for_hiding():
    anchor = {
        "workflow_id": f"extension.{INSTALL}.order_intake",
        "account_id": COMPANY,
        "source_install_id": None,
        "derived_from_kind": ENABLED_INSTALL_DERIVATION,
        "derived_from_ref": INSTALL,
    }
    assert _durable_projection_install_id(anchor) == INSTALL
    assert _durable_projection_install_id({"workflow_id": "own", "derived_from_ref": "x"}) == ""


class _RuntimeWithEnablement:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def list_projections(self, **kwargs: Any) -> list[str]:
        self.calls.append(kwargs)
        return ["reached"]


class _RuntimeWithoutEnablement:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def list_projections(
        self, *, account_id: str, artifact_kind: str = "", only_active: bool = True
    ) -> list[str]:
        self.calls.append(
            {"account_id": account_id, "artifact_kind": artifact_kind, "only_active": only_active}
        )
        return ["own"]


def test_projections_are_read_with_the_accounts_enablements():
    runtime = _RuntimeWithEnablement()
    assert list_projections_reaching_account(
        runtime, account_id=COMPANY, artifact_kind="workflow"
    ) == ["reached"]
    assert runtime.calls == [
        {
            "account_id": COMPANY,
            "artifact_kind": "workflow",
            "only_active": True,
            "include_enabled": True,
        }
    ]


def test_a_store_without_enablements_answers_with_the_accounts_own():
    runtime = _RuntimeWithoutEnablement()
    assert list_projections_reaching_account(runtime, account_id=COMPANY) == ["own"]
    assert runtime.calls == [{"account_id": COMPANY, "artifact_kind": "", "only_active": True}]
