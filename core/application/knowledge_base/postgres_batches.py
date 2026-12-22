"""What a draft knows about its file of prepared cards, and one-time upload links."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from core.application.knowledge_base.postgres_catalog import as_json
from core.application.knowledge_base.postgres_computed import ComputedStorage
from core.application.knowledge_base.storage import Row


class BatchStorage(ComputedStorage):
    def batch(self, draft_id: str) -> Row | None:
        return self._one(
            "SELECT last_line, unchanged, exported_on, problems_jsonb, missing_jsonb, "
            "newer_jsonb FROM knowledge_batches WHERE draft_id = %s",
            (draft_id,),
        )

    def put_batch(self, draft_id: str, values: Mapping[str, Any]) -> None:
        self.cur.execute(
            """
            INSERT INTO knowledge_batches (
                draft_id, last_line, unchanged, exported_on, problems_jsonb, missing_jsonb,
                newer_jsonb
            ) VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb)
            ON CONFLICT (draft_id) DO UPDATE
               SET last_line = EXCLUDED.last_line, unchanged = EXCLUDED.unchanged,
                   exported_on = EXCLUDED.exported_on,
                   problems_jsonb = EXCLUDED.problems_jsonb,
                   missing_jsonb = EXCLUDED.missing_jsonb,
                   newer_jsonb = EXCLUDED.newer_jsonb, updated_at = now()
            """,
            (
                draft_id,
                values["last_line"],
                values["unchanged"],
                values["exported_on"],
                *(as_json(values[name]) for name in ("problems", "missing", "newer")),
            ),
        )

    def delete_batch(self, draft_id: str) -> None:
        self.cur.execute("DELETE FROM knowledge_batches WHERE draft_id = %s", (draft_id,))

    def key_values(self, base_id: str, type_id: str | None, keys: Collection[str]) -> list[Row]:
        """The published cards of a type with the values of the named fields."""
        return self._all(
            """
            SELECT c.id::text AS card_id, c.card_key,
                   (SELECT COALESCE(jsonb_object_agg(k, r.fields_jsonb -> k), '{}'::jsonb)
                      FROM unnest(%s::text[]) AS k) AS fields_jsonb
              FROM knowledge_cards c
              JOIN knowledge_card_revisions r
                ON r.card_id = c.id AND r.revision = c.published_revision
             WHERE c.base_id = %s AND r.type_id IS NOT DISTINCT FROM %s::uuid
             ORDER BY c.id
            """,
            (sorted(keys), base_id, type_id),
        )

    # -- upload links --------------------------------------------------------------------

    def insert_upload_link(self, token_hash: str, values: Mapping[str, Any], minutes: int) -> None:
        self.cur.execute("DELETE FROM knowledge_upload_links WHERE expires_at < now()")
        self.cur.execute(
            "INSERT INTO knowledge_upload_links (token_hash, base_id, user_id, purpose, "
            "caller_jsonb, options_jsonb, expires_at) VALUES "
            "(%s, %s, %s, %s, %s::jsonb, %s::jsonb, now() + %s * INTERVAL '1 minute')",
            (
                token_hash,
                values["base_id"],
                values["user_id"],
                values["purpose"],
                as_json(values["caller"]),
                as_json(values["options"]),
                minutes,
            ),
        )

    def use_upload_link(self, token_hash: str) -> Row | None:
        """What the link is for, while whoever asked for it may still sign in. It works once."""
        return self._one(
            """
            WITH used AS (
                DELETE FROM knowledge_upload_links WHERE token_hash = %s RETURNING *)
            SELECT used.base_id::text, used.purpose, used.caller_jsonb, used.options_jsonb
              FROM used JOIN users u ON u.id = used.user_id AND u.is_active
             WHERE used.expires_at > now()
            """,
            (token_hash,),
        )


__all__ = ["BatchStorage"]
