"""Two companies use the same agent, skill and tool ids (ADR 0084, section 11).

On a real database two accounts create an agent, a skill and a tool with the same
ids. Each account reads, updates, toggles, deletes, trashes and restores only its
own row; a save in one account never writes the other's row; a workflow step uses
its own account's agent and skill; the process-wide caches never serve another
account's row; platform rows are shared and changed only from the installation
account. The database rules behind it fail closed when a writer bypasses the
store. Every test runs on the disposable audit database inside a transaction that
is rolled back.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest

from core.application.management.command_services_trash import TrashLifecycleService
from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext
from core.application.registry.agent_registry import AgentRegistry
from core.application.registry.catalog_owner import PlatformCatalogWriteError
from core.application.registry.db_store import RegistryDBStore
from core.application.registry.skill_registry import SkillRegistry
from core.application.registry.tool_registry import ToolRegistry
from core.application.registry.workflow_account import (
    installation_account_scope,
    workflow_account_scope,
)
from core.infrastructure.db import psycopg_runtime

TENANT_ID = "00000000-0000-0000-0000-000000000001"


@dataclass(frozen=True)
class Registry:
    conn: Any
    store: RegistryDBStore
    a: str
    b: str
    agent: str
    skill: str
    tool: str


def _account(conn) -> str:
    account_id = str(uuid.uuid4())
    suffix = uuid.uuid4().hex[:8]
    conn.execute(
        """INSERT INTO accounts (id, tenant_id, account_key, display_name, is_active)
           VALUES (%s, %s, %s, %s, true)""",
        (account_id, TENANT_ID, f"co-{suffix}", f"Company {suffix}"),
    )
    return account_id


@pytest.fixture
def registry(disposable_db) -> Iterator[Registry]:
    conn = psycopg_runtime.connect(disposable_db.dsn)
    conn.autocommit = False
    store = RegistryDBStore(disposable_db.dsn)
    # Every store read and write joins this one transaction, rolled back below.
    store._set_tx_conn(conn)
    suffix = uuid.uuid4().hex[:8]
    try:
        yield Registry(
            conn,
            store,
            _account(conn),
            _account(conn),
            f"writer_{suffix}",
            f"summarize_{suffix}",
            f"lookup_{suffix}",
        )
    finally:
        store._set_tx_conn(None)
        conn.rollback()
        conn.close()


def _rows(conn, sql: str, params: tuple = ()) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return [tuple(row.values()) if isinstance(row, dict) else tuple(row) for row in cur]


def _skill(registry: Registry, name: str) -> dict:
    return {
        "skill_id": registry.skill,
        "display_name": name,
        "description": name,
        "expected_inputs": [{"name": "text", "type": "text"}],
        "expected_outputs": [{"name": f"{name.split()[0].lower()}_summary", "type": "text"}],
    }


def _tool(registry: Registry, name: str) -> dict:
    return {
        "tool_id": registry.tool,
        "display_name": name,
        "enabled": True,
        "interface": {},
        "implementation": {},
        "config": {},
    }


def _agent(registry: Registry, name: str) -> dict:
    return {
        "agent_id": registry.agent,
        "display_name": name,
        "prompts": {"system": f"{name} instructions"},
        "skills": [registry.skill],
        "tools": [registry.tool],
    }


def _create_all(registry: Registry) -> None:
    """Each account creates the agent, skill and tool under the same ids."""
    for account, label in ((registry.a, "A"), (registry.b, "B")):
        with workflow_account_scope(account):
            registry.store.save_skill(_skill(registry, f"{label} skill"), create_only=True)
            registry.store.save_tool(_tool(registry, f"{label} tool"))
            registry.store.save_agent(_agent(registry, f"{label} agent"), create_only=True)


def _name(row: dict | None) -> str | None:
    return None if row is None else row.get("display_name")


def test_the_id_keys_are_per_account(registry: Registry) -> None:
    constraints = _rows(
        registry.conn,
        "SELECT conname FROM pg_constraint WHERE conname = ANY(%s)",
        (
            [
                "registry_agents_agent_id_key",
                "registry_skills_skill_id_key",
                "registry_tools_tool_id_key",
            ],
        ),
    )
    assert constraints == []


def test_two_accounts_use_the_same_ids_and_each_reads_its_own(registry: Registry) -> None:
    store = registry.store
    _create_all(registry)

    for account, label in ((registry.a, "A"), (registry.b, "B")):
        with workflow_account_scope(account):
            assert _name(store.get_agent(registry.agent)) == f"{label} agent"
            assert _name(store.get_skill(registry.skill)) == f"{label} skill"
            assert _name(store.get_tool(registry.tool)) == f"{label} tool"
            skills = store.get_agent_skills(registry.agent)
            assert [row["display_name"] for row in skills] == [f"{label} skill"]
            tools = store.get_agent_tools(registry.agent)
            assert [row["display_name"] for row in tools] == [f"{label} tool"]
            outputs = [row["name"] for row in store.get_skill_outputs(registry.skill)]
            assert outputs == [f"{label.lower()}_summary"]
            assert store.get_agents_using_skill(registry.skill) == [registry.agent]
        # An explicit account reads that account's row whatever is bound.
        assert _name(store.get_agent(registry.agent, account_id=account)) == f"{label} agent"

    # With no account, two accounts use the id and none is the installation's.
    assert store.get_agent(registry.agent) is None
    assert store.get_skill(registry.skill) is None
    assert store.get_tool(registry.tool) is None
    owners = _rows(
        registry.conn,
        "SELECT skill_owner FROM registry_agent_skills WHERE agent_id = %s ORDER BY 1",
        (registry.agent,),
    )
    assert owners == sorted([(registry.a,), (registry.b,)])


def test_a_create_in_one_account_conflicts_only_with_its_own_row(registry: Registry) -> None:
    _create_all(registry)
    from core.application.registry.db_store_common import RegistryCreateConflictError

    with workflow_account_scope(registry.a), pytest.raises(RegistryCreateConflictError):
        registry.store.save_agent(_agent(registry, "A again"), create_only=True)
    with workflow_account_scope(registry.b):
        assert _name(registry.store.get_agent(registry.agent)) == "B agent"
    assert registry.store.registry_entity_reserved("agent", registry.agent, account_id=registry.a)
    third = _account(registry.conn)
    assert not registry.store.registry_entity_reserved("agent", registry.agent, account_id=third)


def test_update_toggle_and_delete_change_only_the_callers_row(registry: Registry) -> None:
    store = registry.store
    _create_all(registry)

    with workflow_account_scope(registry.a):
        store.save_agent(_agent(registry, "A renamed"))
        store.save_skill(_skill(registry, "A renamed skill"))
        assert store.toggle_agent(registry.agent) is False
        assert store.toggle_skill(registry.skill) is False
        assert store.toggle_tool(registry.tool) is False
        store.delete_tool(registry.tool)
        store.delete_skill(registry.skill)
        store.delete_agent(registry.agent)
        assert store.get_agent(registry.agent) is None

    with workflow_account_scope(registry.b):
        agent = store.get_agent(registry.agent)
        skill = store.get_skill(registry.skill)
        tool = store.get_tool(registry.tool)
        assert (_name(agent), agent["enabled"]) == ("B agent", True)
        assert (_name(skill), skill["enabled"]) == ("B skill", True)
        assert (_name(tool), tool["enabled"]) == ("B tool", True)
        assert [row["name"] for row in store.get_skill_outputs(registry.skill)] == ["b_summary"]

    # History is kept per account: B reads only its own entries.
    history = store.get_entity_history("agent", registry.agent, account_id=registry.b)
    assert history
    assert {str(entry.get("account_id") or "") for entry in history} <= {registry.b, ""}
    assert all("renamed" not in str(entry.get("snapshot")) for entry in history)


def test_a_save_without_an_account_writes_the_bound_accounts_row(registry: Registry) -> None:
    store = registry.store
    with workflow_account_scope(registry.a):
        store.save_tool(_tool(registry, "A tool"))
    # B saves the same id without naming an account: B gets its own row, A's stays.
    with workflow_account_scope(registry.b):
        store.save_tool(_tool(registry, "B tool"))
    rows = _rows(
        registry.conn,
        "SELECT owner_key, display_name FROM registry_tools WHERE tool_id = %s ORDER BY 2",
        (registry.tool,),
    )
    assert rows == [(registry.a, "A tool"), (registry.b, "B tool")]


def test_another_accounts_only_row_is_invisible(registry: Registry) -> None:
    store = registry.store
    with workflow_account_scope(registry.a):
        store.save_skill(_skill(registry, "A skill"))
        store.save_tool(_tool(registry, "A tool"))
        store.save_agent(_agent(registry, "A agent"))
    with workflow_account_scope(registry.b):
        assert store.get_agent(registry.agent) is None
        assert store.get_skill(registry.skill) is None
        assert store.get_tool(registry.tool) is None
        assert store.get_agent_skills(registry.agent) == []
        assert store.get_agents_using_skill(registry.skill) == []
        with pytest.raises(KeyError):
            store.toggle_agent(registry.agent)
        with pytest.raises(KeyError):
            store.delete_skill(registry.skill)
        # B's agent may not use A's skill: the skill is outside B's scope.
        from core.application.registry.agent_relationship_errors import (
            AgentRelationshipValidationError,
        )

        with pytest.raises(AgentRelationshipValidationError):
            store.save_agent({**_agent(registry, "B agent"), "tools": []})
    with workflow_account_scope(registry.a):
        assert store.get_agent(registry.agent)["enabled"] is True


def test_platform_rows_are_shared_and_changed_only_from_the_installation(
    registry: Registry,
) -> None:
    store, conn = registry.store, registry.conn
    platform_skill = f"platform_{registry.skill}"
    conn.execute(
        """INSERT INTO registry_skills (skill_id, display_name, account_id, scope_kind)
           VALUES (%s, 'Platform skill', NULL, 'system')""",
        (platform_skill,),
    )
    for account in (registry.a, registry.b):
        with workflow_account_scope(account):
            assert _name(store.get_skill(platform_skill)) == "Platform skill"
    assert _name(store.get_skill(platform_skill)) == "Platform skill"

    with workflow_account_scope(registry.b):
        with pytest.raises(PlatformCatalogWriteError):
            store.toggle_skill(platform_skill)
        with pytest.raises(PlatformCatalogWriteError):
            store.save_skill({"skill_id": platform_skill, "display_name": "Taken over"})
    with installation_account_scope():
        assert store.toggle_skill(platform_skill) is False
    # The database refuses an account row with a platform id.
    with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
        conn.execute(
            """INSERT INTO registry_skills (skill_id, display_name, account_id, scope_kind)
               VALUES (%s, 'Shadow', %s, 'account')""",
            (platform_skill, registry.a),
        )

    # Both accounts' agents use the platform skill.
    for account, label in ((registry.a, "A"), (registry.b, "B")):
        with workflow_account_scope(account):
            store.save_agent(
                {**_agent(registry, f"{label} agent"), "skills": [platform_skill], "tools": []}
            )
    owners = _rows(
        conn,
        "SELECT agent_owner, skill_owner FROM registry_agent_skills WHERE skill_id = %s ORDER BY 1",
        (platform_skill,),
    )
    assert owners == sorted([(registry.a, ""), (registry.b, "")])
    # Accepted side effect: removing that platform skill would remove the
    # assignments of one agent id in two accounts in one statement; it fails closed.
    with pytest.raises(psycopg.errors.CardinalityViolation), conn.transaction():
        conn.execute(
            "DELETE FROM registry_skills WHERE owner_key = '' AND skill_id = %s",
            (platform_skill,),
        )


def test_a_step_uses_its_own_accounts_agent_and_skill(registry: Registry) -> None:
    store, conn = registry.store, registry.conn
    _create_all(registry)
    a_only = f"a_only_{registry.agent}"
    with workflow_account_scope(registry.a):
        store.save_agent({**_agent(registry, "A only"), "agent_id": a_only})
    workflow_key = f"wf_{uuid.uuid4().hex[:8]}"
    for account in (registry.a, registry.b):
        conn.execute(
            "INSERT INTO registry_workflows (workflow_key, display_name, account_id)"
            " VALUES (%s, 'Flow', %s)",
            (workflow_key, account),
        )
        conn.execute(
            """INSERT INTO registry_workflow_steps
                   (account_id, owner_workflow_id, step_id, agent_id, skill_id)
               VALUES (%s, %s, 'write', %s, %s)""",
            (account, workflow_key, registry.agent, registry.skill),
        )
    for account, label in ((registry.a, "A"), (registry.b, "B")):
        with workflow_account_scope(account):
            workflow = store.get_workflow(workflow_key)
        step = workflow["steps"][0]
        assert step["agent_display_name"] == f"{label} agent"
        assert step["skill_display_name"] == f"{label} skill"

    # B's step cannot name an agent only A has.
    with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
        conn.execute(
            """INSERT INTO registry_workflow_steps
                   (account_id, owner_workflow_id, step_id, agent_id)
               VALUES (%s, %s, 'stray', %s)""",
            (registry.b, workflow_key, a_only),
        )


def test_caches_never_serve_another_accounts_row(registry: Registry) -> None:
    store = registry.store
    _create_all(registry)
    agents, skills, tools = AgentRegistry(store), SkillRegistry(store), ToolRegistry(store)

    for account, label in ((registry.a, "A"), (registry.b, "B")):
        # A job of the account runs with the account bound.
        with workflow_account_scope(account):
            assert agents.get_agent(registry.agent).display_name == f"{label} agent"
            assert skills.get_skill(registry.skill).display_name == f"{label} skill"
            assert tools.get_tool(registry.tool).display_name == f"{label} tool"
            ids = [manifest.agent_id for manifest in agents.list_all()]
            assert ids.count(registry.agent) == 1
    assert agents.get_agent(registry.agent) is None
    assert tools.get_tool(registry.tool) is None
    third = _account(registry.conn)
    with workflow_account_scope(third):
        assert agents.get_agent(registry.agent) is None
        assert skills.get_skill(registry.skill) is None


class _TrashStore:
    """The trash service's store, on the test transaction."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn

    def _table_exists(self, table: str) -> bool:
        return bool(
            _rows(self.conn, "SELECT to_regclass(%s) IS NOT NULL", (f"public.{table}",))[0][0]
        )

    def _column_exists(self, table: str, column: str) -> bool:
        return bool(
            _rows(
                self.conn,
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = %s AND column_name = %s",
                (table, column),
            )
        )


