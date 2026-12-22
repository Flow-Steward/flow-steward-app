"""Workflows and runs beside the knowledge tables: which steps name a base, and which cards
a run used."""

from __future__ import annotations

import json
from collections.abc import Sequence

from core.application.knowledge_base.postgres_relations import RelationStorage
from core.application.knowledge_base.storage import Row


class RunStorage(RelationStorage):
    def workflow_uses(self, account_id: str, base_id: str) -> list[Row]:
        return self._all(
            """
            SELECT DISTINCT w.workflow_id, w.display_name AS name,
                   s.override -> 'knowledge_base' ->> 'action' AS action
              FROM registry_workflow_steps s
              JOIN registry_workflows w ON w.workflow_id = s.owner_workflow_id
             WHERE s.step_kind = 'knowledge_base'
               AND w.deleted_at IS NULL AND w.account_id = %s
               AND s.override -> 'knowledge_base' -> 'base_ids' @> %s::jsonb
            """,
            (account_id, json.dumps([base_id])),
        )

    def add_run_cards(
        self,
        job_id: str,
        account_id: str,
        step_id: str,
        action: str,
        cards: Sequence[tuple[str, str, int]],
    ) -> None:
        """Only cards that still exist: one may be erased while the run goes on."""
        self.cur.execute(
            """
            INSERT INTO knowledge_run_cards (
                job_id, account_id, step_id, action, base_id, card_id, revision
            )
            SELECT %s, %s, %s, %s, c.base_id, c.id, used.revision
              FROM unnest(%s::uuid[], %s::integer[]) AS used (card_id, revision)
              JOIN knowledge_cards c ON c.id = used.card_id AND c.account_id = %s
            ON CONFLICT DO NOTHING
            """,
            (
                job_id,
                account_id,
                step_id,
                action,
                [card_id for _base, card_id, _revision in cards],
                [revision for _base, _card, revision in cards],
                account_id,
            ),
        )

    def mark_reading_run(self, job_id: str) -> None:
        self.cur.execute(
            """
            WITH RECURSIVE chain (id, parent) AS (
                SELECT j.id, j.meta ->> 'parent_job_id' FROM jobs j WHERE j.id = %s
                UNION
                SELECT j.id, j.meta ->> 'parent_job_id'
                  FROM chain JOIN jobs j ON j.id::text = chain.parent
            )
            INSERT INTO knowledge_runs (job_id) SELECT id FROM chain ON CONFLICT DO NOTHING
            """,
            (job_id,),
        )

    def runs_of_card(self, card_id: str, limit: int) -> list[Row]:
        return self._all(
            """
            SELECT r.job_id::text, r.step_id, r.action, r.revision, r.used_at,
                   j.status, j.project_id::text, j.selected_workflow AS workflow_id,
                   COALESCE(w.display_name, j.selected_workflow, '') AS workflow_name
              FROM knowledge_run_cards r
              JOIN jobs j ON j.id = r.job_id AND j.deleted_at IS NULL
              LEFT JOIN registry_workflows w ON w.workflow_id = j.selected_workflow
             WHERE r.card_id = %s
             ORDER BY r.used_at DESC, r.job_id, r.step_id
             LIMIT %s
            """,
            (card_id, limit),
        )


__all__ = ["RunStorage"]
