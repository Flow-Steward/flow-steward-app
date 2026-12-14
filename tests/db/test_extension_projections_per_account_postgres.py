"""Extension projections reach every account that enabled the extension (ADR 0084, section 10).

The installation account installs an extension that ships a workflow. Account A
enables it, account B does not: A reaches the workflow projection, B does not.
Disabling it for A hides it from A only; an install that is not active reaches no
other account; the owner's own listing is unchanged. Every test runs in a
transaction that is rolled back.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from core.application.extensions.account_enablement import ExtensionAccountEnablementService
from core.application.extensions.install import DBExtensionInstallStore
from core.application.extensions.runtime_store_db import DBExtensionRuntimeStore
from core.application.management.scope import ScopeContext
from core.application.registry.projected_artifact_rows import list_projections_reaching_account
from core.infrastructure.config.platform_identity import DEFAULT_ACCOUNT_ID, DEFAULT_TENANT_ID

EXTENSION = "acme.order-sync"
RELEASE = "rel_acme_order_sync_1"


def _admin(account_id: str) -> ScopeContext:
    return ScopeContext(
        account_id=account_id, principal_type="admin", auth_source="local", actor_id="ana"
    )


def _account(conn: Any, key: str) -> str:
    account_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO accounts (id, tenant_id, account_key, display_name, is_active)
           VALUES (%s, %s, %s, %s, true)""",
        (account_id, DEFAULT_TENANT_ID, f"{key}-{account_id[:8]}", key),
    )
    return account_id


@pytest.fixture
def world(disposable_db_conn) -> Iterator[dict[str, Any]]:
    conn = disposable_db_conn
    with conn.transaction(force_rollback=True):
        conn.execute(
            """INSERT INTO accounts (id, tenant_id, account_key, display_name, is_active)
               VALUES (%s, %s, 'default', 'Default Account', true)
               ON CONFLICT DO NOTHING""",
            (DEFAULT_ACCOUNT_ID, DEFAULT_TENANT_ID),
        )
        conn.execute(
            """INSERT INTO extension_releases (release_id, extension_id, release_version)
               VALUES (%s, %s, '1.0.0')""",
            (RELEASE, EXTENSION),
        )
        store = DBExtensionInstallStore(conn)
        install = store.install(
            extension_id=EXTENSION,
            version="1.0.0",
            account_id=DEFAULT_ACCOUNT_ID,
            release_id=RELEASE,
        )
        conn.execute(
            """INSERT INTO extension_registry_projections
                   (account_id, install_id, release_id, extension_id, artifact_kind,
                    artifact_id, artifact_ref, projection_jsonb, is_active)
               VALUES (%s, %s, %s, %s, 'workflow', 'order_intake', 'workflow:order_intake',
                       '{"workflow_id": "order_intake", "display_name": "Order intake"}'::jsonb,
                       true)""",
            (DEFAULT_ACCOUNT_ID, install.install_id, RELEASE, EXTENSION),
        )
        yield {
            "conn": conn,
            "install": install,
            "runtime": DBExtensionRuntimeStore(conn),
            "a": _account(conn, "company-a"),
            "b": _account(conn, "company-b"),
            "service": ExtensionAccountEnablementService(
                get_install_store=lambda: store,
                get_enablement_store=lambda: store.account_enablements,
            ),
        }


def _workflows(world: dict[str, Any], account_id: str, *, only_active: bool = True) -> list[str]:
    return [
        row.artifact_id
        for row in list_projections_reaching_account(
            world["runtime"],
            account_id=account_id,
            artifact_kind="workflow",
            only_active=only_active,
        )
    ]


def test_only_an_account_that_enabled_the_extension_reaches_its_workflows(world) -> None:
    a, b = world["a"], world["b"]
    assert _workflows(world, a) == []

    world["service"].enable(EXTENSION, scope=_admin(a))

    assert _workflows(world, a) == ["order_intake"]
    assert _workflows(world, a, only_active=False) == ["order_intake"]
    assert _workflows(world, b) == []
    assert _workflows(world, b, only_active=False) == []
    # The owner's own listing is unchanged, and the plain call stays owner-only.
    assert _workflows(world, DEFAULT_ACCOUNT_ID) == ["order_intake"]
    assert world["runtime"].list_projections(account_id=a, artifact_kind="workflow") == []


def test_disabling_for_one_account_hides_the_workflows_there_only(world) -> None:
    a, b = world["a"], world["b"]
    world["service"].enable(EXTENSION, scope=_admin(a))
    world["service"].enable(EXTENSION, scope=_admin(b))

    world["service"].disable(EXTENSION, scope=_admin(a))

    assert _workflows(world, a) == []
    assert _workflows(world, a, only_active=False) == []
    assert _workflows(world, b) == ["order_intake"]


def test_an_install_that_is_not_active_reaches_no_other_account(world) -> None:
    a = world["a"]
    world["service"].enable(EXTENSION, scope=_admin(a))
    world["conn"].execute(
        "UPDATE extension_installs SET state = 'disabled' WHERE install_id = %s",
        (world["install"].install_id,),
    )

    assert _workflows(world, a, only_active=False) == []
