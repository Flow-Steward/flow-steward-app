"""Registry persistence for skills and their public contracts."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

from core.application.registry.catalog_categories import catalog_category
from core.application.registry.catalog_owner import (
    acting_account,
    catalog_id_conflicts_as_create_conflict,
    owner_account_id,
    require_catalog_row_writable,
    resolve_catalog_owner,
    row_owner_key,
)
from core.application.registry.db_store_common import (
    BUILDER_METADATA_JSONB_EXCLUDED_BUILDER_METADATA_SQL,
    BUILDER_METADATA_JSONB_S_VALUE,
    BUILDER_METADATA_JSONB_VALUE,
    DELETED_AT_IS_NULL_VALUE,
    SQL_AND,
    SQL_DELETED_AT_IS_NULL,
    SQL_ENABLED_TRUE,
    RegistryCreateConflictError,
    _nullable_scope_sql,
    _system_registry_account_id,
    json,
    normalize_builder_metadata,
    platform_catalog_owner,
    psycopg_runtime,
)


class RegistryDBStoreSkillsMixin:
    # Connection and revision operations are supplied by RegistryDBStore's
    # existing sibling components; these declarations add no runtime fallback.
    _column_exists: Callable[[str, str], bool]
    _cursor: Callable[[], AbstractContextManager[Any]]
    _transaction: Callable[[], AbstractContextManager[Any]]
    _log_change_cur: Callable[[Any, str, str, str, dict, str], None]
    _trigger_public_contract_projection_sync: Callable[[], None]
    _exists: Callable[[str, str, str], bool]
    _build_contract_schema: Callable[[list[dict]], dict]

    @staticmethod
    def _assert_skill_anchor_mutable(row: dict | None, *, author: str = "") -> None:
        if not row:
            return
        skill_id = str(row.get("skill_id") or "").strip()
        install_id = str(row.get("source_install_id") or "").strip()
        if (
            skill_id.startswith("extension.")
            and install_id
            and str(author or "").strip() != f"extension-install:{install_id}"
        ):
            raise ValueError("Install-owned projected skills are read-only")

    def _skill_owner_cur(
        self,
        cur,
        skill_id: str,
        *,
        account_id: str | None = None,
        owner_key: str | None = None,
        live_only: bool = False,
    ) -> str | None:
        """The owner key of the skill *skill_id* names (exact *owner_key* wins)."""
        if owner_key is not None:
            return str(owner_key).strip()
        return resolve_catalog_owner(
            cur, "skill", skill_id, account_id=account_id, live_only=live_only
        )

    def _skill_write_owner(
        self,
        cur,
        skill_id: str,
        *,
        account_id: str | None = None,
        live_only: bool = True,
        snapshot: dict | None = None,
    ) -> str:
        """The owner key a change of *skill_id* writes; a platform row only from the installation.

        *snapshot* is the row the caller already read in the acting account; its
        owner is the row's owner.
        """
        if isinstance(snapshot, dict):
            owner = row_owner_key(snapshot)
            require_catalog_row_writable("skill", skill_id, owner, acting_account(account_id))
            return owner
        owner = self._skill_owner_cur(cur, skill_id, account_id=account_id, live_only=live_only)
        if owner is None:
            raise KeyError(f"Skill '{skill_id}' not found")
        require_catalog_row_writable("skill", skill_id, owner, acting_account(account_id))
        return owner

    @staticmethod
    def _agents_using_skill_cur(cur, owner: str, skill_id: str, acting: str) -> list[str]:
        """Agents the acting account sees that use the skill (all, without an account)."""
        visible_sql = " AND (agent_owner = %s OR agent_owner = '')" if acting else ""
        params: tuple = (owner, skill_id, acting) if acting else (owner, skill_id)
        cur.execute(
            "SELECT DISTINCT agent_id FROM registry_agent_skills"
            " WHERE skill_owner = %s AND skill_id = %s" + visible_sql + " ORDER BY agent_id",
            params,
        )
        using = [str(r.get("agent_id") or "").strip() for r in cur.fetchall()]
        return [agent_id for agent_id in using if agent_id]

    def get_skill(self, skill_id: str, *, account_id: str | None = None) -> dict | None:
        """The skill *skill_id* names in the acting account (own row, else platform)."""
        with self._cursor() as cur:
            owner = self._skill_owner_cur(cur, skill_id, account_id=account_id, live_only=True)
            if owner is None:
                return None
            conditions = ["owner_key = %s", "skill_id = %s"]
            params: list[Any] = [owner, skill_id]
            if self._column_exists("registry_skills", "deleted_at"):
                conditions.append(SQL_DELETED_AT_IS_NULL)
            where_sql = psycopg_runtime.sql.SQL(SQL_AND).join(
                psycopg_runtime.sql.SQL(condition) for condition in conditions
            )
            cur.execute(
                psycopg_runtime.sql.SQL("SELECT * FROM registry_skills WHERE {}").format(where_sql),
                tuple(params),
            )
            row = cur.fetchone()
            if not row:
                return None
            cap = dict(row)
            # Attach inputs and outputs.
            cur.execute(
                """SELECT i.*, dc.display_name AS contract_display_name, dc.kind AS contract_kind,
                          dc.schema_json AS contract_schema, dc.enabled AS contract_enabled
                   FROM registry_skill_inputs i
                   LEFT JOIN registry_data_contracts dc
                     ON dc.account_id = i.contract_account_id AND dc.contract_id = i.contract_id
                   WHERE i.skill_owner = %s AND i.skill_id = %s
                   ORDER BY i.sort_order""",
                (owner, skill_id),
            )
            cap["_inputs"] = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """SELECT o.*, dc.display_name AS contract_display_name, dc.kind AS contract_kind,
                          dc.schema_json AS contract_schema, dc.enabled AS contract_enabled
                   FROM registry_skill_outputs o
                   LEFT JOIN registry_data_contracts dc
                     ON dc.account_id = o.contract_account_id AND dc.contract_id = o.contract_id
                   WHERE o.skill_owner = %s AND o.skill_id = %s
                   ORDER BY o.sort_order""",
                (owner, skill_id),
            )
            cap["_outputs"] = [dict(r) for r in cur.fetchall()]
            using_agents = self._agents_using_skill_cur(
                cur, owner, skill_id, acting_account(account_id)
            )
            cap["using_agents"] = using_agents
            cap["_agents"] = using_agents
            cap["agents"] = using_agents
            return cap

    def list_skills(
        self,
        enabled_only: bool = False,
        include_trashed: bool = False,
        *,
        account_id: str | None = None,
        project_id: str | None = None,
    ) -> list[dict]:
        with self._cursor() as cur:
            conditions: list[str] = []
            if not include_trashed and self._column_exists("registry_skills", "deleted_at"):
                conditions.append(SQL_DELETED_AT_IS_NULL)
            if enabled_only:
                conditions.append(SQL_ENABLED_TRUE)
            normalized_account_id = str(account_id or "").strip()
            normalized_project_id = str(project_id or "").strip()
            if self._column_exists("registry_skills", "account_id") and normalized_account_id:
                conditions.append(
                    f"({_nullable_scope_sql('account_id')} OR account_id = %(account_id)s)"
                )
            if self._column_exists("registry_skills", "project_id"):
                if normalized_project_id:
                    conditions.append(
                        f"({_nullable_scope_sql('project_id')} OR project_id = %(project_id)s)"
                    )
                else:
                    conditions.append(_nullable_scope_sql("project_id"))
            where_sql = (
                psycopg_runtime.sql.SQL("WHERE {}").format(
                    psycopg_runtime.sql.SQL(SQL_AND).join(
                        psycopg_runtime.sql.SQL(condition) for condition in conditions
                    )
                )
                if conditions
                else psycopg_runtime.sql.SQL("")
            )
            cur.execute(
                psycopg_runtime.sql.SQL(
                    "SELECT * FROM registry_skills {} ORDER BY skill_id"
                ).format(where_sql),
                {
                    "account_id": normalized_account_id or None,
                    "project_id": normalized_project_id or None,
                },
            )
            caps = [dict(r) for r in cur.fetchall()]
            cap_ids = sorted({c["skill_id"] for c in caps})
            if cap_ids:
                cur.execute(
                    """SELECT i.*, dc.display_name AS contract_display_name, dc.kind AS contract_kind,
                              dc.schema_json AS contract_schema, dc.enabled AS contract_enabled
                       FROM registry_skill_inputs i
                       LEFT JOIN registry_data_contracts dc
                     ON dc.account_id = i.contract_account_id AND dc.contract_id = i.contract_id
                       WHERE i.skill_id = ANY(%s)
                       ORDER BY i.skill_id, i.sort_order""",
                    (cap_ids,),
                )
                inputs_by_cap: dict[tuple[str, str], list] = {}
                for r in cur.fetchall():
                    key = (str(r.get("skill_owner") or ""), r["skill_id"])
                    inputs_by_cap.setdefault(key, []).append(dict(r))
                cur.execute(
                    """SELECT o.*, dc.display_name AS contract_display_name, dc.kind AS contract_kind,
                              dc.schema_json AS contract_schema, dc.enabled AS contract_enabled
                       FROM registry_skill_outputs o
                       LEFT JOIN registry_data_contracts dc
                     ON dc.account_id = o.contract_account_id AND dc.contract_id = o.contract_id
                       WHERE o.skill_id = ANY(%s)
                       ORDER BY o.skill_id, o.sort_order""",
                    (cap_ids,),
                )
                outputs_by_cap: dict[tuple[str, str], list] = {}
                for r in cur.fetchall():
                    key = (str(r.get("skill_owner") or ""), r["skill_id"])
                    outputs_by_cap.setdefault(key, []).append(dict(r))
                for c in caps:
                    key = (str(c.get("owner_key") or ""), c["skill_id"])
                    c["_inputs"] = inputs_by_cap.get(key, [])
                    c["_outputs"] = outputs_by_cap.get(key, [])
            return caps

    def list_skills_summary(
        self,
        enabled_only: bool = False,
        *,
        account_id: str | None = None,
        project_id: str | None = None,
    ) -> list[dict]:
        with self._cursor() as cur:
            has_deleted_at = self._column_exists("registry_skills", "deleted_at")
            has_builder_metadata = self._column_exists("registry_skills", "builder_metadata_jsonb")
            has_account_id = self._column_exists("registry_skills", "account_id")
            has_project_id = self._column_exists("registry_skills", "project_id")
            has_scope_kind = self._column_exists("registry_skills", "scope_kind")
            has_source_install_id = self._column_exists("registry_skills", "source_install_id")
            has_availability_status = self._column_exists("registry_skills", "availability_status")
            has_new_runs_blocked = self._column_exists("registry_skills", "new_runs_blocked")
            has_visible_in_catalog = self._column_exists("registry_skills", "visible_in_catalog")
            normalized_account_id = str(account_id or "").strip()
            normalized_project_id = str(project_id or "").strip()
            scoped_conditions: list[str] = []
            if has_account_id and normalized_account_id:
                scoped_conditions.append(
                    f"({_nullable_scope_sql('account_id')} OR account_id = %(account_id)s)"
                )
            if has_project_id:
                if normalized_project_id:
                    scoped_conditions.append(
                        f"({_nullable_scope_sql('project_id')} OR project_id = %(project_id)s)"
                    )
                else:
                    scoped_conditions.append(_nullable_scope_sql("project_id"))
            active_clause = " AND deleted_at IS NULL" if has_deleted_at else ""
            if enabled_only:
                cur.execute(
                    psycopg_runtime.sql.SQL(
                        """SELECT
                           skill_id,
                           display_name,
                           LEFT(COALESCE(description, ''), 160) AS description_preview,
                           enabled,
                           category,
                           COALESCE(array_length(instructions, 1), 0) AS instruction_count
                           {account_id_column}
                           {project_id_column}
                           {scope_kind_column}
                           {source_install_id_column}
                           {availability_status_column}
                           {new_runs_blocked_column}
                           {visible_in_catalog_column}
                           {builder_metadata_column}
                       FROM registry_skills
                       WHERE enabled = true{active_clause}{scope_clause}
                       ORDER BY skill_id"""
                    ).format(
                        account_id_column=psycopg_runtime.sql.SQL(
                            ", account_id" if has_account_id else ""
                        ),
                        project_id_column=psycopg_runtime.sql.SQL(
                            ", project_id" if has_project_id else ""
                        ),
                        scope_kind_column=psycopg_runtime.sql.SQL(
                            ", COALESCE(scope_kind, 'system') AS scope_kind"
                            if has_scope_kind
                            else ""
                        ),
                        source_install_id_column=psycopg_runtime.sql.SQL(
                            ", COALESCE(source_install_id, '') AS source_install_id"
                            if has_source_install_id
                            else ""
                        ),
                        availability_status_column=psycopg_runtime.sql.SQL(
                            ", COALESCE(availability_status, 'available') AS availability_status"
                            if has_availability_status
                            else ""
                        ),
                        new_runs_blocked_column=psycopg_runtime.sql.SQL(
                            ", COALESCE(new_runs_blocked, false) AS new_runs_blocked"
                            if has_new_runs_blocked
                            else ""
                        ),
                        visible_in_catalog_column=psycopg_runtime.sql.SQL(
                            ", COALESCE(visible_in_catalog, true) AS visible_in_catalog"
                            if has_visible_in_catalog
                            else ""
                        ),
                        builder_metadata_column=psycopg_runtime.sql.SQL(
                            ", COALESCE(builder_metadata_jsonb, '{}'::jsonb) AS builder_metadata_jsonb"
                            if has_builder_metadata
                            else ""
                        ),
                        active_clause=psycopg_runtime.sql.SQL(active_clause),
                        scope_clause=(
                            psycopg_runtime.sql.SQL(" AND {}").format(
                                psycopg_runtime.sql.SQL(SQL_AND).join(
                                    psycopg_runtime.sql.SQL(condition)
                                    for condition in scoped_conditions
                                )
                            )
                            if scoped_conditions
                            else psycopg_runtime.sql.SQL("")
                        ),
                    ),
                    {
                        "account_id": normalized_account_id or None,
                        "project_id": normalized_project_id or None,
                    },
                )
            else:
                conditions: list[str] = []
                if has_deleted_at:
                    conditions.append(DELETED_AT_IS_NULL_VALUE)
                conditions.extend(scoped_conditions)
                where_sql = (
                    psycopg_runtime.sql.SQL("WHERE {}").format(
                        psycopg_runtime.sql.SQL(SQL_AND).join(
                            psycopg_runtime.sql.SQL(condition) for condition in conditions
                        )
                    )
                    if conditions
                    else psycopg_runtime.sql.SQL("")
                )
                cur.execute(
                    psycopg_runtime.sql.SQL(
                        """SELECT
                           skill_id,
                           display_name,
                           LEFT(COALESCE(description, ''), 160) AS description_preview,
                           enabled,
                           category,
                           COALESCE(array_length(instructions, 1), 0) AS instruction_count
                           {account_id_column}
                           {project_id_column}
                           {scope_kind_column}
                           {source_install_id_column}
                           {availability_status_column}
                           {new_runs_blocked_column}
                           {visible_in_catalog_column}
                           {builder_metadata_column}
                       FROM registry_skills
                       {where_sql}
                       ORDER BY skill_id"""
                    ).format(
                        account_id_column=psycopg_runtime.sql.SQL(
                            ", account_id" if has_account_id else ""
                        ),
                        project_id_column=psycopg_runtime.sql.SQL(
                            ", project_id" if has_project_id else ""
                        ),
                        scope_kind_column=psycopg_runtime.sql.SQL(
                            ", COALESCE(scope_kind, 'system') AS scope_kind"
                            if has_scope_kind
                            else ""
                        ),
                        source_install_id_column=psycopg_runtime.sql.SQL(
                            ", COALESCE(source_install_id, '') AS source_install_id"
                            if has_source_install_id
                            else ""
                        ),
                        availability_status_column=psycopg_runtime.sql.SQL(
                            ", COALESCE(availability_status, 'available') AS availability_status"
                            if has_availability_status
                            else ""
                        ),
                        new_runs_blocked_column=psycopg_runtime.sql.SQL(
                            ", COALESCE(new_runs_blocked, false) AS new_runs_blocked"
                            if has_new_runs_blocked
                            else ""
                        ),
                        visible_in_catalog_column=psycopg_runtime.sql.SQL(
                            ", COALESCE(visible_in_catalog, true) AS visible_in_catalog"
                            if has_visible_in_catalog
                            else ""
                        ),
                        builder_metadata_column=psycopg_runtime.sql.SQL(
                            ", COALESCE(builder_metadata_jsonb, '{}'::jsonb) AS builder_metadata_jsonb"
                            if has_builder_metadata
                            else ""
                        ),
                        where_sql=where_sql,
                    ),
                    {
                        "account_id": normalized_account_id or None,
                        "project_id": normalized_project_id or None,
                    },
                )
            return [dict(r) for r in cur.fetchall()]

    def save_skill(self, data: dict, author: str = "admin", *, create_only: bool = False) -> None:
        """Upsert a skill; *create_only* inserts it or raises, never touching an existing row."""
        skill_id = data["skill_id"]
        self._assert_skill_anchor_mutable(
            self.get_skill(skill_id, account_id=data.get("account_id")), author=author
        )
        expected_inputs = data.get("expected_inputs")
        if expected_inputs is None:
            expected_inputs = data.get("_inputs", [])
        expected_outputs = data.get("expected_outputs")
        if expected_outputs is None:
            expected_outputs = data.get("_outputs", [])
        input_schema = self._build_contract_schema(expected_inputs)
        output_schema = self._build_contract_schema(expected_outputs)
        has_skill_type = self._column_exists("registry_skills", "skill_type")
        has_builder_metadata = self._column_exists("registry_skills", "builder_metadata_jsonb")
        has_deleted_at = self._column_exists("registry_skills", "deleted_at")
        has_deleted_by = self._column_exists("registry_skills", "deleted_by")
        builder_metadata = normalize_builder_metadata(data.get("builder_metadata_jsonb"))
        clear_deleted_assignments = psycopg_runtime.sql.SQL("")
        if has_deleted_at:
            clear_deleted_assignments += psycopg_runtime.sql.SQL(", deleted_at = NULL")
        if has_deleted_by:
            clear_deleted_assignments += psycopg_runtime.sql.SQL(", deleted_by = NULL")

        with self._transaction() as cur:
            owner = self._skill_save_owner(cur, skill_id, data, create_only=create_only)
            is_new = owner["existing"] is None
            owner_key = owner["owner_key"]
            if create_only:
                # Claim the id before the full write: a taken id, even one in Trash,
                # fails here instead of being updated (or restored) by the upsert.
                with catalog_id_conflicts_as_create_conflict("skill", skill_id):
                    cur.execute(
                        """INSERT INTO registry_skills (skill_id, display_name, account_id)
                           VALUES (%s, %s, %s)
                           ON CONFLICT (owner_key, skill_id) DO NOTHING RETURNING skill_id""",
                        (skill_id, data.get("display_name", skill_id), owner_account_id(owner_key)),
                    )
                if cur.fetchone() is None:
                    raise RegistryCreateConflictError("skill", skill_id)
            payload = {
                "skill_id": skill_id,
                "version": data.get("version", "1.0.0"),
                "display_name": data.get("display_name", skill_id),
                "description": data.get("description", ""),
                "enabled": data.get("enabled", True),
                "category": catalog_category(data.get("category")),
                "instructions": data.get("instructions", []),
                "prompt_template": data.get("prompt_template", ""),
                "examples": json.dumps(data.get("examples", [])),
                "tags": data.get("tags", []),
                "input_schema": json.dumps(input_schema),
                "output_schema": json.dumps(output_schema),
                "builder_metadata_jsonb": json.dumps(builder_metadata),
                "skill_type": str(data.get("skill_type") or "secondary").strip() or "secondary",
            }
            optional_columns = [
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
            optional_column_names = [
                column_name
                for column_name, _ in optional_columns
                if self._column_exists("registry_skills", column_name)
            ]
            for column_name, column_value in optional_columns:
                if column_name in optional_column_names:
                    payload[column_name] = column_value
            with catalog_id_conflicts_as_create_conflict("skill", skill_id):
                if has_skill_type:
                    cur.execute(
                        psycopg_runtime.sql.SQL(
                            """INSERT INTO registry_skills
                           (skill_id, version, display_name, description, enabled,
                            category, instructions, prompt_template, examples, tags, input_schema, output_schema,
                            skill_type{builder_column}{optional_columns})
                           VALUES (%(skill_id)s, %(version)s, %(display_name)s, %(description)s, %(enabled)s,
                                   %(category)s, %(instructions)s, %(prompt_template)s, %(examples)s, %(tags)s, %(input_schema)s, %(output_schema)s,
                                   %(skill_type)s{builder_value}{optional_values})
                           ON CONFLICT (owner_key, skill_id) DO UPDATE SET
                               version = EXCLUDED.version,
                               display_name = EXCLUDED.display_name,
                               description = EXCLUDED.description,
                               enabled = EXCLUDED.enabled,
                               category = EXCLUDED.category,
                               instructions = EXCLUDED.instructions,
                               prompt_template = EXCLUDED.prompt_template,
                               examples = EXCLUDED.examples,
                               tags = EXCLUDED.tags,
                               input_schema = EXCLUDED.input_schema,
                               output_schema = EXCLUDED.output_schema,
                               skill_type = EXCLUDED.skill_type{builder_update}{optional_updates}{clear_deleted_assignments}"""
                        ).format(
                            clear_deleted_assignments=clear_deleted_assignments,
                            builder_column=psycopg_runtime.sql.SQL(BUILDER_METADATA_JSONB_VALUE)
                            if has_builder_metadata
                            else psycopg_runtime.sql.SQL(""),
                            builder_value=psycopg_runtime.sql.SQL(BUILDER_METADATA_JSONB_S_VALUE)
                            if has_builder_metadata
                            else psycopg_runtime.sql.SQL(""),
                            builder_update=psycopg_runtime.sql.SQL(
                                BUILDER_METADATA_JSONB_EXCLUDED_BUILDER_METADATA_SQL
                            )
                            if has_builder_metadata
                            else psycopg_runtime.sql.SQL(""),
                            optional_columns=psycopg_runtime.sql.SQL(
                                "".join(f", {column}" for column in optional_column_names)
                            ),
                            optional_values=psycopg_runtime.sql.SQL(
                                "".join(f", %({column})s" for column in optional_column_names)
                            ),
                            optional_updates=psycopg_runtime.sql.SQL(
                                "".join(
                                    f", {column} = EXCLUDED.{column}"
                                    for column in optional_column_names
                                    # The live row keeps its owner: an upsert never
                                    # moves a skill into another account (ADR 0020).
                                    if column != "account_id"
                                )
                            ),
                        ),
                        payload,
                    )
                else:
                    cur.execute(
                        psycopg_runtime.sql.SQL(
                            """INSERT INTO registry_skills
                           (skill_id, version, display_name, description, enabled,
                            category, instructions, prompt_template, examples, tags, input_schema, output_schema{builder_column}{optional_columns})
                           VALUES (%(skill_id)s, %(version)s, %(display_name)s, %(description)s, %(enabled)s,
                                   %(category)s, %(instructions)s, %(prompt_template)s, %(examples)s, %(tags)s, %(input_schema)s, %(output_schema)s{builder_value}{optional_values})
                           ON CONFLICT (owner_key, skill_id) DO UPDATE SET
                               version = EXCLUDED.version,
                               display_name = EXCLUDED.display_name,
                               description = EXCLUDED.description,
                               enabled = EXCLUDED.enabled,
                               category = EXCLUDED.category,
                               instructions = EXCLUDED.instructions,
                               prompt_template = EXCLUDED.prompt_template,
                               examples = EXCLUDED.examples,
                               tags = EXCLUDED.tags,
                               input_schema = EXCLUDED.input_schema,
                               output_schema = EXCLUDED.output_schema{builder_update}{optional_updates}{clear_deleted_assignments}"""
                        ).format(
                            clear_deleted_assignments=clear_deleted_assignments,
                            builder_column=psycopg_runtime.sql.SQL(BUILDER_METADATA_JSONB_VALUE)
                            if has_builder_metadata
                            else psycopg_runtime.sql.SQL(""),
                            builder_value=psycopg_runtime.sql.SQL(BUILDER_METADATA_JSONB_S_VALUE)
                            if has_builder_metadata
                            else psycopg_runtime.sql.SQL(""),
                            builder_update=psycopg_runtime.sql.SQL(
                                BUILDER_METADATA_JSONB_EXCLUDED_BUILDER_METADATA_SQL
                            )
                            if has_builder_metadata
                            else psycopg_runtime.sql.SQL(""),
                            optional_columns=psycopg_runtime.sql.SQL(
                                "".join(f", {column}" for column in optional_column_names)
                            ),
                            optional_values=psycopg_runtime.sql.SQL(
                                "".join(f", %({column})s" for column in optional_column_names)
                            ),
                            optional_updates=psycopg_runtime.sql.SQL(
                                "".join(
                                    f", {column} = EXCLUDED.{column}"
                                    for column in optional_column_names
                                    # The live row keeps its owner: an upsert never
                                    # moves a skill into another account (ADR 0020).
                                    if column != "account_id"
                                )
                            ),
                        ),
                        payload,
                    )
            self._replace_skill_contract_rows(
                cur, "registry_skill_inputs", skill_id, owner_key, expected_inputs
            )
            self._replace_skill_contract_rows(
                cur, "registry_skill_outputs", skill_id, owner_key, expected_outputs
            )
            self._log_change_cur(
                cur,
                "skill",
                skill_id,
                "create" if is_new else "update",
                data,
                author,
                owner_account_id=owner_account_id(owner_key),
            )
        self._trigger_public_contract_projection_sync()

    def _skill_save_owner(self, cur, skill_id: str, data: dict, *, create_only: bool) -> dict:
        """The owner key a save writes, and the owner of the row it replaces, if any.

        The save acts for the account *data* names, else the bound one. It replaces
        that account's own row or a platform row with the id (only the installation
        account changes a platform row); otherwise it creates a row for the account
        the data names (the bound one, else the installation).
        """
        acting = acting_account(data.get("account_id"))
        existing = resolve_catalog_owner(cur, "skill", skill_id, account_id=acting)
        if existing is not None:
            if create_only:
                raise RegistryCreateConflictError("skill", skill_id)
            require_catalog_row_writable("skill", skill_id, existing, acting)
            return {"owner_key": existing, "existing": existing}
        return {
            "owner_key": str(_system_registry_account_id(data) or "").strip(),
            "existing": None,
        }

    def _replace_skill_contract_rows(
        self, cur, table: str, skill_id: str, owner: str, rows: list[dict]
    ) -> None:
        """Replace a skill's input or output rows (keyed by the skill's owner)."""
        outputs = table == "registry_skill_outputs"
        cur.execute(
            f"DELETE FROM {table} WHERE skill_owner = %s AND skill_id = %s",  # nosec B608 - fixed identifiers
            (owner, skill_id),
        )
        for i, row in enumerate(rows):
            cur.execute(
                f"""INSERT INTO {table}
                   (skill_owner, skill_id, name, type, description, required, sort_order,
                    contract_id, contract_account_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",  # nosec B608 - fixed identifiers
                (
                    owner,
                    skill_id,
                    row.get("name", ""),
                    row.get("type", "text"),
                    row.get("description", ""),
                    row.get("required", outputs),
                    i,
                    row.get("contract_id") or None,
                    self._skill_contract_owner_cur(cur, owner, row.get("contract_id")),
                ),
            )

    def delete_skill(
        self, skill_id: str, author: str = "admin", *, account_id: str | None = None
    ) -> None:
        snapshot = self.get_skill(skill_id, account_id=account_id)
        if not snapshot:
            raise KeyError(f"Skill '{skill_id}' not found")
        self._assert_skill_anchor_mutable(snapshot, author=author)
        has_deleted_at = self._column_exists("registry_skills", "deleted_at")
        has_deleted_by = self._column_exists("registry_skills", "deleted_by")
        with self._transaction() as cur:
            owner = self._skill_write_owner(cur, skill_id, account_id=account_id, snapshot=snapshot)
            if has_deleted_at and has_deleted_by:
                cur.execute(
                    "UPDATE registry_skills SET deleted_at = NOW(), deleted_by = %s"
                    " WHERE owner_key = %s AND skill_id = %s AND deleted_at IS NULL",
                    (author, owner, skill_id),
                )
            elif has_deleted_at:
                cur.execute(
                    "UPDATE registry_skills SET deleted_at = NOW()"
                    " WHERE owner_key = %s AND skill_id = %s AND deleted_at IS NULL",
                    (owner, skill_id),
                )
            else:
                cur.execute(
                    "DELETE FROM registry_skills WHERE owner_key = %s AND skill_id = %s",
                    (owner, skill_id),
                )
            self._log_change_cur(
                cur,
                "skill",
                skill_id,
                "delete",
                snapshot,
                author,
                owner_account_id=owner_account_id(owner),
            )
        self._trigger_public_contract_projection_sync()

    def toggle_skill(self, skill_id: str, *, account_id: str | None = None) -> bool:
        snapshot = self.get_skill(skill_id, account_id=account_id)
        if not snapshot:
            raise KeyError(f"Skill '{skill_id}' not found")
        self._assert_skill_anchor_mutable(snapshot)
        with self._transaction() as cur:
            owner = self._skill_write_owner(cur, skill_id, account_id=account_id, snapshot=snapshot)
            cur.execute(
                "UPDATE registry_skills SET enabled = NOT enabled"
                " WHERE owner_key = %s AND skill_id = %s RETURNING enabled",
                (owner, skill_id),
            )
            row = cur.fetchone()
            if not row:
                raise KeyError(f"Skill '{skill_id}' not found")
            enabled = row["enabled"]
            snapshot = dict(snapshot)
            snapshot["enabled"] = enabled
            self._log_change_cur(
                cur,
                "skill",
                skill_id,
                "update",
                snapshot,
                "admin",
                owner_account_id=owner_account_id(owner),
            )
        self._trigger_public_contract_projection_sync()
        return enabled

    def get_agents_using_skill(self, skill_id: str, *, account_id: str | None = None) -> list[str]:
        """Agents the acting account sees that use the skill *skill_id* names for it."""
        with self._cursor() as cur:
            owner = self._skill_owner_cur(cur, skill_id, account_id=account_id)
            if owner is None:
                return []
            return self._agents_using_skill_cur(cur, owner, skill_id, acting_account(account_id))

    def get_skill_dependents(
        self, skill_id: str, *, limit: int = 26, account_id: str | None = None
    ) -> list[dict]:
        """What uses the skill: agents, workflow steps and published blocks.

        An account's skill is used only within that account. A platform skill may
        be used by every account, and every use is listed, so removing it is
        blocked while any account uses it.
        """
        bounded_limit = max(1, min(int(limit), 100))
        with self._cursor() as cur:
            owner = self._skill_owner_cur(cur, skill_id, account_id=account_id)
            if owner is None:
                return []
            step_account_sql = " AND s.account_id = %s" if owner else ""
            block_account_sql = " AND b.account_id = %s" if owner else ""
            account_params: tuple = (owner,) if owner else ()
            cur.execute(
                f"""SELECT dependency_kind, dependency_id
                   FROM (
                       SELECT 'agent'::text AS dependency_kind,
                              a.agent_id::text AS dependency_id
                       FROM registry_agent_skills relation
                       JOIN registry_agents a
                         ON a.owner_key = relation.agent_owner AND a.agent_id = relation.agent_id
                       WHERE relation.skill_owner = %s AND relation.skill_id = %s

                       UNION

                       SELECT 'workflow_step'::text AS dependency_kind,
                              CONCAT(s.owner_workflow_id, '/', s.step_id)::text
                                  AS dependency_id
                       FROM registry_workflow_steps s
                       WHERE s.skill_id = %s{step_account_sql}

                       UNION

                       SELECT 'published_block'::text AS dependency_kind,
                              block_key::text AS dependency_id
                       FROM registry_published_block_contracts b
                       WHERE source_kind = 'agent'
                         AND split_part(source_ref, '::', 2) = %s{block_account_sql}
                   ) dependencies
                   ORDER BY dependency_kind, dependency_id
                   LIMIT %s""",  # nosec B608 - fixed identifiers
                (
                    owner,
                    skill_id,
                    skill_id,
                    *account_params,
                    skill_id,
                    *account_params,
                    bounded_limit,
                ),
            )
            return [dict(row) for row in cur.fetchall()]

    def _skill_contract_owner_cur(self, cur, skill_owner: str, contract_id: Any) -> str | None:
        """The account of the data contract a skill input or output names.

        A skill may only name a data contract of its own account; a skill without
        an account (a platform row) names one of the default account. A contract
        of another account is reported as missing (ADR 0020, C4a).
        """
        normalized = str(contract_id or "").strip()
        if not normalized:
            return None
        owner = platform_catalog_owner(owner_account_id(skill_owner))
        cur.execute(
            "SELECT 1 AS ok FROM registry_data_contracts "
            "WHERE account_id = %s AND contract_id = %s FOR KEY SHARE",
            (owner, normalized),
        )
        if cur.fetchone() is None:
            raise ValueError(f"Referenced data contract '{normalized}' does not exist")
        return owner

    def _skill_contract_read(self, table: str, skill_id: str, columns: str) -> list[dict]:
        with self._cursor() as cur:
            owner = self._skill_owner_cur(cur, skill_id)
            if owner is None:
                return []
            cur.execute(
                f"""SELECT {columns}, dc.display_name AS contract_display_name,
                          dc.kind AS contract_kind, dc.schema_json AS contract_schema,
                          dc.enabled AS contract_enabled
                   FROM {table} r
                   LEFT JOIN registry_data_contracts dc
                     ON dc.account_id = r.contract_account_id AND dc.contract_id = r.contract_id
                   WHERE r.skill_owner = %s AND r.skill_id = %s
                   ORDER BY r.sort_order""",  # nosec B608 - fixed identifiers
                (owner, skill_id),
            )
            return [dict(r) for r in cur.fetchall()]

    def get_skill_inputs(self, skill_id: str) -> list[dict]:
        return self._skill_contract_read("registry_skill_inputs", skill_id, "r.*")

    def _set_skill_contract(self, skill_id: str, rows: list[dict], *, outputs: bool) -> None:
        snapshot = self.get_skill(skill_id)
        if not snapshot:
            raise KeyError(f"Skill '{skill_id}' not found")
        self._assert_skill_anchor_mutable(snapshot)
        for row in rows:
            if not str((row or {}).get("name") or "").strip():
                raise KeyError("name")
        schema = self._build_contract_schema(rows)
        table = "registry_skill_outputs" if outputs else "registry_skill_inputs"
        schema_column = "output_schema" if outputs else "input_schema"
        with self._transaction() as cur:
            owner = self._skill_write_owner(cur, skill_id, snapshot=snapshot)
            self._replace_skill_contract_rows(cur, table, skill_id, owner, rows)
            cur.execute(
                f"UPDATE registry_skills SET {schema_column} = %s"  # nosec B608 - fixed identifiers
                " WHERE owner_key = %s AND skill_id = %s",
                (json.dumps(schema), owner, skill_id),
            )
            snapshot = dict(snapshot)
            key = "outputs" if outputs else "inputs"
            snapshot[f"expected_{key}"] = list(rows)
            snapshot[f"_{key}"] = list(rows)
            snapshot[schema_column] = schema
            self._log_change_cur(
                cur,
                "skill",
                skill_id,
                "update",
                snapshot,
                "admin",
                owner_account_id=owner_account_id(owner),
            )
        self._trigger_public_contract_projection_sync()

    def set_skill_inputs(self, skill_id: str, inputs: list[dict]) -> None:
        self._set_skill_contract(skill_id, inputs, outputs=False)

    def _projected_skill_outputs(self, skill_id: str) -> list[dict]:
        if not str(skill_id or "").startswith("extension."):
            return []

        from core.application.registry.projected_artifact_rows import projected_artifact_rows

        projected = next(
            (
                row
                for row in projected_artifact_rows(self, "skill", "skill_id")
                if str(row.get("skill_id") or "") == skill_id
            ),
            None,
        )
        if projected is None:
            return []
        return [
            dict(output)
            for output in projected.get("expected_outputs") or []
            if isinstance(output, dict) and str(output.get("name") or "").strip()
        ]

    def get_skill_outputs(self, skill_id: str) -> list[dict]:
        rows = self._skill_contract_read("registry_skill_outputs", skill_id, "r.*")
        return rows or self._projected_skill_outputs(skill_id)

    def get_skill_contract(self, skill_id: str) -> dict:
        """Return the output contract for a skill.

        Returns a dict with:
          required_fields: list of field names that MUST be present and non-empty
          optional_fields: list of field names that are tracked but not enforced
          all_fields: list of {name, type, required, description} dicts

        Returns empty contract (no required_fields) if skill has no outputs defined.
        """
        rows = self._skill_contract_read(
            "registry_skill_outputs",
            skill_id,
            "r.name, r.type, r.description, r.required, r.contract_id",
        )
        rows = rows or self._projected_skill_outputs(skill_id)
        return {
            "skill_id": skill_id,
            "required_fields": [r["name"] for r in rows if r.get("required", True)],
            "optional_fields": [r["name"] for r in rows if not r.get("required", True)],
            "all_fields": rows,
        }

    def set_skill_outputs(self, skill_id: str, outputs: list[dict]) -> None:
        self._set_skill_contract(skill_id, outputs, outputs=True)
