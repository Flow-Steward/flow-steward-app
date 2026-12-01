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
    def _purge_agent_published_blocks(bl: Any, agent_id: str) -> None:
        """Remove the published-block contracts an agent owns, before it is purged.

        A published block is derived from its agent, but hard-deleting the agent
        left the block behind. The orphan then counted as a dependent of the
        agent's skill forever, so that skill could never be trashed or deleted
        through any surface. Removing the derived rows with their owner stops new
        orphans from being created; the dependency query separately ignores
        orphans that already exist.
        """
        normalized = str(agent_id or "").strip()
        if not normalized:
            return
        with bl.conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM registry_published_block_contracts
                 WHERE source_kind = 'agent'
                   AND split_part(source_ref, '::', 1) = %s
                """,
                (normalized,),
            )

    @staticmethod
    def _require_skill_without_dependents(
        bl: Any,
        skill_id: str,
        *,
        action: str,
    ) -> None:
        with bl.conn.cursor() as cur:
            cur.execute(
                """
                SELECT dependency_kind, dependency_id
                FROM (
                    SELECT 'agent'::text AS dependency_kind,
                           a.agent_id::text AS dependency_id
                    FROM registry_agent_skills relation
                    JOIN registry_agents a ON a.agent_id = relation.agent_id
                    WHERE relation.skill_id = %s

                    UNION

                    SELECT 'workflow_step'::text AS dependency_kind,
                           CONCAT(s.owner_workflow_id, '/', s.step_id)::text
                               AS dependency_id
                    FROM registry_workflow_steps s
                    WHERE s.skill_id = %s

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
                      AND split_part(source_ref, '::', 2) = %s
                      AND EXISTS (
                          SELECT 1
                          FROM registry_agents owner
                          WHERE owner.agent_id = split_part(blocks.source_ref, '::', 1)
                      )
                ) dependencies
                ORDER BY dependency_kind, dependency_id
                LIMIT 26
                """,
                (skill_id, skill_id, skill_id),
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
