# ruff: noqa: F403, F405
# mypy: ignore-errors
"""Registry dependency guards used by trash / hard-delete of agents and skills.

Split out of ``command_services_trash_public_mixin`` unchanged:
``TrashLifecycleServicePublicMixin`` inherits these static helpers, which clear
an agent's derived published blocks and refuse to remove a skill that registry
objects still depend on.
"""

from __future__ import annotations

from .command_services_common import *  # NOSONAR


class TrashLifecycleServiceDependencyGuardsMixin:
    """Static registry-dependency checks for agent and skill lifecycle actions."""

    @staticmethod
    def _purge_agent_published_blocks(bl: Any, agent_id: str, *, account_id: str) -> None:
        """Remove the published-block contracts an agent owns, before it is purged.

        A published block is derived from its agent, but hard-deleting the agent
        left the block behind. The orphan then counted as a dependent of the
        agent's skill forever, so that skill could never be trashed or deleted
        through any surface. Removing the derived rows with their owner stops new
        orphans from being created; the dependency query separately ignores
        orphans that already exist.
        """
        normalized = str(agent_id or "").strip()
        owner = str(account_id or "").strip()
        if not normalized or not owner:
            return
        with bl.conn.cursor() as cur:
            # Only the blocks of the agent's own account: another account's agent
            # may use the same id (ADR 0084, section 11).
            cur.execute(
                """
                DELETE FROM registry_published_block_contracts
                 WHERE source_kind = 'agent'
                   AND split_part(source_ref, '::', 1) = %s
                   AND account_id::text = %s
                """,
                (normalized, owner),
            )

    @staticmethod
    def _require_skill_without_dependents(
        bl: Any,
        skill_id: str,
        *,
        action: str,
        owner_key: str | None = None,
    ) -> None:
        """Refuse to remove a skill something still uses.

        *owner_key* names the skill's row (its account, empty for a platform
        skill). An account's skill is used only inside that account; a platform
        skill counts the uses of every account. Without it, uses of every row
        with the id count, which can only refuse more.
        """
        owner = None if owner_key is None else str(owner_key).strip()
        relation_sql = "" if owner is None else " AND relation.skill_owner = %s"
        account_sql = "" if not owner else " AND {alias}.account_id::text = %s"
        relation_params: tuple = () if owner is None else (owner,)
        account_params: tuple = () if not owner else (owner,)
        with bl.conn.cursor() as cur:
            cur.execute(
                """
                SELECT dependency_kind, dependency_id
                FROM (
                    SELECT 'agent'::text AS dependency_kind,
                           a.agent_id::text AS dependency_id
                    FROM registry_agent_skills relation
                    JOIN registry_agents a
                      ON a.owner_key = relation.agent_owner AND a.agent_id = relation.agent_id
                    WHERE relation.skill_id = %s{relation_sql}

                    UNION

                    SELECT 'workflow_step'::text AS dependency_kind,
                           CONCAT(s.owner_workflow_id, '/', s.step_id)::text
                               AS dependency_id
                    FROM registry_workflow_steps s
                    WHERE s.skill_id = %s{step_account_sql}

                    UNION

                    -- Only blocks whose owning agent still exists may hold a
                    -- skill. The agent branch above drops deleted agents through
                    -- its JOIN; without the matching guard here, an agent's
                    -- published-block contract outlived the agent's hard delete
                    -- and blocked its skill permanently, through every product
                    -- surface, with no way for an operator to clear it.
                    SELECT 'published_block'::text AS dependency_kind,
                           block_key::text AS dependency_id
                    FROM registry_published_block_contracts blocks
                    WHERE source_kind = 'agent'
                      AND split_part(source_ref, '::', 2) = %s{block_account_sql}
                      AND EXISTS (
                          SELECT 1
                          FROM registry_agents owner
                          WHERE owner.agent_id = split_part(blocks.source_ref, '::', 1)
                            AND (owner.account_id = blocks.account_id
                                 OR owner.account_id IS NULL)
                      )
                ) dependencies
                ORDER BY dependency_kind, dependency_id
                LIMIT 26
                """.format(
                    relation_sql=relation_sql,
                    step_account_sql=account_sql.format(alias="s"),
                    block_account_sql=account_sql.format(alias="blocks"),
                ),
                (
                    skill_id,
                    *relation_params,
                    skill_id,
                    *account_params,
                    skill_id,
                    *account_params,
                ),
            )
            rows = cur.fetchall() or []
        dependent_ids: list[str] = []
        for row in rows[:25]:
            if isinstance(row, Mapping):
                kind = str(row.get("dependency_kind") or "agent").strip() or "agent"
                identity = str(row.get("dependency_id") or "").strip()
            else:
                values = list(row or [])
                kind = str(values[0] if len(values) > 1 else "agent").strip() or "agent"
                raw_identity = values[0] if values else ""
                if len(values) > 1:
                    raw_identity = values[1]
                identity = str(raw_identity).strip()
            if identity:
                dependent_ids.append(f"{kind}:{identity}")
        if dependent_ids:
            truncated = len(rows) > 25
            operator_action = (
                f"Remove or replace every listed dependency before {action} the skill."
            )
            raise ServiceConflictError(
                f"Skill '{skill_id}' still has dependent registry objects: "
                f"{', '.join(dependent_ids)}. {operator_action}",
                payload={
                    "error": "registry_dependency_conflict",
                    "entity_type": "registry_skill",
                    "entity_id": skill_id,
                    "dependent_ids": dependent_ids,
                    "action": operator_action,
                    **({"dependent_ids_truncated": True} if truncated else {}),
                },
            )

    @staticmethod
    def _require_skill_without_enabled_agent_dependents(bl: Any, skill_id: str) -> None:
        TrashLifecycleServiceDependencyGuardsMixin._require_skill_without_dependents(
            bl,
            skill_id,
            action="hard deleting",
        )


__all__ = [name for name in globals() if not name.startswith("__")]
