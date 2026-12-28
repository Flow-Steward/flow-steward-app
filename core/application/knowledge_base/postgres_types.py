"""The types of cards and the workflows cards are about, in PostgreSQL."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from core.application.knowledge_base.postgres_catalog import as_json
from core.application.knowledge_base.postgres_search import SearchStorage
from core.application.knowledge_base.storage import Row

_TYPE_COLUMNS = "t.id::text, t.base_id::text, t.name, t.definition_jsonb, t.revision"


class TypeStorage(SearchStorage):
    def uses_labels(
        self,
        base_id: str,
        key: str,
        terms: Collection[str],
        *,
        type_ids: Collection[str] | None = None,
    ) -> bool:
        wanted = None if type_ids is None else sorted(type_ids)
        return (
            self._one(
                """
            SELECT 1 FROM (
                SELECT r.content_jsonb, r.type_id FROM knowledge_cards c
                  JOIN knowledge_card_revisions r ON r.card_id = c.id AND r.revision = c.published_revision
                 WHERE c.base_id = %s
                UNION ALL
                SELECT k.content_jsonb, k.type_id FROM knowledge_draft_cards k
                  JOIN knowledge_drafts d ON d.id = k.draft_id
                 WHERE d.base_id = %s AND d.status IN ('open', 'submitted', 'returned')
            ) AS current_cards
            WHERE (content_jsonb -> %s::text) ?| %s::text[]
              AND (%s::text[] IS NULL OR COALESCE(type_id::text, '') = ANY(%s::text[]))
            LIMIT 1
            """,
                (base_id, base_id, key, list(terms), wanted, wanted),
            )
            is not None
        )

    def lock_bases(self, account_id: str, base_ids: Collection[str]) -> None:
        self.cur.execute(
            "SELECT 1 FROM knowledge_bases WHERE account_id = %s AND id = ANY(%s::uuid[]) "
            "ORDER BY id FOR UPDATE",
            (account_id, sorted(base_ids)),
        )

    def type_in_taxonomy(self, account_id: str, type_id: str) -> bool:
        return (
            self._one(
                "SELECT 1 FROM knowledge_bases WHERE account_id = %s AND status = 'active' "
                "AND taxonomy_jsonb -> 'groups' @> %s::jsonb LIMIT 1",
                (account_id, as_json([{"type_ids": [type_id]}])),
            )
            is not None
        )

    def structures(self, account_id: str, audiences: Collection[str]) -> list[Row]:
        # One statement keeps counts and the vocabulary at the same revision. Do not
        # fetch full cards, draft content or the per-base detail view for this listing.
        return self._all(
            """
            SELECT b.id::text, b.name, b.read_only, b.taxonomy_jsonb, b.starting_categories,
                   ARRAY(SELECT to_jsonb(typed) FROM (
                       SELECT t.id::text, t.base_id::text, t.name, t.definition_jsonb, t.revision,
                              (SELECT count(*) FROM knowledge_card_revisions r
                                 JOIN knowledge_cards c ON c.id = r.card_id AND c.published_revision = r.revision
                                WHERE r.type_id = t.id) AS card_count
                         FROM knowledge_types t WHERE t.base_id = b.id ORDER BY lower(t.name)
                   ) typed) AS types,
                   ARRAY(SELECT DISTINCT term FROM knowledge_cards c
                           JOIN knowledge_card_revisions r ON r.card_id = c.id AND r.revision = c.published_revision
                          CROSS JOIN LATERAL jsonb_array_elements_text(r.content_jsonb -> 'categories') term
                          WHERE c.base_id = b.id AND (b.taxonomy_jsonb ->> 'categories_managed') IS DISTINCT FROM 'true'
                          ORDER BY term) AS paths,
                   ARRAY(SELECT DISTINCT term FROM knowledge_cards c
                           JOIN knowledge_card_revisions r ON r.card_id = c.id AND r.revision = c.published_revision
                          CROSS JOIN LATERAL jsonb_array_elements_text(r.content_jsonb -> 'tags') term
                          WHERE c.base_id = b.id AND (b.taxonomy_jsonb ->> 'tags_managed') IS DISTINCT FROM 'true'
                          ORDER BY term) AS tags
              FROM knowledge_bases b
             WHERE b.account_id = %s AND b.audience = ANY(%s) AND b.status = 'active'
             ORDER BY lower(b.name), b.id
            """,
            (account_id, sorted(audiences)),
        )

    def types(self, base_id: str) -> list[Row]:
        return self._all(
            f"""
            SELECT {_TYPE_COLUMNS}, (
                   SELECT count(*) FROM knowledge_card_revisions r
                     JOIN knowledge_cards c
                       ON c.id = r.card_id AND c.published_revision = r.revision
                    WHERE r.type_id = t.id) AS card_count
              FROM knowledge_types t WHERE t.base_id = %s ORDER BY lower(t.name)
            """,  # nosec B608
            (base_id,),
        )

    def readable_types(
        self, account_id: str, audiences: Collection[str], base_ids: Collection[str] | None
    ) -> list[Row]:
        named = None if base_ids is None else sorted(base_ids)
        return self._all(
            f"""
            SELECT {_TYPE_COLUMNS} FROM knowledge_types t
              JOIN knowledge_bases b ON b.id = t.base_id AND b.status = 'active'
             WHERE b.account_id = %s AND b.audience = ANY(%s)
               AND (%s::uuid[] IS NULL OR b.id = ANY(%s::uuid[]))
            """,  # nosec B608
            (account_id, sorted(audiences), named, named),
        )

    def insert_type(self, base_id: str, values: Mapping[str, Any]) -> str:
        row = self._one(
            "INSERT INTO knowledge_types (id, base_id, name, definition_jsonb, created_by, "
            "updated_by) VALUES (%s, %s, %s, %s::jsonb, %s, %s) RETURNING id::text",
            (
                values["id"],
                base_id,
                values["name"],
                as_json(values["definition"]),
                values["actor"],
                values["actor"],
            ),
        )
        assert row is not None
        return str(row["id"])

    def update_type(self, type_id: str, values: Mapping[str, Any]) -> None:
        self.cur.execute(
            "UPDATE knowledge_types SET name = %s, definition_jsonb = %s::jsonb, "
            "revision = revision + 1, updated_by = %s, updated_at = now() WHERE id = %s",
            (values["name"], as_json(values["definition"]), values["actor"], type_id),
        )

    def delete_type(self, type_id: str) -> None:
        self.cur.execute("DELETE FROM knowledge_types WHERE id = %s", (type_id,))

    def type_usage(self, type_id: str) -> int:
        row = self._one(
            """
            SELECT count(*) AS cards FROM (
                SELECT r.card_id FROM knowledge_card_revisions r
                  JOIN knowledge_cards c ON c.id = r.card_id
                   AND r.revision = COALESCE(c.published_revision, c.last_revision)
                 WHERE r.type_id = %s
                 UNION
                SELECT k.card_id FROM knowledge_draft_cards k WHERE k.type_id = %s) AS used
            """,
            (type_id, type_id),
        )
        assert row is not None
        return int(row["cards"])

    def field_usage(
        self, base_id: str, type_id: str, keys: Collection[str]
    ) -> tuple[dict[str, int], int]:
        """Reads every revision, also the values put aside when a card changed its type:
        an administrator asks for this once, when a field is taken out."""
        rows = self._named(
            """
            WITH held AS (
                SELECT r.card_id, r.fields_jsonb AS own, r.type_id,
                       r.revision = COALESCE(c.published_revision, c.last_revision) AS present
                  FROM knowledge_card_revisions r JOIN knowledge_cards c ON c.id = r.card_id
                 WHERE r.base_id = %(base_id)s
                 UNION ALL
                SELECT k.card_id, k.fields_jsonb, k.type_id, true
                  FROM knowledge_draft_cards k JOIN knowledge_drafts d ON d.id = k.draft_id
                 WHERE d.base_id = %(base_id)s
            ), uses AS (
                SELECT card_id, own AS fields, present FROM held
                 WHERE type_id = %(type_id)s::uuid
                 UNION ALL
                SELECT card_id, own -> '_hidden' -> %(type_id)s::text, false FROM held
                 WHERE own -> '_hidden' -> %(type_id)s::text IS NOT NULL
            )
            SELECT key.name, count(DISTINCT uses.card_id) FILTER (WHERE uses.present) AS cards
              FROM uses JOIN unnest(%(keys)s::text[]) AS key(name)
                ON jsonb_exists(uses.fields, key.name)
             GROUP BY GROUPING SETS ((key.name), ())
            """,
            {"base_id": base_id, "type_id": type_id, "keys": sorted(keys)},
        )
        counts = {row["name"]: int(row["cards"]) for row in rows}
        total = counts.pop(None, 0)
        return counts, total

    # -- workflows -----------------------------------------------------------------------

    def workflows(self, account_id: str, workflow_ids: Collection[str]) -> dict[str, str]:
        if not workflow_ids:
            return {}
        rows = self._all(
            "SELECT workflow_id, display_name FROM registry_workflows "
            "WHERE workflow_id = ANY(%s) AND deleted_at IS NULL "
            "AND (account_id = %s OR account_id IS NULL)",
            (sorted(workflow_ids), account_id),
        )
        return {row["workflow_id"]: row["display_name"] for row in rows}

    def cards_about_workflow(
        self, account_id: str, audiences: Collection[str], workflow_id: str
    ) -> list[str]:
        rows = self._all(
            """
            SELECT c.id::text AS card_id FROM knowledge_cards c
              JOIN knowledge_bases b ON b.id = c.base_id AND b.status = 'active'
              JOIN knowledge_card_revisions r
                ON r.card_id = c.id AND r.revision = c.published_revision
             WHERE c.account_id = %s AND b.audience = ANY(%s)
               AND jsonb_exists(r.content_jsonb -> 'workflows', %s)
             ORDER BY lower(r.content_jsonb ->> 'title'), c.id LIMIT 200
            """,
            (account_id, sorted(audiences), workflow_id),
        )
        return [row["card_id"] for row in rows]


__all__ = ["TypeStorage"]
