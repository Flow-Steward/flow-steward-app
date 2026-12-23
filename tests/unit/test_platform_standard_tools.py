"""Shipped Standard Tools are platform objects (ADR 0084, section 9).

Every account reads and uses a row without an account; only the installation
account changes it. A row of an account stays visible to that account only.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.management.command_services_agent import AgentCommandService
from core.application.management.command_services_agent_rules import (
    require_row_writable,
    row_in_account_scope,
)
from core.application.management.command_services_skill import SkillCommandService
from core.application.management.command_services_tool import ToolCommandService
from core.application.management.errors import ServiceForbiddenError, ServiceNotFoundError
from core.application.management.scope import ScopeContext
from core.application.registry.builtin_standard_tools import builtin_standard_tool_ids
from core.application.registry.db_store_tools_mixin import _is_platform_standard_tool
from core.application.workflows.discovery.scoped_capability_catalog import (
    ScopedCapabilityCatalog,
)

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "db/migrations/20261214100000_platform_standard_tools.sql"
COMPANY = "44444444-4444-4444-8444-444444444444"
OTHER_COMPANY = "55555555-5555-4555-8555-555555555555"


def _admin(account_id: str) -> ScopeContext:
    return ScopeContext(account_id=account_id, actor_id="admin", principal_type="admin")


def _platform_tool(tool_id: str = "std.text") -> dict:
    return {
        "tool_id": tool_id,
        "display_name": "Text",
        "enabled": True,
        "account_id": None,
        "scope_kind": "system",
    }


# -- which saves are platform rows -------------------------------------------------


@pytest.mark.parametrize("account_id", ["", DEFAULT_ACCOUNT_ID])
def test_a_shipped_standard_tool_saved_by_the_installation_is_a_platform_row(account_id):
    for tool_id in builtin_standard_tool_ids():
        assert _is_platform_standard_tool(
            tool_id,
            account_id=account_id,
            project_id="",
            source_install_id="",
            scope_kind="system",
        )


@pytest.mark.parametrize(
    ("tool_id", "account_id", "project_id", "source_install_id", "scope_kind"),
    [
        ("std.text", COMPANY, "", "", "system"),
        ("std.text", DEFAULT_ACCOUNT_ID, "project-1", "", "project"),
        ("std.text", "", "", "install-1", "system"),
        ("std.text", "", "", "", "account"),
        ("workflow_ops", "", "", "", "system"),
        ("company.tool", "", "", "", "system"),
    ],
)
def test_no_other_save_becomes_a_platform_row(
    tool_id, account_id, project_id, source_install_id, scope_kind
):
    assert not _is_platform_standard_tool(
        tool_id,
        account_id=account_id,
        project_id=project_id,
        source_install_id=source_install_id,
        scope_kind=scope_kind,
    )


# -- reads: every account sees a platform row, only its own account rows ----------


def test_every_account_reads_a_platform_row_and_only_its_own_rows():
    assert row_in_account_scope(_platform_tool(), _admin(COMPANY)) is True
    assert row_in_account_scope(_platform_tool(), _admin(DEFAULT_ACCOUNT_ID)) is True
    own = {**_platform_tool("company.tool"), "account_id": COMPANY, "scope_kind": "account"}
    assert row_in_account_scope(own, _admin(COMPANY)) is True
    assert row_in_account_scope(own, _admin(OTHER_COMPANY)) is False
    installation_row = {**_platform_tool("workflow_ops"), "account_id": DEFAULT_ACCOUNT_ID}
    assert row_in_account_scope(installation_row, _admin(COMPANY)) is False


def test_the_capability_catalog_shows_a_platform_system_tool_to_every_account():
    catalog = ScopedCapabilityCatalog(MagicMock())
    for account_id in (COMPANY, DEFAULT_ACCOUNT_ID):
        assert catalog._row_visible(
            _platform_tool(),
            capability_type="tool",
            scope={"account_id": account_id},
            project_id="",
        )
    # A system row an account owns stays that account's.
    owned_system = {**_platform_tool("workflow_ops"), "account_id": DEFAULT_ACCOUNT_ID}
    assert not catalog._row_visible(
        owned_system, capability_type="tool", scope={"account_id": COMPANY}, project_id=""
    )


# -- writes: only the installation account changes a platform row -----------------


def test_a_platform_row_is_changed_only_from_the_installation_account():
    with pytest.raises(ServiceForbiddenError):
        require_row_writable(_platform_tool(), _admin(COMPANY))
    require_row_writable(_platform_tool(), _admin(DEFAULT_ACCOUNT_ID))
    require_row_writable({**_platform_tool(), "account_id": COMPANY}, _admin(COMPANY))


def test_a_role_of_the_installation_account_changes_only_its_own_rows():
    """ADR 0076 §8c: a role opens the company's tools, never the platform's."""
    role = ScopeContext(
        account_id=DEFAULT_ACCOUNT_ID,
        actor_id="ana",
        principal_type="viewer",
        permissions=frozenset({"registry.read"}),
        project_permissions={"project-x": frozenset({"tools.manage"})},
    )
    with pytest.raises(ServiceForbiddenError):
        require_row_writable(_platform_tool(), role)
    require_row_writable({**_platform_tool(), "account_id": DEFAULT_ACCOUNT_ID}, role)


def _tool_service(db) -> ToolCommandService:
    return ToolCommandService(
        get_db=lambda: db,
        reload_registry=MagicMock(),
        get_tool_validation=lambda *_args: {"valid": True},
        format_validation_error_detail=lambda **kwargs: kwargs,
    )


@pytest.mark.parametrize("operation", ["toggle", "delete"])
def test_a_company_admin_cannot_toggle_or_delete_a_platform_tool(operation):
    db = MagicMock()
    db.get_tool.return_value = _platform_tool()
    service = _tool_service(db)

    with pytest.raises(ServiceForbiddenError):
        if operation == "toggle":
            service.toggle_tool("std.text", scope=_admin(COMPANY))
        else:
            service.delete_tool("std.text", scope=_admin(COMPANY))

    db.toggle_tool.assert_not_called()
    db.delete_tool.assert_not_called()


def test_a_company_admin_cannot_toggle_another_companys_tool():
    db = MagicMock()
    db.get_tool.return_value = {**_platform_tool("company.tool"), "account_id": OTHER_COMPANY}

    with pytest.raises(ServiceNotFoundError):
        _tool_service(db).toggle_tool("company.tool", scope=_admin(COMPANY))

    db.toggle_tool.assert_not_called()


def test_a_company_admin_cannot_toggle_or_delete_a_platform_agent():
    db = MagicMock()
    db.get_agent.return_value = {"agent_id": "shared", "account_id": None, "enabled": True}
    service = AgentCommandService(get_db=lambda: db, reload_registry=MagicMock())

    with pytest.raises(ServiceForbiddenError):
        service.toggle_agent("shared", scope=_admin(COMPANY))
    with pytest.raises(ServiceForbiddenError):
        service.delete_agent("shared", scope=_admin(COMPANY))

    db.toggle_agent.assert_not_called()
    db.delete_agent.assert_not_called()


def test_a_company_admin_cannot_toggle_or_delete_a_platform_skill():
    db = MagicMock()
    db.get_skill.return_value = {"skill_id": "shared", "account_id": None, "enabled": True}
    service = SkillCommandService(get_db=lambda: db, reload_registry=MagicMock())

    with pytest.raises(ServiceForbiddenError):
        service.toggle_skill("shared", scope=_admin(COMPANY))
    with pytest.raises(ServiceForbiddenError):
        service.delete_skill("shared", scope=_admin(COMPANY))

    db.toggle_skill.assert_not_called()
    db.delete_skill.assert_not_called()


# -- the migration -----------------------------------------------------------------


def test_the_migration_changes_only_the_shipped_installation_rows():
    sql = MIGRATION.read_text(encoding="utf-8")
    for tool_id in builtin_standard_tool_ids():
        assert f"'{tool_id}'" in sql
    assert "'workflow_ops'" not in sql
    assert "account_id = '00000000-0000-0000-0000-000000000002'::uuid" in sql
    assert "project_id IS NULL" in sql
    assert "source_install_id IS NULL" in sql
    assert "DELETE" not in sql.upper().replace("DELETES NO ROW", "")


def test_the_migration_is_recorded():
    manifest = json.loads((ROOT / "db/released_migrations.json").read_text(encoding="utf-8"))
    content = MIGRATION.read_text(encoding="utf-8")
    assert (
        manifest["migrations"][MIGRATION.name]
        == hashlib.sha256(content.encode("utf-8")).hexdigest()
    )
