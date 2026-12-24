"""The records of other systems that cards were made from."""

from __future__ import annotations

from collections.abc import Collection, Sequence

from core.application.knowledge_base.postgres_files import FileStorage
from core.application.knowledge_base.storage import Row

_COLUMNS = """
    s.workflow_id, s.sync_set, s.record_key, s.source_hash, s.card_id::text, s.owned, s.gone_at
"""
#: Here a set stands as a record of its own: how new the source was when nothing in it had
#: changed, so that no draft says it. The names of sets have no space at their start, so this
#: is never one of them. Its time is in the place of the hash, and what names that state of the
#: source is in the place of the set.
_STATES = " as_of"


class SyncStorage(FileStorage):
    def sync_records(
        self, base_id: str, workflow_id: str, sync_set: str, keys: Collection[str] | None = None
    ) -> list[Row]:
        return self._all(
            f"""
            SELECT {_COLUMNS}, c.published_revision, c.last_revision
              FROM knowledge_sync_records s
              LEFT JOIN knowledge_cards c ON c.id = s.card_id
             WHERE s.base_id = %s AND s.workflow_id = %s AND s.sync_set = %s
               AND (%s OR s.record_key = ANY(%s))
            """,  # nosec B608
            (base_id, workflow_id, sync_set, keys is None, sorted(keys or ())),
        )

    def sync_records_of_cards(self, card_ids: Collection[str]) -> dict[str, Row]:
        rows = self._all(
            f"""
            SELECT {_COLUMNS}, w.display_name AS workflow_name
              FROM knowledge_sync_records s
              LEFT JOIN registry_workflows w
                     ON w.workflow_id = s.workflow_id AND w.deleted_at IS NULL
             WHERE s.card_id = ANY(%s::uuid[])
            """,  # nosec B608
            (sorted(card_ids),),
        )
        return {str(row["card_id"]): row for row in rows}

    def put_sync_records(
        self,
        base_id: str,
        workflow_id: str,
        sync_set: str,
        records: Sequence[tuple[str, str, str | None, bool, str | None]],
    ) -> None:
        if not records:
            return
        keys, hashes, cards, owned, sets = (list(column) for column in zip(*records, strict=True))
        # A card has one source: it leaves the one it had.
        self.cur.execute(
            "DELETE FROM knowledge_sync_records WHERE card_id = ANY(%s::uuid[])",
            ([card for card in cards if card],),
        )
        self.cur.execute(
            """
            INSERT INTO knowledge_sync_records (
                base_id, workflow_id, sync_set, record_key, source_hash, card_id, owned, rows_set
            )
            SELECT %s, %s, %s, r.key, r.hash, r.card, r.owned, r.rows_set
              FROM unnest(%s::text[], %s::text[], %s::uuid[], %s::boolean[], %s::text[])
                   AS r (key, hash, card, owned, rows_set)
            ON CONFLICT (base_id, workflow_id, sync_set, record_key) DO UPDATE
               SET source_hash = EXCLUDED.source_hash, card_id = EXCLUDED.card_id,
                   owned = EXCLUDED.owned, rows_set = EXCLUDED.rows_set, gone_at = NULL,
                   updated_at = now()
            """,
            (base_id, workflow_id, sync_set, keys, hashes, cards, owned, sets),
        )

    def sets_of_files(self, base_id: str, workflow_id: str, sync_set: str) -> dict[str, str]:
        rows = self._all(
            """
            SELECT s.record_key, s.rows_set FROM knowledge_sync_records s
             WHERE s.base_id = %s AND s.workflow_id = %s
               AND s.sync_set = %s AND s.rows_set <> s.sync_set
               AND EXISTS (
                   SELECT 1 FROM knowledge_sync_records r
                     JOIN knowledge_cards c ON c.id = r.card_id AND c.published_revision IS NOT NULL
                    WHERE r.base_id = s.base_id AND r.workflow_id = s.workflow_id
                      AND r.sync_set = s.rows_set)
            """,
            (base_id, workflow_id, sync_set),
        )
        return {row["record_key"]: row["rows_set"] for row in rows}

    def mark_sync_gone(self, card_ids: Collection[str]) -> None:
        self.cur.execute(
            "UPDATE knowledge_sync_records SET gone_at = now(), updated_at = now() "
            "WHERE card_id = ANY(%s::uuid[])",
            (sorted(card_ids),),
        )

    def keep_gone_card(self, card_id: str) -> None:
        self.cur.execute(
            "UPDATE knowledge_sync_records SET owned = false, gone_at = NULL, updated_at = now() "
            "WHERE card_id = %s AND gone_at IS NOT NULL",
            (card_id,),
        )

    def sync_drafts(self, base_id: str, workflow_id: str) -> list[Row]:
        return self._all(
            """
            SELECT id::text, status, revision, sync_jsonb FROM knowledge_drafts
             WHERE base_id = %s AND sync_jsonb ->> 'workflow_id' = %s
               AND status = ANY (ARRAY['open', 'submitted', 'returned'])
             ORDER BY created_at, id
            """,
            (base_id, workflow_id),
        )

    def newest_sync(self, base_id: str, workflow_id: str, sync_set: str) -> tuple[str, str]:
        rows = self._all(
            """
            SELECT as_of, version FROM (
                SELECT sync_jsonb ->> 'as_of' AS as_of,
                       coalesce(sync_jsonb ->> 'source_version', '') AS version
                  FROM knowledge_drafts
                 WHERE base_id = %s AND sync_jsonb ->> 'workflow_id' = %s
                   AND sync_jsonb ->> 'set' = %s
                UNION ALL
                SELECT source_hash, coalesce(rows_set, '') FROM knowledge_sync_records
                 WHERE base_id = %s AND workflow_id = %s AND sync_set = %s AND record_key = %s
            ) states
             WHERE as_of <> ''
             ORDER BY as_of DESC, version
             LIMIT 1
            """,
            (base_id, workflow_id, sync_set, base_id, workflow_id, _STATES, sync_set),
        )
        return (str(rows[0]["as_of"]), str(rows[0]["version"])) if rows else ("", "")

    def put_newest_sync(
        self, base_id: str, workflow_id: str, sync_set: str, as_of: str, version: str
    ) -> None:
        records = [(sync_set, as_of, None, True, version)]
        self.put_sync_records(base_id, workflow_id, _STATES, records)


__all__ = ["SyncStorage"]
