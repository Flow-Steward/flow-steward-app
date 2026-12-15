# ruff: noqa: F403, F405
# mypy: ignore-errors
"""An agent's skills, tools and contract rows, keyed by the agent's owner.

Every method names an agent by id and resolves it within the acting account
(:mod:`core.application.registry.catalog_owner`): the account the caller names,
else the bound one. Internal callers that already hold the row pass its
``owner_key``. Child rows are read and written by ``(agent_owner, agent_id)``, and
a skill or tool an agent uses is the one the agent's account sees (its own or a
platform row), stored with its owner.
"""

from __future__ import annotations

from core.application.registry.agent_relationship_errors import (
    AgentRelationshipConflictError,
    AgentRelationshipReadinessError,
    AgentRelationshipValidationError,
    new_readiness_errors,
)
from core.application.registry.catalog_owner import (
    PLATFORM_OWNER,
    resolve_catalog_owner,
    visible_owner_sql,
)
from core.application.registry.db_store_agent_contract_mixin import (
    RegistryDBStoreAgentContractMixin,
)

from .db_store_common import *  # NOSONAR


class RegistryDBStoreAgentRelationshipsMixin(RegistryDBStoreAgentContractMixin):
    def _agent_owner_cur(
        self,
        cur,
        agent_id: str,
        *,
        account_id: str | None = None,
        owner_key: str | None = None,
        live_only: bool = False,
    ) -> str | None:
        """The owner key of the agent *agent_id* names (exact *owner_key* wins)."""
        if owner_key is not None:
            return str(owner_key).strip()
        return resolve_catalog_owner(
            cur, "agent", agent_id, account_id=account_id, live_only=live_only
        )

    def _agent_owner(
        self, agent_id: str, *, account_id: str | None = None, owner_key: str | None = None
    ) -> str | None:
        if owner_key is not None:
            return str(owner_key).strip()
        with self._cursor() as cur:
            return self._agent_owner_cur(cur, agent_id, account_id=account_id)

    def _lock_agent_relationship_parent(
        self,
        cur,
        agent_id: str,
        *,
        owner_key: str | None = None,
        account_id: str | None = None,
    ) -> dict:
        """Serialize every relationship writer on the owning agent row."""
        owner = self._agent_owner_cur(cur, agent_id, account_id=account_id, owner_key=owner_key)
        if owner is None:
            raise KeyError(f"Agent '{agent_id}' not found")
        cur.execute(
            "SELECT agent_id, account_id, owner_key, enabled FROM registry_agents"
            " WHERE owner_key = %s AND agent_id = %s FOR UPDATE",
            (owner, agent_id),
        )
        row = cur.fetchone()
        if not row:
            raise KeyError(f"Agent '{agent_id}' not found")
        locked = dict(row)
        locked.setdefault("owner_key", owner)
        return locked

    @staticmethod
    def _relationship_owner(agent: dict) -> str:
        return str((agent or {}).get("owner_key") or "").strip()

    @staticmethod
    def _require_relationship_capabilities_in_scope(
        cur,
        *,
        account_id: str,
        table_name: str,
        id_column: str,
        values: list[str],
    ) -> dict[str, str]:
        """The owner of each skill or tool the agent's account sees; refuse the rest.

        An account agent uses its account's rows and platform rows; a platform agent
        uses platform rows only. Returns ``{id: owner_key}``.
        """
        if not values:
            return {}
        if account_id:
            cur.execute(
                f"""SELECT {id_column}, owner_key FROM {table_name}
                    WHERE {id_column} = ANY(%s)
                      AND deleted_at IS NULL
                      AND {visible_owner_sql("")}""",
                (values, account_id),
            )
        else:
            cur.execute(
                f"""SELECT {id_column}, owner_key FROM {table_name}
                    WHERE {id_column} = ANY(%s)
                      AND deleted_at IS NULL
                      AND owner_key = ''""",
                (values,),
            )
        owners: dict[str, str] = {}
        for row in cur.fetchall():
            value = str(row.get(id_column) or "")
            owner = str(row.get("owner_key") or "")
            # An id is a platform id or an account id, never both; prefer the
            # account's own row should both ever be visible.
            if value not in owners or owner:
                owners[value] = owner
        missing = [value for value in values if value not in owners]
        if missing:
            raise AgentRelationshipValidationError(
                {
                    "valid": False,
                    "errors": [
                        {
                            "message": "Skill or tool is outside the agent account scope",
                            "ids": missing,
                        }
                    ],
                    "warnings": [],
                }
            )
        return owners

    def _write_agent_relationship_rows(
        self,
        cur,
        *,
        agent_id: str,
        agent_owner: str,
        skills: list[str],
        skill_owners: dict[str, str],
        skill_prompts: dict[str, str],
        tools: list[str],
        tool_owners: dict[str, str],
    ) -> None:
        cur.execute(
            "DELETE FROM registry_agent_skills WHERE agent_owner = %s AND agent_id = %s",
            (agent_owner, agent_id),
        )
        for i, skill_id in enumerate(skills):
            cur.execute(
                """INSERT INTO registry_agent_skills
                   (agent_owner, agent_id, skill_owner, skill_id, sort_order, skill_prompt)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (
                    agent_owner,
                    agent_id,
                    skill_owners.get(skill_id, PLATFORM_OWNER),
                    skill_id,
                    i,
                    skill_prompts.get(skill_id, ""),
                ),
            )
        cur.execute(
            "DELETE FROM registry_agent_tools WHERE agent_owner = %s AND agent_id = %s",
            (agent_owner, agent_id),
        )
        for i, tool_id in enumerate(tools):
            cur.execute(
                """INSERT INTO registry_agent_tools
                   (agent_owner, agent_id, tool_owner, tool_id, sort_order)
                   VALUES (%s, %s, %s, %s, %s)""",
                (agent_owner, agent_id, tool_owners.get(tool_id, PLATFORM_OWNER), tool_id, i),
            )

    def get_agent_skills(self, agent_id: str, *, owner_key: str | None = None) -> list[dict]:
        with self._cursor() as cur:
            owner = self._agent_owner_cur(cur, agent_id, owner_key=owner_key)
            if owner is None:
                return []
            cur.execute(
                """SELECT ac.skill_id, ac.sort_order, ac.skill_prompt,
                          c.display_name, c.category, c.description, c.enabled
                   FROM registry_agent_skills ac
                   JOIN registry_skills c
                     ON c.owner_key = ac.skill_owner AND c.skill_id = ac.skill_id
                   WHERE ac.agent_owner = %s AND ac.agent_id = %s ORDER BY ac.sort_order""",
                (owner, agent_id),
            )
            return [dict(r) for r in cur.fetchall()]

    def list_agent_skill_pairs(
        self,
        agent_id: str | None = None,
        enabled_only: bool = True,
        *,
        account_id: str | None = None,
    ) -> list[dict]:
        """Return valid agent+skill pairs for quick workflow step creation.

        Only the agents the acting account sees (its own and platform agents).
        """
        from core.application.registry.catalog_owner import acting_account

        acting = acting_account(account_id)
        where = []
        params: list = []
        if acting:
            where.append(visible_owner_sql("a"))
            params.append(acting)
        if agent_id:
            where.append("ac.agent_id = %s")
            params.append(agent_id)
        if enabled_only:
            where.append(SQL_AGENT_ENABLED_TRUE)
            where.append("c.enabled = true")

        where_sql = f"WHERE {SQL_AND.join(where)}" if where else ""
        with self._cursor() as cur:
            cur.execute(
                f"""
                SELECT
                    ac.agent_id,
                    a.display_name AS agent_display_name,
                    ac.skill_id,
                    c.display_name AS skill_display_name,
                    ac.sort_order
                FROM registry_agent_skills ac
                JOIN registry_agents a
                  ON a.owner_key = ac.agent_owner AND a.agent_id = ac.agent_id
                JOIN registry_skills c
                  ON c.owner_key = ac.skill_owner AND c.skill_id = ac.skill_id
                {where_sql}
                ORDER BY ac.agent_id, ac.sort_order, ac.skill_id
                """,
                params,
            )
            rows = [dict(r) for r in cur.fetchall()]
        for row in rows:
            row["pair_id"] = f"{row['agent_id']}::{row['skill_id']}"
        return rows

    def add_agent_skill(
        self,
        agent_id: str,
        skill_id: str,
        prompt: str = "",
        *,
        validate_skill_compatibility=None,
        validate_agent=None,
    ) -> None:
        """Commit a relationship only after supplied contract checks pass.

        As with atomic relationship replacement, projection sync happens after
        commit, never between inserting the mapping and validating it.
        """
        with self._transaction() as cur:
            agent = self._lock_agent_relationship_parent(cur, agent_id)
            owner = self._relationship_owner(agent)
            skill_owners = self._require_relationship_capabilities_in_scope(
                cur,
                account_id=str(agent.get("account_id") or ""),
                table_name="registry_skills",
                id_column="skill_id",
                values=[skill_id],
            )
            cur.execute(
                "SELECT COALESCE(MAX(sort_order), -1) + 1 AS next FROM registry_agent_skills"
                " WHERE agent_owner = %s AND agent_id = %s",
                (owner, agent_id),
            )
            next_order = cur.fetchone()["next"]
            cur.execute(
                """INSERT INTO registry_agent_skills
                   (agent_owner, agent_id, skill_owner, skill_id, sort_order, skill_prompt)
                   VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
                   RETURNING agent_id""",
                (
                    owner,
                    agent_id,
                    skill_owners.get(skill_id, PLATFORM_OWNER),
                    skill_id,
                    next_order,
                    prompt,
                ),
            )
            if cur.fetchone() is None:
                raise AgentRelationshipConflictError("Skill already assigned")
            if callable(validate_skill_compatibility):
                validation = validate_skill_compatibility(self, agent_id, skill_id)
                if not validation.get("valid", False):
                    raise AgentRelationshipReadinessError(validation)
            if callable(validate_agent):
                validation = validate_agent(self, agent_id)
                if not validation.get("valid", False):
                    raise AgentRelationshipReadinessError(validation)
            if callable(validate_skill_compatibility) or callable(validate_agent):
                self.materialize_agent_contract(agent_id, owner_key=owner)
        self._trigger_public_contract_projection_sync()

    def remove_agent_skill(self, agent_id: str, skill_id: str, *, validate_agent=None) -> None:
        """Remove one mapping; an enabled agent must stay as ready as it was.

        With *validate_agent*, an enabled agent's readiness is checked before
        and after the delete in the same transaction. A removal that adds a
        readiness error (the last skill, say) is rolled back with
        :class:`AgentRelationshipReadinessError`, the rule enabling and saving
        an enabled agent already follow. An error the agent already had does
        not block the removal, so a broken mapping can still be taken out.
        """
        with self._transaction() as cur:
            agent = self._lock_agent_relationship_parent(cur, agent_id)
            owner = self._relationship_owner(agent)
            guarded = callable(validate_agent) and bool(agent.get("enabled"))
            before = validate_agent(self, agent_id) if guarded else None
            cur.execute(
                "DELETE FROM registry_agent_skills"
                " WHERE agent_owner = %s AND agent_id = %s AND skill_id = %s",
                (owner, agent_id, skill_id),
            )
            if guarded:
                after = validate_agent(self, agent_id)
                if new_readiness_errors(before, after):
                    raise AgentRelationshipReadinessError(after)
        self._trigger_public_contract_projection_sync()

    def reorder_agent_skills(self, agent_id: str, ordered_ids: list[str]) -> None:
        with self._transaction() as cur:
            agent = self._lock_agent_relationship_parent(cur, agent_id)
            owner = self._relationship_owner(agent)
            for i, cap_id in enumerate(ordered_ids):
                cur.execute(
                    """UPDATE registry_agent_skills SET sort_order = %s
                       WHERE agent_owner = %s AND agent_id = %s AND skill_id = %s""",
                    (i, owner, agent_id, cap_id),
                )

    def update_skill_prompt(self, agent_id: str, skill_id: str, prompt: str) -> None:
        with self._transaction() as cur:
            agent = self._lock_agent_relationship_parent(cur, agent_id)
            cur.execute(
                """UPDATE registry_agent_skills SET skill_prompt = %s
                   WHERE agent_owner = %s AND agent_id = %s AND skill_id = %s""",
                (prompt, self._relationship_owner(agent), agent_id, skill_id),
            )

    def get_agent_tools(self, agent_id: str, *, owner_key: str | None = None) -> list[dict]:
        with self._cursor() as cur:
            owner = self._agent_owner_cur(cur, agent_id, owner_key=owner_key)
            if owner is None:
                return []
            cur.execute(
                """SELECT at.tool_id, at.sort_order,
                          t.display_name, t.category, t.enabled
                   FROM registry_agent_tools at
                   JOIN registry_tools t
                     ON t.owner_key = at.tool_owner AND t.tool_id = at.tool_id
                   WHERE at.agent_owner = %s AND at.agent_id = %s ORDER BY at.sort_order""",
                (owner, agent_id),
            )
            return [dict(r) for r in cur.fetchall()]

    def add_agent_tool(self, agent_id: str, tool_id: str) -> None:
        with self._transaction() as cur:
            agent = self._lock_agent_relationship_parent(cur, agent_id)
            owner = self._relationship_owner(agent)
            tool_owners = self._require_relationship_capabilities_in_scope(
                cur,
                account_id=str(agent.get("account_id") or ""),
                table_name="registry_tools",
                id_column="tool_id",
                values=[tool_id],
            )
            cur.execute(
                "SELECT COALESCE(MAX(sort_order), -1) + 1 AS next FROM registry_agent_tools"
                " WHERE agent_owner = %s AND agent_id = %s",
                (owner, agent_id),
            )
            next_order = cur.fetchone()["next"]
            cur.execute(
                """INSERT INTO registry_agent_tools
                   (agent_owner, agent_id, tool_owner, tool_id, sort_order)
                   VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
                   RETURNING agent_id""",
                (owner, agent_id, tool_owners.get(tool_id, PLATFORM_OWNER), tool_id, next_order),
            )
            if cur.fetchone() is None:
                raise AgentRelationshipConflictError("Tool already assigned")

    def remove_agent_tool(self, agent_id: str, tool_id: str) -> None:
        with self._transaction() as cur:
            agent = self._lock_agent_relationship_parent(cur, agent_id)
            cur.execute(
                "DELETE FROM registry_agent_tools"
                " WHERE agent_owner = %s AND agent_id = %s AND tool_id = %s",
                (self._relationship_owner(agent), agent_id, tool_id),
            )

    @staticmethod
    def _unique_relationship_ids(values: list[str]) -> list[str]:
        return list(
            dict.fromkeys(str(value or "").strip() for value in values if str(value or "").strip())
        )

    def replace_agent_relationships(
        self,
        agent_id: str,
        *,
        expected_skill_ids: list[str],
        expected_tool_ids: list[str],
        skill_ids: list[str],
        tool_ids: list[str],
        validate_skill_compatibility=None,
        validate_agent=None,
    ) -> dict:
        """CAS-replace skills and tools in one transaction.

        Existing per-skill prompts are retained for skills that remain assigned.
        The expected lists are the optimistic concurrency token: an order or
        membership change made by another editor rejects the whole operation.
        """
        expected_skills = self._unique_relationship_ids(expected_skill_ids)
        expected_tools = self._unique_relationship_ids(expected_tool_ids)
        desired_skills = self._unique_relationship_ids(skill_ids)
        desired_tools = self._unique_relationship_ids(tool_ids)
        with self._transaction() as cur:
            agent = self._lock_agent_relationship_parent(cur, agent_id)
            owner = self._relationship_owner(agent)
            account_id = str(agent.get("account_id") or "")
            skill_owners = self._require_relationship_capabilities_in_scope(
                cur,
                account_id=account_id,
                table_name="registry_skills",
                id_column="skill_id",
                values=desired_skills,
            )
            tool_owners = self._require_relationship_capabilities_in_scope(
                cur,
                account_id=account_id,
                table_name="registry_tools",
                id_column="tool_id",
                values=desired_tools,
            )
            cur.execute(
                """SELECT skill_id, skill_prompt FROM registry_agent_skills
                   WHERE agent_owner = %s AND agent_id = %s ORDER BY sort_order, skill_id""",
                (owner, agent_id),
            )
            skill_rows = [dict(row) for row in cur.fetchall()]
            cur.execute(
                """SELECT tool_id FROM registry_agent_tools
                   WHERE agent_owner = %s AND agent_id = %s ORDER BY sort_order, tool_id""",
                (owner, agent_id),
            )
            tool_rows = [dict(row) for row in cur.fetchall()]
            current_skills = [str(row.get("skill_id") or "") for row in skill_rows]
            current_tools = [str(row.get("tool_id") or "") for row in tool_rows]
            if current_skills != expected_skills or current_tools != expected_tools:
                raise AgentRelationshipConflictError(
                    "Agent relationships changed; reload and retry"
                )
            if current_skills == desired_skills and current_tools == desired_tools:
                return {
                    "status": "no_change",
                    "skills": self.get_agent_skills(agent_id, owner_key=owner),
                    "tools": self.get_agent_tools(agent_id, owner_key=owner),
                }

            prompts = {
                str(row.get("skill_id") or ""): str(row.get("skill_prompt") or "")
                for row in skill_rows
            }
            self._write_agent_relationship_rows(
                cur,
                agent_id=agent_id,
                agent_owner=owner,
                skills=desired_skills,
                skill_owners=skill_owners,
                skill_prompts=prompts,
                tools=desired_tools,
                tool_owners=tool_owners,
            )

            if callable(validate_skill_compatibility):
                for skill_id in desired_skills:
                    pair_validation = validate_skill_compatibility(self, agent_id, skill_id)
                    if not pair_validation.get("valid", False):
                        raise AgentRelationshipValidationError(pair_validation)
            if callable(validate_agent):
                agent_validation = validate_agent(self, agent_id)
                if not agent_validation.get("valid", False):
                    raise AgentRelationshipValidationError(agent_validation)
            self.materialize_agent_contract(agent_id, owner_key=owner)
            result = {
                "status": "updated",
                "skills": self.get_agent_skills(agent_id, owner_key=owner),
                "tools": self.get_agent_tools(agent_id, owner_key=owner),
            }
        self._trigger_public_contract_projection_sync()
        return result

    def _agent_contract_rows(
        self, table: str, agent_id: str, owner_key: str | None, *, own_only: bool
    ) -> list[dict]:
        own_sql = " AND (source = 'own' OR source IS NULL)" if own_only else ""
        with self._cursor() as cur:
            owner = self._agent_owner_cur(cur, agent_id, owner_key=owner_key)
            if owner is None:
                return []
            cur.execute(
                f"SELECT * FROM {table} WHERE agent_owner = %s AND agent_id = %s{own_sql}"  # nosec B608 - fixed identifiers
                " ORDER BY sort_order",
                (owner, agent_id),
            )
            return [dict(r) for r in cur.fetchall()]

    def get_agent_inputs(self, agent_id: str, *, owner_key: str | None = None) -> list[dict]:
        return self._agent_contract_rows(
            "registry_agent_inputs", agent_id, owner_key, own_only=False
        )

    def get_agent_own_inputs(self, agent_id: str, *, owner_key: str | None = None) -> list[dict]:
        return self._agent_contract_rows(
            "registry_agent_inputs", agent_id, owner_key, own_only=True
        )

    def get_agent_outputs(self, agent_id: str, *, owner_key: str | None = None) -> list[dict]:
        return self._agent_contract_rows(
            "registry_agent_outputs", agent_id, owner_key, own_only=False
        )

    def get_agent_own_outputs(self, agent_id: str, *, owner_key: str | None = None) -> list[dict]:
        return self._agent_contract_rows(
            "registry_agent_outputs", agent_id, owner_key, own_only=True
        )

    def _replace_agent_contract_rows(
        self,
        cur,
        table: str,
        *,
        agent_id: str,
        owner: str,
        rows: list[dict],
        own_only: bool,
        default_required: bool,
    ) -> None:
        own_sql = " AND (source = 'own' OR source IS NULL)" if own_only else ""
        cur.execute(
            f"DELETE FROM {table} WHERE agent_owner = %s AND agent_id = %s{own_sql}",  # nosec B608 - fixed identifiers
            (owner, agent_id),
        )
        for i, row in enumerate(rows):
            cur.execute(
                f"""INSERT INTO {table}
                   (agent_owner, agent_id, name, type, description, required, sort_order, source)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",  # nosec B608 - fixed identifiers
                (
                    owner,
                    agent_id,
                    row["name"],
                    row.get("type", "text"),
                    row.get("description", ""),
                    row.get("required", default_required),
                    i,
                    "own" if own_only else row["source"],
                ),
            )

    def set_agent_inputs(
        self, agent_id: str, inputs: list[dict], *, owner_key: str | None = None
    ) -> None:
        """Replace the agent-authored (own) inputs, leaving inherited rows intact.

        Callers should follow with materialize_agent_contract() to refresh the
        inherited rows against the new own set.
        """
        with self._transaction() as cur:
            owner = self._agent_owner_cur(cur, agent_id, owner_key=owner_key)
            if owner is None:
                raise KeyError(f"Agent '{agent_id}' not found")
            self._replace_agent_contract_rows(
                cur,
                "registry_agent_inputs",
                agent_id=agent_id,
                owner=owner,
                rows=inputs,
                own_only=True,
                default_required=False,
            )

    def set_agent_outputs(
        self, agent_id: str, outputs: list[dict], *, owner_key: str | None = None
    ) -> None:
        """Replace the agent-authored (own) outputs, leaving inherited rows intact."""
        with self._transaction() as cur:
            owner = self._agent_owner_cur(cur, agent_id, owner_key=owner_key)
            if owner is None:
                raise KeyError(f"Agent '{agent_id}' not found")
            self._replace_agent_contract_rows(
                cur,
                "registry_agent_outputs",
                agent_id=agent_id,
                owner=owner,
                rows=outputs,
                own_only=True,
                default_required=True,
            )

    def materialize_agent_contract(self, agent_id: str, *, owner_key: str | None = None) -> None:
        """Rebuild registry_agent_inputs/outputs for one agent from its effective I/O.

        The effective I/O is computed in the agent's own account, so its skills
        and tools resolve as that account sees them.
        """
        aid = str(agent_id or "").strip()
        if not aid:
            return
        owner = self._agent_owner(aid, owner_key=owner_key)
        if owner is None:
            return
        from core.application.registry.io_resolver import IOResolver
        from core.application.registry.workflow_account import account_scope_if_named

        with account_scope_if_named(owner):
            effective = IOResolver(self).compute_effective_io(aid, own_only=True)
        inputs = self._materialized_contract_rows(effective.get("inputs"))
        outputs = self._materialized_contract_rows(effective.get("outputs"), output_contract=True)
        with self._transaction() as cur:
            self._replace_agent_contract_rows(
                cur,
                "registry_agent_inputs",
                agent_id=aid,
                owner=owner,
                rows=inputs,
                own_only=False,
                default_required=False,
            )
            self._replace_agent_contract_rows(
                cur,
                "registry_agent_outputs",
                agent_id=aid,
                owner=owner,
                rows=outputs,
                own_only=False,
                default_required=True,
            )

    def _agent_refs_using(self, link_table: str, owner_column: str, id_column: str, object_id: str):
        """``(agent_owner, agent_id)`` of every agent that uses the skill or tool.

        The skill or tool is the one *object_id* names for the acting account; a
        platform one may be used by agents of every account, and each is listed.
        """
        kind = "skill" if id_column == "skill_id" else "tool"
        with self._cursor() as cur:
            owner = resolve_catalog_owner(cur, kind, object_id)
            if owner is None:
                return []
            cur.execute(
                f"""SELECT DISTINCT agent_owner, agent_id FROM {link_table}
                    WHERE {owner_column} = %s AND {id_column} = %s
                    ORDER BY agent_owner, agent_id""",  # nosec B608 - fixed identifiers
                (owner, object_id),
            )
            return [
                (str(row.get("agent_owner") or ""), str(row.get("agent_id") or ""))
                for row in cur.fetchall()
            ]

    def materialize_agents_for_skill(self, skill_id: str) -> None:
        sid = str(skill_id or "").strip()
        if not sid:
            return
        for owner, agent_id in self._agent_refs_using(
            "registry_agent_skills", "skill_owner", "skill_id", sid
        ):
            self.materialize_agent_contract(agent_id, owner_key=owner)

    def materialize_agents_for_tool(self, tool_id: str) -> None:
        tid = str(tool_id or "").strip()
        if not tid:
            return
        for owner, agent_id in self._agent_refs_using(
            "registry_agent_tools", "tool_owner", "tool_id", tid
        ):
            self.materialize_agent_contract(agent_id, owner_key=owner)

    def materialize_all_agent_contracts(self) -> int:
        """Backfill: rebuild the materialized contract for every agent."""
        count = 0
        with self._cursor() as cur:
            cur.execute("SELECT owner_key, agent_id FROM registry_agents ORDER BY agent_id")
            refs = [
                (str(row.get("owner_key") or ""), str(row.get("agent_id") or "").strip())
                for row in cur.fetchall()
            ]
        for owner, agent_id in refs:
            if not agent_id:
                continue
            self.materialize_agent_contract(agent_id, owner_key=owner)
            count += 1
        return count

    def ensure_agent_contracts_materialized(self) -> None:
        """One-time self-heal so a fresh database has materialized contracts.

        If the contract tables are empty (new install, or first start after this
        feature shipped), backfill every agent. After the first run the save-time
        triggers keep contracts fresh, so the existence probe short-circuits on
        every later startup. Best-effort: never block registry init on failure.
        """
        try:
            with self._cursor() as cur:
                cur.execute("SELECT 1 FROM registry_agent_outputs LIMIT 1")
                if cur.fetchone():
                    return
                cur.execute("SELECT 1 FROM registry_agent_inputs LIMIT 1")
                if cur.fetchone():
                    return
            materialized = self.materialize_all_agent_contracts()
            if materialized:
                logger.info("Materialized agent contracts for %d agents", materialized)
        except Exception:  # pragma: no cover - self-heal must not break startup
            logger.warning("Agent contract self-heal skipped", exc_info=True)

    def get_effective_tools(self, agent_id: str, *, owner_key: str | None = None) -> list[dict]:
        """All tools assigned directly to the agent."""
        with self._cursor() as cur:
            owner = self._agent_owner_cur(cur, agent_id, owner_key=owner_key)
            if owner is None:
                return []
            cur.execute(
                """SELECT DISTINCT t.tool_id, t.display_name, t.category, t.enabled,
                          'direct' AS source
                   FROM registry_tools t
                   JOIN registry_agent_tools at
                     ON at.tool_owner = t.owner_key AND at.tool_id = t.tool_id
                   WHERE at.agent_owner = %s AND at.agent_id = %s
                   ORDER BY t.tool_id""",
                (owner, agent_id),
            )
            return [dict(r) for r in cur.fetchall()]


__all__ = ["RegistryDBStoreAgentRelationshipsMixin"]
