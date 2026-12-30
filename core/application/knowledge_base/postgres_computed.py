"""Links that follow from data, kept apart from the links people wrote."""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from core.application.knowledge_base.postgres_sync import SyncStorage
from core.application.knowledge_base.storage import Row


class ComputedStorage(SyncStorage):
    def replace_computed_set(
        self, values: Mapping[str, Any], links: Sequence[tuple[str, str, float, int]]
    ) -> Row:
        """The old set stays visible until the transaction ends. Two runs of one workflow
        wait for each other here."""
        place = "author" if values["status"] == "waiting" else "source"
        self.cur.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (
                "knowledge-computed:"
                + ":".join(str(values[k]) for k in ("base_id", "to_base_id", "kind", place)),
            ),
        )
        self.cur.execute(
            f"""
            DELETE FROM knowledge_computed_sets
             WHERE base_id = %(base_id)s AND to_base_id = %(to_base_id)s AND kind = %(kind)s
               AND status = %(status)s AND {place} = %({place})s
            """,  # nosec B608
            dict(values),
        )
        [row] = self._named(
            """
            INSERT INTO knowledge_computed_sets (
                account_id, base_id, to_base_id, kind, source, status, author, note, counts_jsonb)
            VALUES (%(account_id)s, %(base_id)s, %(to_base_id)s, %(kind)s, %(source)s,
                    %(status)s, %(author)s, %(note)s, %(counts)s::jsonb)
            RETURNING id::text, calculated_at
            """,
            {**values, "counts": json.dumps(values["counts"])},
        )
        sources, targets, strengths, cases = (list(column) for column in zip(*links, strict=True))
        self.cur.execute(
            """
            INSERT INTO knowledge_computed_links (
                set_id, source_card_id, target_card_id, strength, cases)
            SELECT %s, * FROM unnest(%s::uuid[], %s::uuid[], %s::float8[], %s::int[])
            """,
            (row["id"], sources, targets, strengths, cases),
        )
        return row

    def computed_sets(self, account_id: str, *, status: str = "", lock: bool = False) -> list[Row]:
        return self._named(
            """
            SELECT s.id::text, s.base_id::text, b.name AS base_name, s.to_base_id::text,
                   t.name AS to_base_name, s.kind, s.source, s.status, s.author, s.note,
                   s.counts_jsonb, s.calculated_at, w.display_name AS workflow_name
              FROM knowledge_computed_sets s
              JOIN knowledge_bases b ON b.id = s.base_id
              JOIN knowledge_bases t ON t.id = s.to_base_id
              LEFT JOIN registry_workflows w
                     ON 'workflow:' || w.workflow_id = s.source AND w.deleted_at IS NULL
             WHERE s.account_id = %(account_id)s AND (%(status)s = '' OR (
                   s.status = %(status)s AND b.deleted_at IS NULL AND t.deleted_at IS NULL))
             ORDER BY s.calculated_at DESC, s.id
            """
            + (" FOR UPDATE OF s" if lock else ""),
            {"account_id": account_id, "status": status},
        )

    def computed_examples(self, set_id: str, limit: int) -> list[Row]:
        """The strongest links of a set, by the titles of their cards."""
        return self._all(
            """
            SELECT sr.content_jsonb ->> 'title' AS source, tr.content_jsonb ->> 'title' AS target,
                   l.strength, l.cases
              FROM knowledge_computed_links l
              JOIN knowledge_cards s ON s.id = l.source_card_id
              JOIN knowledge_card_revisions sr ON sr.card_id = s.id
               AND sr.revision = COALESCE(s.published_revision, s.last_revision)
              JOIN knowledge_cards t ON t.id = l.target_card_id
              JOIN knowledge_card_revisions tr ON tr.card_id = t.id
               AND tr.revision = COALESCE(t.published_revision, t.last_revision)
             WHERE l.set_id = %s
             ORDER BY l.strength DESC, l.cases DESC, 1, 2 LIMIT %s
            """,
            (set_id, limit),
        )

    def activate_computed_set(self, set_id: str) -> None:
        self.cur.execute(
            """
            DELETE FROM knowledge_computed_sets old USING knowledge_computed_sets new
             WHERE new.id = %s AND old.status = 'active' AND old.id <> new.id
               AND (old.base_id, old.to_base_id, old.kind, old.source)
                 = (new.base_id, new.to_base_id, new.kind, new.source)
            """,
            (set_id,),
        )
        self.cur.execute(
            "UPDATE knowledge_computed_sets SET status = 'active' WHERE id = %s", (set_id,)
        )

    def delete_computed_set(self, set_id: str) -> None:
        self.cur.execute("DELETE FROM knowledge_computed_sets WHERE id = %s", (set_id,))

    def computed_ends(
        self, account_id: str, card_ids: Collection[str]
    ) -> list[tuple[str, str, str]]:
        """The confirmed links from or to the cards, as (source, target, kind)."""
        rows = self._named(
            """
            SELECT DISTINCT l.source_card_id::text AS source, l.target_card_id::text AS target,
                   s.kind
              FROM knowledge_computed_links l
              JOIN knowledge_computed_sets s ON s.id = l.set_id AND s.status = 'active'
             WHERE s.account_id = %(account_id)s
               AND (l.source_card_id = ANY(%(ids)s::uuid[])
                    OR l.target_card_id = ANY(%(ids)s::uuid[]))
            """,
            {"account_id": account_id, "ids": sorted(card_ids)},
        )
        return [(row["source"], row["target"], row["kind"]) for row in rows]

    def computed_facts(
        self,
        account_id: str,
        card_id: str,
        others: Collection[str],
        *,
        kind: str,
        reverse: bool | None,
    ) -> list[Row]:
        """The newest strength of the links between a card and each of the others."""
        return self._named(
            """
            SELECT DISTINCT ON (card_id) card_id, strength, cases, calculated_at FROM (
                SELECT CASE WHEN l.source_card_id = %(card_id)s THEN l.target_card_id
                            ELSE l.source_card_id END::text AS card_id,
                       l.strength, l.cases, s.calculated_at
                  FROM knowledge_computed_links l
                  JOIN knowledge_computed_sets s ON s.id = l.set_id AND s.status = 'active'
                 WHERE s.account_id = %(account_id)s AND (%(kind)s = '' OR s.kind = %(kind)s)
                   AND ((l.source_card_id = %(card_id)s AND l.target_card_id = ANY(%(others)s::uuid[])
                         AND %(reverse)s IS NOT TRUE)
                     OR (l.target_card_id = %(card_id)s AND l.source_card_id = ANY(%(others)s::uuid[])
                         AND %(reverse)s IS NOT FALSE))) AS known
             ORDER BY card_id, calculated_at DESC, strength DESC
            """,
            {
                "account_id": account_id,
                "card_id": card_id,
                "others": sorted(others),
                "kind": kind,
                "reverse": reverse,
            },
        )

    def computed_links_of(
        self,
        account_id: str,
        audiences: Collection[str],
        card_id: str,
        *,
        same_both_ways: Collection[str],
        base_ids: Collection[str] | None,
        marked: bool,
        limit: int,
    ) -> list[Row]:
        """The strongest links of a card for each kind, direction and base, with how many
        there are. A pair that was counted twice shows the newer count."""
        return self._named(
            """
            WITH near AS (
                SELECT l.set_id, l.target_card_id AS card_id, 'out' AS direction,
                       l.strength, l.cases
                  FROM knowledge_computed_links l WHERE l.source_card_id = %(card_id)s
                 UNION ALL
                SELECT l.set_id, l.source_card_id, 'in', l.strength, l.cases
                  FROM knowledge_computed_links l WHERE l.target_card_id = %(card_id)s),
            newest AS (
                SELECT DISTINCT ON (kind, direction, card_id) * FROM (
                    SELECT s.kind, s.calculated_at, n.card_id, n.strength, n.cases,
                           CASE WHEN s.kind = ANY(%(same)s) THEN '' ELSE n.direction END
                               AS direction
                      FROM near n
                      JOIN knowledge_computed_sets s ON s.id = n.set_id AND s.status = 'active'
                       AND s.account_id = %(account_id)s) AS known
                 ORDER BY kind, direction, card_id, calculated_at DESC),
            ranked AS (
                SELECT n.*, c.base_id::text, b.name AS base_name, b.audience,
                       c.published_revision AS revision, r.content_jsonb ->> 'title' AS title,
                       count(*) OVER same_list AS total,
                       row_number() OVER (
                           same_list ORDER BY n.strength DESC, n.cases DESC,
                                     lower(r.content_jsonb ->> 'title'), c.id) AS place
                  FROM newest n
                  JOIN knowledge_cards c ON c.id = n.card_id
                  JOIN knowledge_bases b ON b.id = c.base_id AND b.status = 'active'
                   AND b.audience = ANY(%(audiences)s)
                   AND (%(base_ids)s::uuid[] IS NULL OR b.id = ANY(%(base_ids)s::uuid[]))
                  JOIN knowledge_card_revisions r
                    ON r.card_id = c.id AND r.revision = c.published_revision
                 WHERE %(marked)s OR COALESCE(r.standard_jsonb ->> 'absent', '') <> 'marked'
                WINDOW same_list AS (PARTITION BY n.kind, n.direction, c.base_id))
            SELECT kind, direction, card_id::text, strength, cases, calculated_at, base_id,
                   base_name, audience, revision, title, total
              FROM ranked WHERE place <= %(limit)s
             ORDER BY kind, direction DESC, base_name, base_id, place
            """,
            {
                "account_id": account_id,
                "audiences": sorted(audiences),
                "card_id": card_id,
                "same": sorted(same_both_ways),
                "base_ids": base_ids,
                "marked": marked,
                "limit": limit,
            },
        )


__all__ = ["ComputedStorage"]
