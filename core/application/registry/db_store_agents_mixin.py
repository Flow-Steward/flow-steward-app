# ruff: noqa: F403, F405
# mypy: ignore-errors
from __future__ import annotations

from core.application.registry.agent_manifest import refuse_agent_phases
from core.application.registry.agent_relationship_errors import (  # re-exported
    AgentRelationshipConflictError,
    AgentRelationshipReadinessError,
    AgentRelationshipValidationError,
    new_readiness_errors,
)
from core.application.registry.catalog_categories import catalog_category
from core.application.registry.catalog_owner import (
    acting_account,
    catalog_id_conflicts_as_create_conflict,
    owner_account_id,
    require_catalog_row_writable,
    resolve_catalog_owner,
    row_owner_key,
)
from core.application.registry.db_store_agent_relationships_mixin import (
    RegistryDBStoreAgentRelationshipsMixin,
)

from .db_store_common import *  # NOSONAR

#: Columns a pre-existing database may still hold that agents no longer have.
_REMOVED_AGENT_COLUMNS = ("phases",)


class RegistryDBStoreAgentsMixin(RegistryDBStoreAgentRelationshipsMixin):
    @staticmethod
    def _agent_row(row: Any) -> dict:
        """An agent row without the columns agents no longer have.

        A database created before agents lost ``phases`` still has the column
        (schema changes carry no migration before 1.0). Reading it back into the
        agent would put a field the save path now refuses into every update.
        """
        agent = dict(row)
        for column in _REMOVED_AGENT_COLUMNS:
            agent.pop(column, None)
        return agent

    def get_agent(self, agent_id: str, *, account_id: str | None = None) -> dict | None:
        """The agent *agent_id* names in the acting account (own row, else platform)."""
        with self._cursor() as cur:
            owner = self._agent_owner_cur(cur, agent_id, account_id=account_id, live_only=True)
            if owner is None:
                return None
            conditions = ["a.owner_key = %s", "a.agent_id = %s"]
            params: list[Any] = [owner, agent_id]
            if self._column_exists("registry_agents", "deleted_at"):
                conditions.append(A_DELETED_AT_IS_NULL_VALUE)
            where_sql = SQL_AND.join(conditions)
            cur.execute(
                f"""SELECT a.*
                   FROM registry_agents a
                   WHERE {where_sql}""",
                tuple(params),
            )
            row = cur.fetchone()
            if not row:
                return None
            agent = self._agent_row(row)
            # Attach skills
            cur.execute(
                """SELECT skill_id, skill_prompt, sort_order
                   FROM registry_agent_skills
                   WHERE agent_owner = %s AND agent_id = %s ORDER BY sort_order""",
                (owner, agent_id),
            )
            agent["_skills"] = [dict(r) for r in cur.fetchall()]
            agent["skills"] = agent["_skills"]
            # Attach tools
            cur.execute(
                """SELECT tool_id, sort_order
                   FROM registry_agent_tools
                   WHERE agent_owner = %s AND agent_id = %s ORDER BY sort_order""",
                (owner, agent_id),
            )
            agent["_tools"] = [dict(r) for r in cur.fetchall()]
            agent["tools"] = agent["_tools"]
            # Attach structured I/O
            cur.execute(
                "SELECT * FROM registry_agent_inputs"
                " WHERE agent_owner = %s AND agent_id = %s ORDER BY sort_order",
                (owner, agent_id),
            )
            agent["_inputs"] = [dict(r) for r in cur.fetchall()]
            cur.execute(
                "SELECT * FROM registry_agent_outputs"
                " WHERE agent_owner = %s AND agent_id = %s ORDER BY sort_order",
                (owner, agent_id),
            )
            agent["_outputs"] = [dict(r) for r in cur.fetchall()]
            self._canonicalize_agent_prompts(agent)
            self._apply_agent_composition_fields(agent)
            return agent

    def list_agents(self, enabled_only: bool = False, include_trashed: bool = False) -> list[dict]:
        with self._cursor() as cur:
            conditions: list[str] = []
            if not include_trashed and self._column_exists("registry_agents", "deleted_at"):
                conditions.append(A_DELETED_AT_IS_NULL_VALUE)
            if enabled_only:
                conditions.append(SQL_AGENT_ENABLED_TRUE)
            where_sql = f"WHERE {SQL_AND.join(conditions)}" if conditions else ""
            cur.execute(
                f"""SELECT a.*
                    FROM registry_agents a
                    {where_sql}
                    ORDER BY a.agent_id"""
            )
            agents = [self._agent_row(r) for r in cur.fetchall()]

            # Batch-fetch skills and tools for all agents, keyed by (owner, id).
            agent_ids = sorted({a["agent_id"] for a in agents})
            if agent_ids:
                cur.execute(
                    """SELECT agent_owner, agent_id, skill_id, skill_prompt, sort_order
                       FROM registry_agent_skills
                       WHERE agent_id = ANY(%s)
                       ORDER BY agent_owner, agent_id, sort_order""",
                    (agent_ids,),
                )
                caps_by_agent: dict[tuple[str, str], list] = {}
                for r in cur.fetchall():
                    key = (str(r.get("agent_owner") or ""), r["agent_id"])
                    item = dict(r)
                    item.pop("agent_owner", None)
                    caps_by_agent.setdefault(key, []).append(item)

                cur.execute(
                    """SELECT agent_owner, agent_id, tool_id, sort_order
                       FROM registry_agent_tools
                       WHERE agent_id = ANY(%s)
                       ORDER BY agent_owner, agent_id, sort_order""",
                    (agent_ids,),
                )
                tools_by_agent: dict[tuple[str, str], list] = {}
                for r in cur.fetchall():
                    key = (str(r.get("agent_owner") or ""), r["agent_id"])
                    item = dict(r)
                    item.pop("agent_owner", None)
                    tools_by_agent.setdefault(key, []).append(item)

                for a in agents:
                    key = (str(a.get("owner_key") or ""), a["agent_id"])
                    a["_skills"] = caps_by_agent.get(key, [])
                    a["skills"] = a["_skills"]
                    a["_tools"] = tools_by_agent.get(key, [])
                    a["tools"] = a["_tools"]
                    self._canonicalize_agent_prompts(a)
                    self._apply_agent_composition_fields(a)
            return agents

    def list_agents_summary(
        self,
        enabled_only: bool = False,
        *,
        account_id: str | None = None,
        project_id: str | None = None,
    ) -> list[dict]:
        has_builder_metadata = self._column_exists("registry_agents", "builder_metadata_jsonb")
        has_account_id = self._column_exists("registry_agents", "account_id")
        has_project_id = self._column_exists("registry_agents", "project_id")
        has_scope_kind = self._column_exists("registry_agents", "scope_kind")
        has_source_install_id = self._column_exists("registry_agents", "source_install_id")
        has_availability_status = self._column_exists("registry_agents", "availability_status")
        has_new_runs_blocked = self._column_exists("registry_agents", "new_runs_blocked")
        has_visible_in_catalog = self._column_exists("registry_agents", "visible_in_catalog")
        conditions: list[str] = []
        if self._column_exists("registry_agents", "deleted_at"):
            conditions.append(A_DELETED_AT_IS_NULL_VALUE)
        if enabled_only:
            conditions.append(SQL_AGENT_ENABLED_TRUE)
        normalized_account_id = str(account_id or "").strip()
        normalized_project_id = str(project_id or "").strip()
        if has_account_id and normalized_account_id:
            conditions.append(
                f"({_nullable_scope_sql('a.account_id')} OR a.account_id = %(account_id)s)"
            )
        if has_project_id:
            if normalized_project_id:
                conditions.append(
                    f"({_nullable_scope_sql('a.project_id')} OR a.project_id = %(project_id)s)"
                )
            else:
                conditions.append(_nullable_scope_sql("a.project_id"))
        where_sql = f"WHERE {SQL_AND.join(conditions)}" if conditions else ""
        builder_select = (
            ", COALESCE(a.builder_metadata_jsonb, '{}'::jsonb) AS builder_metadata_jsonb"
            if has_builder_metadata
            else ""
        )
        with self._cursor() as cur:
            cur.execute(
                f"""SELECT
                        a.agent_id,
                        a.display_name,
                        a.enabled,
                        LEFT(COALESCE(a.description, ''), 160) AS description_preview,
                        COALESCE(a.category, '') AS category,
                        COALESCE(a.config->>'model', '') AS model,
                        COALESCE(cap_summary.skill_names, '') AS skill_names,
                        COALESCE(cap_summary.skill_ids, ARRAY[]::text[]) AS skill_ids,
                        COALESCE(cap_summary.skill_labels, ARRAY[]::text[]) AS skill_labels,
                        COALESCE(cap_summary.skill_count, 0) AS skill_count,
                        COALESCE(tool_summary.tool_count, 0) AS tool_count
                        {", a.account_id" if has_account_id else ""}
                        {", a.project_id" if has_project_id else ""}
                        {", COALESCE(a.scope_kind, 'system') AS scope_kind" if has_scope_kind else ""}
                        {", COALESCE(a.source_install_id, '') AS source_install_id" if has_source_install_id else ""}
                        {", COALESCE(a.availability_status, 'available') AS availability_status" if has_availability_status else ""}
                        {", COALESCE(a.new_runs_blocked, false) AS new_runs_blocked" if has_new_runs_blocked else ""}
                        {", COALESCE(a.visible_in_catalog, true) AS visible_in_catalog" if has_visible_in_catalog else ""}
                        {builder_select}
                    FROM registry_agents a
                    LEFT JOIN (
                        SELECT
                            ac.agent_owner,
                            ac.agent_id,
                            string_agg(
                                COALESCE(c.display_name, ac.skill_id),
                                ', '
                                ORDER BY ac.sort_order, COALESCE(c.display_name, ac.skill_id)
                            ) AS skill_names,
                            array_agg(
                                ac.skill_id
                                ORDER BY ac.sort_order, COALESCE(c.display_name, ac.skill_id)
                            ) AS skill_ids,
                            array_agg(
                                COALESCE(c.display_name, '')
                                ORDER BY ac.sort_order, COALESCE(c.display_name, ac.skill_id)
                            ) AS skill_labels,
                            COUNT(*)::INT AS skill_count
                        FROM registry_agent_skills ac
                        LEFT JOIN registry_skills c
                          ON c.owner_key = ac.skill_owner AND c.skill_id = ac.skill_id
                        GROUP BY ac.agent_owner, ac.agent_id
                    ) cap_summary
                      ON cap_summary.agent_owner = a.owner_key
                     AND cap_summary.agent_id = a.agent_id
                    LEFT JOIN (
                        SELECT agent_owner, agent_id, COUNT(*)::INT AS tool_count
                        FROM registry_agent_tools
                        GROUP BY agent_owner, agent_id
                    ) tool_summary
                      ON tool_summary.agent_owner = a.owner_key
                     AND tool_summary.agent_id = a.agent_id
                    {where_sql}
                    ORDER BY a.agent_id""",
                {
                    "account_id": normalized_account_id or None,
                    "project_id": normalized_project_id or None,
                },
            )
            return [dict(r) for r in cur.fetchall()]

    def save_agent(
        self,
        data: dict,
        author: str = "admin",
        *,
        sync_relationships: bool = True,
        create_only: bool = False,
    ) -> None:
        """Upsert an agent; *create_only* inserts it or raises, never touching an existing row."""
        agent_id = data["agent_id"]
        refuse_agent_phases(data)
        prompts = strip_agent_output_format(data.get("prompts") or {})
        cap_prompts = dict(prompts.get("skill_prompts") or {})
        prompts.pop("skill_prompts", None)
        if not str(prompts.get("system") or "").strip():
            prompts["system"] = self._default_system_prompt(data)
        skills = self._compose_agent_skill_ids(data)
        if "local_instructions" in data and "local_instructions" not in prompts:
            prompts["local_instructions"] = list(data.get("local_instructions") or [])
        builder_metadata = normalize_builder_metadata(data.get("builder_metadata_jsonb"))

        with self._transaction() as cur:
            owner = self._agent_save_owner(cur, agent_id, data, create_only=create_only)
            is_new = owner.get("existing") is None
            owner_key = owner["owner_key"]
            payload = {
                "agent_id": agent_id,
                "version": data.get("version", "1.0.0"),
                "display_name": data.get("display_name", agent_id),
                "description": data.get("description", ""),
                "enabled": data.get("enabled", True),
                "prompts": json.dumps(prompts),
                "config": json.dumps(data.get("config", {})),
                "quality": json.dumps(data.get("quality", {})),
                "inputs": json.dumps(data.get("inputs", {"required": [], "optional": []})),
                "outputs": data.get("outputs", []),
                "depends_on": json.dumps(data.get("depends_on", {"soft": [], "hard": []})),
                "tags": data.get("tags", []),
                "builder_metadata_jsonb": json.dumps(builder_metadata),
            }
            columns = [
                "agent_id",
                "version",
                "display_name",
                "description",
                "enabled",
                "prompts",
                "config",
                "quality",
                "inputs",
                "outputs",
                "depends_on",
                "tags",
            ]
            updates = [
                VERSION_EXCLUDED_VERSION_SQL,
                DISPLAY_NAME_EXCLUDED_DISPLAY_NAME_SQL,
                DESCRIPTION_EXCLUDED_DESCRIPTION_SQL,
                ENABLED_EXCLUDED_ENABLED_SQL,
                "prompts = EXCLUDED.prompts",
                "config = EXCLUDED.config",
                "quality = EXCLUDED.quality",
                "inputs = EXCLUDED.inputs",
                "outputs = EXCLUDED.outputs",
                "depends_on = EXCLUDED.depends_on",
                TAGS_EXCLUDED_TAGS_SQL,
            ]
            optional_columns = [
                ("builder_metadata_jsonb", payload.get("builder_metadata_jsonb")),
                ("category", catalog_category(data.get("category"))),
                ("account_id", owner_account_id(owner_key)),
                ("project_id", str(data.get("project_id") or "").strip() or None),
                ("scope_kind", str(data.get("scope_kind") or "system").strip() or "system"),
                ("source_install_id", str(data.get("source_install_id") or "").strip() or None),
                (
                    "availability_status",
                    str(data.get("availability_status") or "available").strip() or "available",
                ),
                (
                    "availability_reason_code",
                    str(data.get("availability_reason_code") or "none").strip() or "none",
                ),
                (
                    "availability_reason_text",
                    str(data.get("availability_reason_text") or "").strip(),
                ),
                ("new_runs_blocked", bool(data.get("new_runs_blocked", False))),
                ("visible_in_catalog", bool(data.get("visible_in_catalog", True))),
            ]
            for column_name, column_value in optional_columns:
                if not self._column_exists("registry_agents", column_name):
                    continue
                columns.append(column_name)
                if column_name != "account_id":
                    # The live row keeps its owner: an upsert never moves an
                    # agent into another account (ADR 0020).
                    updates.append(f"{column_name} = EXCLUDED.{column_name}")
                payload[column_name] = column_value
            conflict_sql = (
                "DO NOTHING RETURNING agent_id"
                if create_only
                else f"DO UPDATE SET {', '.join(updates)}"  # nosec B608 - fixed column names
            )
            with catalog_id_conflicts_as_create_conflict("agent", agent_id):
                cur.execute(
                    f"""INSERT INTO registry_agents ({", ".join(columns)})
                        VALUES ({", ".join(f"%({column})s" for column in columns)})
                        ON CONFLICT (owner_key, agent_id) {conflict_sql}""",
                    payload,
                )
            if create_only and cur.fetchone() is None:
                raise RegistryCreateConflictError("agent", agent_id)
            if sync_relationships:
                agent = self._lock_agent_relationship_parent(cur, agent_id, owner_key=owner_key)
                relationship_account_id = str(agent.get("account_id") or "")
                caps = self._unique_relationship_ids(skills)
                tools = self._unique_relationship_ids(data.get("tools", []))
                skill_owners = self._require_relationship_capabilities_in_scope(
                    cur,
                    account_id=relationship_account_id,
                    table_name="registry_skills",
                    id_column="skill_id",
                    values=caps,
                )
                tool_owners = self._require_relationship_capabilities_in_scope(
                    cur,
                    account_id=relationship_account_id,
                    table_name="registry_tools",
                    id_column="tool_id",
                    values=tools,
                )
                self._write_agent_relationship_rows(
                    cur,
                    agent_id=agent_id,
                    agent_owner=owner_key,
                    skills=caps,
                    skill_owners=skill_owners,
                    skill_prompts=cap_prompts,
                    tools=tools,
                    tool_owners=tool_owners,
                )
                changelog_snapshot = data
            else:
                # PATCH does not own relationships. Materialize them while
                # holding the same parent lock used by every relationship
                # writer so the revision remains safe to restore later.
                self._lock_agent_relationship_parent(cur, agent_id, owner_key=owner_key)
                cur.execute(
                    """SELECT skill_id, skill_prompt, sort_order
                       FROM registry_agent_skills
                       WHERE agent_owner = %s AND agent_id = %s ORDER BY sort_order, skill_id""",
                    (owner_key, agent_id),
                )
                skill_rows = [dict(row) for row in cur.fetchall()]
                cur.execute(
                    """SELECT tool_id, sort_order
                       FROM registry_agent_tools
                       WHERE agent_owner = %s AND agent_id = %s ORDER BY sort_order, tool_id""",
                    (owner_key, agent_id),
                )
                tool_rows = [dict(row) for row in cur.fetchall()]
                skill_ids = [str(row.get("skill_id") or "") for row in skill_rows]
                changelog_snapshot = dict(data)
                changelog_snapshot["_skills"] = skill_rows
                changelog_snapshot["skills"] = skill_rows
                changelog_snapshot["_tools"] = tool_rows
                changelog_snapshot["tools"] = tool_rows
                changelog_snapshot["base_skill"] = skill_ids[0] if skill_ids else ""
                changelog_snapshot["secondary_skills"] = skill_ids[1:]
                snapshot_prompts = dict(prompts)
                snapshot_prompts["skill_prompts"] = {
                    str(row.get("skill_id") or ""): str(row.get("skill_prompt") or "")
                    for row in skill_rows
                    if str(row.get("skill_id") or "").strip()
                }
                changelog_snapshot["prompts"] = snapshot_prompts
            if sync_relationships and ("structured_inputs" in data or "structured_outputs" in data):
                # The public own-contract writers reuse this active transaction.
                # Materialization then derives inherited skill/tool I/O from the
                # clone's own durable relationship rows before the changelog is saved.
                if "structured_inputs" in data:
                    self.set_agent_inputs(
                        agent_id,
                        list(data.get("structured_inputs") or []),
                        owner_key=owner_key,
                    )
                if "structured_outputs" in data:
                    self.set_agent_outputs(
                        agent_id,
                        list(data.get("structured_outputs") or []),
                        owner_key=owner_key,
                    )
                self.materialize_agent_contract(agent_id, owner_key=owner_key)
            self._log_change_cur(
                cur,
                "agent",
                agent_id,
                "create" if is_new else "update",
                changelog_snapshot,
                author,
                owner_account_id=owner_account_id(owner_key),
            )
        self._trigger_public_contract_projection_sync()

    def _agent_save_owner(self, cur, agent_id: str, data: dict, *, create_only: bool) -> dict:
        """The owner key a save writes, and the owner of the row it replaces, if any.

        The save acts for the account *data* names, else the bound one. It
        replaces that account's own row or a platform row with the id (only the
        installation account changes a platform row); otherwise it creates a row
        for the account the data names (the bound one, else the installation).
        """
        acting = acting_account(data.get("account_id"))
        existing = resolve_catalog_owner(cur, "agent", agent_id, account_id=acting)
        if existing is not None:
            if create_only:
                raise RegistryCreateConflictError("agent", agent_id)
            require_catalog_row_writable("agent", agent_id, existing, acting)
            return {"owner_key": existing, "existing": existing}
        return {
            "owner_key": str(_system_registry_account_id(data) or "").strip(),
            "existing": None,
        }

    def _agent_write_owner(
        self,
        cur,
        agent_id: str,
        *,
        account_id: str | None = None,
        live_only: bool = True,
        snapshot: dict | None = None,
    ) -> str:
        """The owner key a change of *agent_id* writes; a platform row only from the installation.

        *snapshot* is the row the caller already read in the acting account; its
        owner is the row's owner.
        """
        if isinstance(snapshot, dict):
            owner = row_owner_key(snapshot)
            require_catalog_row_writable("agent", agent_id, owner, acting_account(account_id))
            return owner
        owner = self._agent_owner_cur(cur, agent_id, account_id=account_id, live_only=live_only)
        if owner is None:
            raise KeyError(f"Agent '{agent_id}' not found")
        require_catalog_row_writable("agent", agent_id, owner, acting_account(account_id))
        return owner

    def delete_agent(
        self, agent_id: str, author: str = "admin", *, account_id: str | None = None
    ) -> None:
        snapshot = self.get_agent(agent_id, account_id=account_id)
        if not snapshot:
            raise KeyError(f"Agent '{agent_id}' not found")
        has_deleted_at = self._column_exists("registry_agents", "deleted_at")
        has_deleted_by = self._column_exists("registry_agents", "deleted_by")
        with self._transaction() as cur:
            owner = self._agent_write_owner(cur, agent_id, account_id=account_id, snapshot=snapshot)
            if has_deleted_at and has_deleted_by:
                cur.execute(
                    "UPDATE registry_agents SET deleted_at = NOW(), deleted_by = %s"
                    " WHERE owner_key = %s AND agent_id = %s AND deleted_at IS NULL",
                    (author, owner, agent_id),
                )
            elif has_deleted_at:
                cur.execute(
                    "UPDATE registry_agents SET deleted_at = NOW()"
                    " WHERE owner_key = %s AND agent_id = %s AND deleted_at IS NULL",
                    (owner, agent_id),
                )
            else:
                cur.execute(
                    "DELETE FROM registry_agents WHERE owner_key = %s AND agent_id = %s",
                    (owner, agent_id),
                )
            self._log_change_cur(
                cur,
                "agent",
                agent_id,
                "delete",
                snapshot,
                author,
                owner_account_id=owner_account_id(owner),
            )
        self._trigger_public_contract_projection_sync()

    def toggle_agent(self, agent_id: str, *, account_id: str | None = None) -> bool:
        with self._transaction() as cur:
            owner = self._agent_write_owner(cur, agent_id, account_id=account_id, live_only=False)
            cur.execute(
                """UPDATE registry_agents SET enabled = NOT enabled
                   WHERE owner_key = %s AND agent_id = %s RETURNING enabled""",
                (owner, agent_id),
            )
            row = cur.fetchone()
            if not row:
                raise KeyError(f"Agent '{agent_id}' not found")
            enabled = row["enabled"]
        self._trigger_public_contract_projection_sync()
        return enabled


__all__ = [
    "AgentRelationshipConflictError",
    "AgentRelationshipReadinessError",
    "AgentRelationshipValidationError",
    "RegistryDBStoreAgentsMixin",
    "new_readiness_errors",
]