def _admin(account_id: str) -> ScopeContext:
    return ScopeContext(account_id=account_id, actor_id="s4-test", principal_type="admin")


def test_trash_and_restore_touch_only_the_callers_row(registry: Registry) -> None:
    store = registry.store
    _create_all(registry)
    trash_store = _TrashStore(registry.conn)
    service = TrashLifecycleService(
        get_logger=lambda: trash_store,
        get_audit_store=lambda: SimpleNamespace(log_action=lambda **_: None),
    )

    service.trash("registry_agent", registry.agent, scope=_admin(registry.a))
    assert store.get_agent(registry.agent, account_id=registry.a) is None
    assert _name(store.get_agent(registry.agent, account_id=registry.b)) == "B agent"

    # B's row is not trashed, and A's trashed row is not B's to restore.
    with pytest.raises(ServiceNotFoundError):
        service.restore("registry_agent", registry.agent, scope=_admin(registry.b))
    service.restore("registry_agent", registry.agent, scope=_admin(registry.a))
    assert _name(store.get_agent(registry.agent, account_id=registry.a)) == "A agent"
    markers = _rows(
        registry.conn,
        "SELECT action, account_id::text FROM registry_changelog "
        "WHERE entity_type = 'agent' AND entity_id = %s AND action IN ('trash', 'restore')",
        (registry.agent,),
    )
    assert sorted(markers) == [("restore", registry.a), ("trash", registry.a)]


