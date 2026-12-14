"""
SkillRegistry — manages skill manifests loaded from PostgreSQL.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from core.application.management.errors import ServiceScopeNotFoundError
from core.application.registry.catalog_owner import OwnerKeyedManifests, row_owner_key
from core.application.registry.skill_manifest import SkillManifest

if TYPE_CHECKING:
    from core.application.registry.agent_manifest import AgentManifest
    from core.application.registry.db_store import RegistryDBStore

logger = logging.getLogger(__name__)


class SkillRegistry:
    def __init__(self, db_store: RegistryDBStore):
        self._db_store = db_store
        # Keyed by (owner_key, skill_id) (ADR 0084, section 11).
        self._skills = OwnerKeyedManifests()
        self._load_from_db()

    def _load_from_db(self) -> None:
        self._skills.clear()
        try:
            rows = self._db_store.list_skills()
            for row in rows:
                try:
                    if (
                        str(row.get("skill_id") or "").startswith("extension.")
                        and str(row.get("source_install_id") or "").strip()
                    ):
                        # Install-owned identity anchors have no active runtime
                        # content. Active projections are loaded below.
                        continue
                    manifest = SkillManifest.from_db_row(row)
                    self._skills.put(row_owner_key(row), manifest.skill_id, manifest)
                except Exception as e:
                    logger.exception(
                        "Failed to load skill from DB row %s: %s", row.get("skill_id"), e
                    )
            from core.application.registry.projected_artifact_rows import projected_artifact_rows

            for row in projected_artifact_rows(self._db_store, "skill", "skill_id"):
                try:
                    # The projected row already carries the declared I/O as
                    # `_inputs`/`_outputs`, as a registry row does.
                    manifest = SkillManifest.from_db_row(row)
                    self._skills.put(row_owner_key(row), manifest.skill_id, manifest)
                except Exception as e:
                    logger.exception(
                        "Failed to load projected skill %s: %s", row.get("skill_id"), e
                    )
            logger.debug("Loaded %d skills from DB", len(self._skills))
        except Exception as e:
            logger.exception("Failed to load skills from DB: %s", e)

    def get_skill(self, skill_id: str, *, account_id: str | None = None) -> SkillManifest | None:
        return self._skills.get(skill_id, account_id)

    def resolve_assigned_skill(
        self,
        agent: AgentManifest,
        skill_id: str,
        *,
        scope: Mapping[str, Any],
        project_id: str | None = None,
    ) -> SkillManifest:
        """Read only the selected assigned skill under the invocation's runtime scope."""
        from core.application.workflows.discovery.scoped_capability_catalog import (
            ScopedCapabilityCatalog,
        )

        message = "Selected skill is unavailable in the current scope."
        if not skill_id or skill_id not in agent.skills:
            raise ServiceScopeNotFoundError(message)
        try:
            row = ScopedCapabilityCatalog(self._db_store).assert_assigned_skill_available(
                scope=scope,
                project_id=project_id,
                skill_id=skill_id,
            )
        except ValueError as exc:
            raise ServiceScopeNotFoundError(message) from exc
        return SkillManifest.from_db_row(row)

    def list_all(self) -> list[SkillManifest]:
        return list(self._skills.values())

    def list_enabled(self) -> list[SkillManifest]:
        return [c for c in self._skills.values() if c.enabled]

    def list_by_category(self, category: str) -> list[SkillManifest]:
        return [c for c in self._skills.values() if c.category == category]

    def reload(self) -> None:
        logger.info("Reloading skill registry from DB")
        self._load_from_db()
        logger.info("Skill registry reloaded: %d skills", len(self._skills))
