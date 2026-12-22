"""The kinds of links, and the links themselves as they are followed, in PostgreSQL."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from core.application.knowledge_base.postgres_types import TypeStorage
from core.application.knowledge_base.storage import Row
from core.infrastructure.db import knowledge_graph_store

_LOCKS = {
    "share": "SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))",
    "update": "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
}


class RelationStorage(TypeStorage):
    # -- kinds -------------------------------------------------------------------------

    def relation_kinds(self, account_id: str, *, lock: str = "") -> list[Row]:
        if lock:
            self.cur.execute(_LOCKS[lock], (f"knowledge-relation-kinds:{account_id}",))
        return self._all(
            "SELECT id::text, name, reverse_name, meaning, from_type_ids::text[], "
            "to_type_ids::text[], hidden, revision FROM knowledge_relation_kinds "
            "WHERE account_id = %s ORDER BY lower(name)",
            (account_id,),
        )

    def insert_relation_kind(self, account_id: str, values: Mapping[str, Any]) -> str:
        [row] = self._named(
            """
            INSERT INTO knowledge_relation_kinds (
                id, account_id, name, reverse_name, meaning, from_type_ids, to_type_ids, hidden,
                created_by, updated_by)
            VALUES (%(id)s, %(account_id)s, %(name)s, %(reverse_name)s, %(meaning)s,
                    %(from_type_ids)s::uuid[], %(to_type_ids)s::uuid[], %(hidden)s,
                    %(actor)s, %(actor)s)
            RETURNING id::text
            """,
            {**values, "account_id": account_id},
        )
        return str(row["id"])

    def update_relation_kind(self, kind_id: str, values: Mapping[str, Any]) -> None:
        self.cur.execute(
            """
            UPDATE knowledge_relation_kinds
               SET name = %(name)s, reverse_name = %(reverse_name)s, meaning = %(meaning)s,
                   from_type_ids = %(from_type_ids)s::uuid[],
                   to_type_ids = %(to_type_ids)s::uuid[], hidden = %(hidden)s,
                   revision = revision + 1, updated_by = %(actor)s, updated_at = now()
             WHERE id = %(kind_id)s
            """,
            {**values, "kind_id": kind_id},
        )

    def delete_relation_kind(self, kind_id: str) -> None:
        self.cur.execute("DELETE FROM knowledge_relation_kinds WHERE id = %s", (kind_id,))

    def relation_kind_usage(self, account_id: str, kind_id: str) -> int:
        """Reads every kept revision: an administrator asks once, to delete a kind."""
        [row] = self._named(
            """
            SELECT count(*) AS cards FROM (
                SELECT r.card_id FROM knowledge_card_revisions r
                  JOIN knowledge_cards c ON c.id = r.card_id AND c.account_id = %(account_id)s
                 WHERE r.content_jsonb -> 'relations' @> %(link)s::jsonb
                 UNION
                SELECT k.card_id FROM knowledge_draft_cards k
                  JOIN knowledge_drafts d ON d.id = k.draft_id AND d.account_id = %(account_id)s
                 WHERE k.content_jsonb -> 'relations' @> %(link)s::jsonb) AS used
            """,
            {"account_id": account_id, "link": f'[{{"kind": "{kind_id}"}}]'},
        )
        return int(row["cards"])

    def relation_counts(self, account_id: str) -> dict[str, int]:
        rows = self._all(
            "SELECT kind, count(*) AS links FROM knowledge_relations WHERE account_id = %s "
            "GROUP BY kind",
            (account_id,),
        )
        return {row["kind"]: int(row["links"]) for row in rows}

    # -- following links ---------------------------------------------------------------

    def links(self, account_id: str, card_ids: Collection[str]) -> list[tuple[str, str, str]]:
        ids = sorted(card_ids)
        found = knowledge_graph_store.links(self.cur, account_id, ids)
        return self.table_links(account_id, ids) if found is None else found

    def table_links(self, account_id: str, card_ids: Sequence[str]) -> list[tuple[str, str, str]]:
        """What the graph is built from: links whose both cards are published."""
        rows = self._named(
            """
            SELECT r.source_card_id::text AS source, r.target_card_id::text AS target, r.kind
              FROM knowledge_relations r
              JOIN knowledge_cards s ON s.id = r.source_card_id
               AND s.published_revision IS NOT NULL
              JOIN knowledge_cards t ON t.id = r.target_card_id
               AND t.published_revision IS NOT NULL
             WHERE r.account_id = %(account_id)s
               AND (r.source_card_id = ANY(%(ids)s::uuid[])
                    OR r.target_card_id = ANY(%(ids)s::uuid[]))
             ORDER BY 1, 2, 3
            """,
            {"account_id": account_id, "ids": list(card_ids)},
        )
        return [(row["source"], row["target"], row["kind"]) for row in rows]

    def readable_cards(
        self, account_id: str, audiences: Collection[str], card_ids: Collection[str]
    ) -> set[str]:
        rows = self._all(
            """
            SELECT c.id::text FROM knowledge_cards c
              JOIN knowledge_bases b ON b.id = c.base_id AND b.status = 'active'
             WHERE c.account_id = %s AND b.audience = ANY(%s) AND c.id = ANY(%s::uuid[])
               AND c.published_revision IS NOT NULL
            """,
            (account_id, sorted(audiences), sorted(card_ids)),
        )
        return {row["id"] for row in rows}

    # -- choosing a card to link to ----------------------------------------------------

    def card_types(self, account_id: str, card_ids: Collection[str]) -> dict[str, str | None]:
        """The type of each card that was ever published, by its present text."""
        rows = self._all(
            """
            SELECT c.id::text, r.type_id::text FROM knowledge_cards c
              JOIN knowledge_card_revisions r ON r.card_id = c.id
               AND r.revision = COALESCE(c.published_revision, c.last_revision)
             WHERE c.account_id = %s AND c.id = ANY(%s::uuid[])
            """,
            (account_id, sorted(card_ids)),
        )
        return {row["id"]: row["type_id"] for row in rows}

    def link_targets(
        self,
        account_id: str,
        audiences: Collection[str],
        *,
        base_id: str,
        type_ids: Collection[str],
        text: str,
        limit: int,
    ) -> list[Row]:
        """Published cards by a part of the title, those of the named base first."""
        return self._named(
            """
            SELECT c.id::text AS card_id, c.base_id::text, b.name AS base_name, b.audience,
                   r.content_jsonb ->> 'title' AS title, COALESCE(t.name, '') AS entity_type
              FROM knowledge_cards c
              JOIN knowledge_bases b ON b.id = c.base_id AND b.status = 'active'
              JOIN knowledge_card_revisions r
                ON r.card_id = c.id AND r.revision = c.published_revision
              LEFT JOIN knowledge_types t ON t.id = r.type_id
             WHERE c.account_id = %(account_id)s AND b.audience = ANY(%(audiences)s)
               AND (%(type_ids)s::uuid[] = '{}' OR r.type_id = ANY(%(type_ids)s::uuid[]))
               AND strpos(lower(r.content_jsonb ->> 'title'), lower(%(text)s)) > 0
             ORDER BY c.base_id <> %(base_id)s::uuid,
                      NOT starts_with(lower(r.content_jsonb ->> 'title'), lower(%(text)s)),
                      lower(r.content_jsonb ->> 'title'), c.id
             LIMIT %(limit)s
            """,
            {
                "account_id": account_id,
                "audiences": sorted(audiences),
                "type_ids": sorted(type_ids),
                "text": text,
                "base_id": base_id,
                "limit": limit,
            },
        )


__all__ = ["RelationStorage"]