def test_the_database_rules_fail_closed_for_a_writer_without_the_owner(
    registry: Registry,
) -> None:
    conn = registry.conn
    _create_all(registry)

    # One statement that reaches the rows of one id in two accounts is refused.
    with pytest.raises(psycopg.errors.CardinalityViolation), conn.transaction():
        conn.execute(
            "UPDATE registry_agents SET enabled = false WHERE agent_id = %s", (registry.agent,)
        )
    with pytest.raises(psycopg.errors.CardinalityViolation), conn.transaction():
        conn.execute("DELETE FROM registry_tools WHERE tool_id = %s", (registry.tool,))
    with pytest.raises(psycopg.errors.CardinalityViolation), conn.transaction():
        conn.execute("DELETE FROM registry_skill_outputs WHERE skill_id = %s", (registry.skill,))
    # A row that names the id without its owner cannot pick one of two accounts.
    with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
        conn.execute(
            "INSERT INTO registry_agent_inputs (agent_id, name, type) VALUES (%s, 'x', 'text')",
            (registry.agent,),
        )
    with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
        conn.execute(
            "DELETE FROM registry_agent_tools WHERE agent_owner = %s AND agent_id = %s",
            (registry.a, registry.agent),
        )
        conn.execute(
            "INSERT INTO registry_agent_tools (agent_owner, agent_id, tool_id, sort_order)"
            " VALUES (%s, %s, %s, 9)",
            (registry.a, registry.agent, registry.tool),
        )
    # A row may not name another account's skill as its own account's.
    with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
        conn.execute(
            "UPDATE registry_agent_skills SET skill_owner = %s"
            " WHERE agent_owner = %s AND agent_id = %s",
            (str(uuid.uuid4()), registry.a, registry.agent),
        )
    rows = _rows(
        conn,
        "SELECT owner_key, enabled FROM registry_agents WHERE agent_id = %s ORDER BY 1",
        (registry.agent,),
    )
    assert rows == sorted([(registry.a, True), (registry.b, True)])
