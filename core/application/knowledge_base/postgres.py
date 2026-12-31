"""Drafts, journals and search passages in PostgreSQL, and the session that opens them."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from core.application.knowledge_base.postgres_catalog import as_json, in_chunks
from core.application.knowledge_base.postgres_sites import SiteStorage
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.errors import ServiceUnavailableError

_DRAFT_COLUMNS = """
    d.id::text, d.base_id::text, d.account_id::text, d.status, d.revision, d.author,
    d.arrived_via, d.comment, d.idempotency_key, d.proposals_jsonb, d.sync_jsonb, d.created_at,
    d.updated_at
"""
_DRAFT_CHANGES = frozenset(
    {
        "status",
        "revision",
        "comment",
        "arrived_via",
        "idempotency_key",
        "proposals_jsonb",
        "sync_jsonb",
    }
)
_DRAFT_CARD_COLUMNS = """
    draft_id::text, card_id::text, card_key, base_revision, owner_user_id::text,
    content_jsonb, type_id::text, fields_jsonb, standard_jsonb, content_hash, updated_at
"""


class PostgresKnowledgeStorage(SiteStorage):
    # -- drafts ------------------------------------------------------------------------

    def insert_draft(self, values: Mapping[str, Any]) -> str:
        row = self._one(
            """
            INSERT INTO knowledge_drafts (
                base_id, account_id, author, arrived_via, idempotency_key, proposals_jsonb
            ) VALUES (%s, %s, %s, %s, %s, %s::jsonb) RETURNING id::text
            """,
            (
                values["base_id"],
                values["account_id"],
                values["author"],
                values["arrived_via"],
                values["idempotency_key"],
                json.dumps(values["proposals_jsonb"]),
            ),
        )
        assert row is not None
        return str(row["id"])

    def draft(self, base_id: str, draft_id: str, *, lock: bool = False) -> Row | None:
        return self._one(
            f"SELECT {_DRAFT_COLUMNS} FROM knowledge_drafts d WHERE d.id = %s AND d.base_id = %s"  # nosec B608
            + (" FOR UPDATE" if lock else ""),
            (draft_id, base_id),
        )

    def draft_by_key(self, base_id: str, author: str, key: str) -> Row | None:
        # Two requests with one key wait for each other, so the second finds the draft.
        self.cur.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (f"knowledge-draft:{base_id}:{author}:{key}",),
        )
        return self._one(
            f"SELECT {_DRAFT_COLUMNS} FROM knowledge_drafts d "  # nosec B608
            "WHERE d.base_id = %s AND d.author = %s AND d.idempotency_key = %s",
            (base_id, author, key),
        )

    def drafts(
        self,
        account_id: str,
        *,
        statuses: Collection[str],
        base_id: str | None = None,
        author: str | None = None,
    ) -> list[Row]:
        return self._all(
            f"""
            SELECT {_DRAFT_COLUMNS}, b.name AS base_name, b.audience, b.workflow_only,
                   d.arrived_via = 'import' AND EXISTS (
                       SELECT 1 FROM knowledge_draft_cards r
                        WHERE r.draft_id = d.id AND r.standard_jsonb -> 'manifest' IS NOT NULL)
                       AS has_manifest,
                   COALESCE(jsonb_array_length(f.problems_jsonb), 0) AS problem_count,
                   -- Cards in it that were published after the date of its file.
                   f.newer_jsonb <> '[]'::jsonb AND EXISTS (
                       SELECT 1 FROM knowledge_draft_cards r
                        WHERE r.draft_id = d.id
                          AND jsonb_exists(f.newer_jsonb, r.card_id::text)) AS has_older,
                   (SELECT count(*) FROM knowledge_draft_cards r WHERE r.draft_id = d.id)
                       AS card_count,
                   (SELECT r.content_jsonb ->> 'title' FROM knowledge_draft_cards r
                     WHERE r.draft_id = d.id ORDER BY r.updated_at, r.card_id LIMIT 1)
                       AS first_title
              FROM knowledge_drafts d
              JOIN knowledge_bases b ON b.id = d.base_id AND b.status = 'active'
              LEFT JOIN knowledge_batches f ON f.draft_id = d.id
             WHERE d.account_id = %s AND d.status = ANY(%s)
               AND (%s::uuid IS NULL OR d.base_id = %s::uuid)
               AND (%s::text IS NULL OR d.author = %s)
             ORDER BY d.updated_at DESC, d.id
             LIMIT 500
            """,  # nosec B608
            (account_id, sorted(statuses), base_id, base_id, author, author),
        )

    def update_draft(self, draft_id: str, values: Mapping[str, Any]) -> None:
        names = sorted(values)
        if not set(names) <= _DRAFT_CHANGES:
            raise ValueError("unknown knowledge draft field")
        assignments = ", ".join(f"{name} = %s" for name in names)
        self.cur.execute(
            f"UPDATE knowledge_drafts SET {assignments}, updated_at = now() WHERE id = %s",  # nosec B608
            (
                *(
                    as_json(values[name]) if name.endswith("_jsonb") else values[name]
                    for name in names
                ),
                draft_id,
            ),
        )

    def draft_cards(self, draft_id: str) -> list[Row]:
        return self._all(
            f"SELECT {_DRAFT_CARD_COLUMNS} FROM knowledge_draft_cards "  # nosec B608
            "WHERE draft_id = %s ORDER BY card_key",
            (draft_id,),
        )

    def drafted_keys(self, draft_ids: Collection[str], keys: Collection[str]) -> list[Row]:
        return self._all(
            "SELECT draft_id::text, card_key FROM knowledge_draft_cards "
            "WHERE draft_id = ANY(%s::uuid[]) AND card_key = ANY(%s::text[])",
            (sorted(draft_ids), sorted(keys)),
        )

    def upsert_draft_card(self, draft_id: str, values: Mapping[str, Any]) -> None:
        self.upsert_draft_cards(draft_id, [values])

    def upsert_draft_cards(self, draft_id: str, rows: Sequence[Mapping[str, Any]]) -> None:
        self._in_chunks(
            """
            INSERT INTO knowledge_draft_cards (
                draft_id, card_id, card_key, base_revision, owner_user_id, content_jsonb,
                type_id, fields_jsonb, standard_jsonb, content_hash
            )
            SELECT %(draft_id)s, r.card_id, r.card_key, r.base_revision, r.owner_user_id,
                   r.content_jsonb, r.type_id, r.fields_jsonb, r.standard_jsonb, r.content_hash
              FROM jsonb_to_recordset(%(rows)s::jsonb) AS r (
                   card_id uuid, card_key text, base_revision integer, owner_user_id uuid,
                   content_jsonb jsonb, type_id uuid, fields_jsonb jsonb, standard_jsonb jsonb,
                   content_hash text)
            ON CONFLICT (draft_id, card_id) DO UPDATE
               SET base_revision = EXCLUDED.base_revision,
                   owner_user_id = EXCLUDED.owner_user_id,
                   content_jsonb = EXCLUDED.content_jsonb,
                   type_id = EXCLUDED.type_id,
                   fields_jsonb = EXCLUDED.fields_jsonb,
                   standard_jsonb = EXCLUDED.standard_jsonb,
                   content_hash = EXCLUDED.content_hash,
                   updated_at = now()
            """,
            rows,
            draft_id=draft_id,
        )

    def delete_draft_cards(self, draft_id: str, card_ids: Collection[str] | None = None) -> int:
        self.cur.execute(
            "DELETE FROM knowledge_draft_cards WHERE draft_id = %s "
            "AND (%s OR card_id = ANY(%s::uuid[]))",
            (draft_id, card_ids is None, sorted(card_ids or ())),
        )
        return int(self.cur.rowcount)

    def delete_card_from_drafts(self, card_id: str) -> None:
        self.cur.execute("DELETE FROM knowledge_draft_cards WHERE card_id = %s", (card_id,))
        # A line of a file that could not be read keeps its title too.
        self.cur.execute(
            """
            UPDATE knowledge_batches b
               SET problems_jsonb = COALESCE((
                   SELECT jsonb_agg(line.item ORDER BY line.place)
                     FROM jsonb_array_elements(b.problems_jsonb)
                          WITH ORDINALITY AS line(item, place)
                    WHERE line.item ->> 'card_id' IS DISTINCT FROM %s), '[]'::jsonb)
             WHERE b.problems_jsonb @> jsonb_build_array(jsonb_build_object('card_id', %s::text))
            """,
            (card_id, card_id),
        )

    # -- journals ----------------------------------------------------------------------

    def insert_publication(self, values: Mapping[str, Any]) -> None:
        self.cur.execute(
            """
            INSERT INTO knowledge_publications (
                base_id, snapshot_seq, kind, draft_id, draft_revision, result_jsonb, actor
            ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)
            """,
            (
                values["base_id"],
                values["snapshot_seq"],
                values["kind"],
                values.get("draft_id"),
                values.get("draft_revision"),
                as_json(values["result"]),
                values["actor"],
            ),
        )

    def publication_of_draft(self, draft_id: str) -> Row | None:
        return self._one(
            "SELECT base_id::text, snapshot_seq, draft_id::text, draft_revision, result_jsonb "
            "FROM knowledge_publications WHERE draft_id = %s",
            (draft_id,),
        )

    def record_erasure(
        self,
        account_id: str,
        base_id: str,
        actor: str,
        *,
        card_id: str | None = None,
        file_id: str | None = None,
    ) -> None:
        self.cur.execute(
            "INSERT INTO knowledge_erasures (base_id, card_id, file_id, account_id, erased_by) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (base_id, card_id, file_id, account_id, actor),
        )

    def audit(
        self,
        *,
        account_id: str,
        command: str,
        actor: tuple[str, str],
        target: Mapping[str, Any],
        payload: Mapping[str, Any],
    ) -> None:
        """One `command_audit_log` row: identifiers and outcomes, never card content."""
        self.cur.execute(
            """
            INSERT INTO command_audit_log (
                command_id, command_type, account_id, actor_type, actor_id,
                target_jsonb, payload_jsonb, status
            ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, 'executed')
            """,
            (
                f"knowledge:{uuid.uuid4()}",
                f"knowledge.{command}",
                account_id,
                *actor,
                as_json(dict(target)),
                as_json(dict(payload)),
            ),
        )

    # -- passages ----------------------------------------------------------------------

    def replace_passages(
        self, *, base_id: str, language: str, cards: Sequence[tuple[str, int, Sequence[Row]]]
    ) -> None:
        """Store the published text of (card, revision, passages) for search. A passage whose
        text did not change keeps its vector, so editing a price does not send the whole card
        for embedding again."""
        for chunk in in_chunks(cards):
            ids = [card_id for card_id, _revision, _passages in chunk]
            rows = [
                {**passage, "card_id": card_id, "revision": revision, "ordinal": ordinal}
                for card_id, revision, passages in chunk
                for ordinal, passage in enumerate(passages)
            ]
            hashes = sorted({row["embedding_input_hash"] for row in rows})
            kept = {
                (row["card_id"], row["embedding_input_hash"]): row["embedding"]
                for row in self._all(
                    "SELECT card_id::text, embedding_input_hash, embedding::text "
                    "FROM knowledge_passages WHERE card_id = ANY(%s::uuid[]) "
                    "AND embedding_input_hash = ANY(%s) AND embedding IS NOT NULL",
                    (ids, hashes),
                )
            }
            for row in rows:
                row["embedding"] = kept.get((row["card_id"], row["embedding_input_hash"]))
            self.cur.execute(
                "DELETE FROM knowledge_passages WHERE card_id = ANY(%s::uuid[])", (ids,)
            )
            self._in_chunks(
                """
                INSERT INTO knowledge_passages (
                    card_id, revision, ordinal, base_id, heading, body, words_language,
                    words_plain, embedding_input_hash, embedding
                )
                SELECT r.card_id, r.revision, r.ordinal, %(base_id)s, r.heading, r.body,
                       to_tsvector(%(language)s::regconfig, r.search_text),
                       to_tsvector('simple', public.unaccent(r.search_text)),
                       r.embedding_input_hash, r.embedding::public.vector
                  FROM jsonb_to_recordset(%(rows)s::jsonb) AS r (
                       card_id uuid, revision integer, ordinal integer, heading text, body text,
                       search_text text, embedding_input_hash text, embedding text)
                """,
                rows,
                base_id=base_id,
                language=language,
            )
            self.add_words(base_id, ids)

    def delete_passages(self, card_ids: Collection[str]) -> None:
        self.cur.execute(
            "DELETE FROM knowledge_passages WHERE card_id = ANY(%s::uuid[])", (sorted(card_ids),)
        )


def postgres_session(get_logger: Callable[[], Any]) -> StorageSession:
    """Storage for one transaction: committed on success, rolled back on any error."""

    @contextmanager
    def session() -> Iterator[KnowledgeStorage]:
        bl = get_logger()
        if not bl:
            raise ServiceUnavailableError("Database is not configured")
        with storage_within(bl) as storage:
            yield storage

    return session


@contextmanager
def storage_within(connection: Any) -> Iterator[KnowledgeStorage]:
    """Storage inside the transaction ``connection`` is in, or in one of its own."""
    from core.infrastructure.db import psycopg_runtime
    from core.infrastructure.db.db_pool import transaction_connection

    with (
        transaction_connection(connection) as conn,
        conn.cursor(cursor_factory=psycopg_runtime.extras.RealDictCursor) as cur,
    ):
        # Compiling these short queries takes longer than running them, and on today's
        # disks an index is worth more than PostgreSQL assumes by default.
        cur.execute("SET LOCAL jit = off")
        cur.execute("SET LOCAL random_page_cost = 1.1")
        yield PostgresKnowledgeStorage(cur)


__all__ = ["PostgresKnowledgeStorage", "postgres_session", "storage_within"]
