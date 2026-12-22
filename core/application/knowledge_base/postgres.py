"""Drafts, journals and search passages in PostgreSQL, and the session that opens them."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from core.application.knowledge_base.postgres_catalog import as_json
from core.application.knowledge_base.postgres_files import FileStorage
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.errors import ServiceUnavailableError

_DRAFT_COLUMNS = """
    d.id::text, d.base_id::text, d.account_id::text, d.status, d.revision, d.author,
    d.arrived_via, d.comment, d.idempotency_key, d.proposals_jsonb, d.created_at, d.updated_at
"""
_DRAFT_CHANGES = frozenset(
    {"status", "revision", "comment", "arrived_via", "idempotency_key", "proposals_jsonb"}
)
_DRAFT_CARD_COLUMNS = """
    draft_id::text, card_id::text, card_key, base_revision, owner_user_id::text,
    content_jsonb, type_id::text, fields_jsonb, standard_jsonb, content_hash, updated_at
"""


class PostgresKnowledgeStorage(FileStorage):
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
            SELECT {_DRAFT_COLUMNS}, b.name AS base_name, b.audience,
                   (SELECT count(*) FROM knowledge_draft_cards r WHERE r.draft_id = d.id)
                       AS card_count,
                   (SELECT r.content_jsonb ->> 'title' FROM knowledge_draft_cards r
                     WHERE r.draft_id = d.id ORDER BY r.updated_at, r.card_id LIMIT 1)
                       AS first_title
              FROM knowledge_drafts d
              JOIN knowledge_bases b ON b.id = d.base_id AND b.status = 'active'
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
                    json.dumps(values[name]) if name == "proposals_jsonb" else values[name]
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

    def upsert_draft_card(self, draft_id: str, values: Mapping[str, Any]) -> None:
        self.cur.execute(
            """
            INSERT INTO knowledge_draft_cards (
                draft_id, card_id, card_key, base_revision, owner_user_id, content_jsonb,
                type_id, fields_jsonb, standard_jsonb, content_hash
            ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s::jsonb, %s)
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
            (
                draft_id,
                values["card_id"],
                values["card_key"],
                values["base_revision"],
                values["owner_user_id"],
                as_json(values["content_jsonb"]),
                values["type_id"],
                as_json(values["fields_jsonb"]),
                as_json(values["standard_jsonb"]),
                values["content_hash"],
            ),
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
        self, account_id: str, base_id: str, card_id: str | None, actor: str
    ) -> None:
        self.cur.execute(
            "INSERT INTO knowledge_erasures (base_id, card_id, account_id, erased_by) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (base_id, card_id, account_id, actor),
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
        self, *, base_id: str, card_id: str, revision: int, language: str, passages: Sequence[Row]
    ) -> None:
        """Store the published text for search. A passage whose text did not change keeps
        its vector, so editing a price does not send the whole card for embedding again."""
        vectors = {
            row["embedding_input_hash"]: row["embedding"]
            for row in self._all(
                "SELECT embedding_input_hash, embedding::text FROM knowledge_passages "
                "WHERE card_id = %s AND embedding IS NOT NULL",
                (card_id,),
            )
        }
        self.delete_passages(card_id)
        for ordinal, passage in enumerate(passages):
            self.cur.execute(
                """
                INSERT INTO knowledge_passages (
                    card_id, revision, ordinal, base_id, heading, body, words_language,
                    words_plain, embedding_input_hash, embedding
                ) VALUES (%s, %s, %s, %s, %s, %s, to_tsvector(%s::regconfig, %s),
                          to_tsvector('simple', public.unaccent(%s)), %s, %s::public.vector)
                """,
                (
                    card_id,
                    revision,
                    ordinal,
                    base_id,
                    passage["heading"],
                    passage["body"],
                    language,
                    passage["search_text"],
                    passage["search_text"],
                    passage["embedding_input_hash"],
                    vectors.get(passage["embedding_input_hash"]),
                ),
            )

    def delete_passages(self, card_id: str) -> None:
        self.cur.execute("DELETE FROM knowledge_passages WHERE card_id = %s", (card_id,))


def postgres_session(get_logger: Callable[[], Any]) -> StorageSession:
    """Storage for one transaction: committed on success, rolled back on any error."""

    @contextmanager
    def session() -> Iterator[KnowledgeStorage]:
        bl = get_logger()
        if not bl:
            raise ServiceUnavailableError("Database is not configured")
        from core.infrastructure.db import psycopg_runtime
        from core.infrastructure.db.db_pool import transaction_connection

        with (
            transaction_connection(bl) as conn,
            conn.cursor(cursor_factory=psycopg_runtime.extras.RealDictCursor) as cur,
        ):
            yield PostgresKnowledgeStorage(cur)

    return session


__all__ = ["PostgresKnowledgeStorage", "postgres_session"]
