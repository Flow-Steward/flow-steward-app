"""Exact lists and the three search signals in PostgreSQL.

Every query here takes the account, the audiences the caller may read and active bases
only: access is part of the query, so a closed card never leaves the database.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Sequence

from core.application.knowledge_base.models import CATEGORY_SEPARATOR
from core.application.knowledge_base.narrowing import CardFilter, CardSort
from core.application.knowledge_base.postgres_narrowing import READABLE, narrow_sql, sort_key
from core.application.knowledge_base.postgres_words import WordStorage
from core.application.knowledge_base.storage import Row

_LIST_FROM = """
    FROM knowledge_cards c
    JOIN knowledge_card_revisions r ON r.card_id = c.id
     AND r.published_from <= %(seq)s
     AND (r.published_until IS NULL OR r.published_until > %(seq)s)
    LEFT JOIN users u ON u.id = c.owner_user_id
   WHERE c.base_id = %(base_id)s AND c.published_revision IS NOT NULL
     -- Withdrawn since, even if a corrected text was published again afterwards: a version
     -- ended and no other began in its place. That is so whoever withdrew the card, a person,
     -- a source that lost the record or a newer package of a publisher.
     AND NOT EXISTS (
         SELECT 1 FROM knowledge_card_revisions ended
          WHERE ended.card_id = c.id AND ended.published_until > %(seq)s
            AND NOT EXISTS (
                SELECT 1 FROM knowledge_card_revisions next
                 WHERE next.card_id = c.id AND next.published_from = ended.published_until))
"""


#: A version that waits in a draft stands in place of the published card.
_WITH_DRAFTS = """
    FROM (SELECT w.card_id AS id, w.card_key, w.base_revision AS revision,
                 COALESCE(k.published_revision, 0) AS published_revision,
                 -- A draft that names nobody leaves the card with whom it has.
                 COALESCE(w.owner_user_id, k.owner_user_id) AS owner_user_id,
                 w.content_jsonb, w.type_id, w.fields_jsonb, w.standard_jsonb,
                 w.updated_at AS published_at, w.draft_id,
                 CASE WHEN k.published_revision IS NULL THEN 'draft' ELSE 'changed' END AS state
            FROM knowledge_draft_cards w
            LEFT JOIN knowledge_cards k ON k.id = w.card_id
           WHERE w.draft_id = ANY(%(draft_ids)s::uuid[])
           UNION ALL
          SELECT k.id, k.card_key, p.revision, p.revision, k.owner_user_id, p.content_jsonb,
                 p.type_id, p.fields_jsonb, p.standard_jsonb, p.published_at, NULL, 'published'
            FROM knowledge_cards k
            JOIN knowledge_card_revisions p
              ON p.card_id = k.id AND p.revision = k.published_revision
           WHERE k.base_id = %(base_id)s
             AND NOT EXISTS (SELECT 1 FROM knowledge_draft_cards w
                              WHERE w.card_id = k.id AND w.draft_id = ANY(%(draft_ids)s::uuid[]))
         ) r
    CROSS JOIN LATERAL (SELECT r.id, r.owner_user_id) c
    LEFT JOIN users u ON u.id = c.owner_user_id
   WHERE r.state = ANY(%(states)s::text[])
"""
_PUBLISHED = """
    FROM knowledge_card_revisions r
    JOIN knowledge_cards c ON c.id = r.card_id AND c.published_revision = r.revision
     AND c.base_id = %s
"""
_BRANCH = f" {CATEGORY_SEPARATOR} "

#: So many passages are compared one by one, in a few hundredths of a second.
EXACT_PASSAGES = 4_000


def _vector(values: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(value)) for value in values) + "]"


def _with_total(rows: list[Row]) -> tuple[list[Row], int]:
    total = int(rows[0]["total"]) if rows else 0
    return [{"name": row["name"], "cards": int(row["cards"])} for row in rows], total


class SearchStorage(WordStorage):
    # -- exact lists -------------------------------------------------------------------

    def list_page(
        self,
        *,
        base_id: str,
        snapshot_seq: int,
        filters: CardFilter,
        sort: CardSort,
        after: tuple[str, str] | None,
        limit: int,
        offset: int = 0,
    ) -> tuple[list[Row], int]:
        condition, values = narrow_sql(filters)
        where = _LIST_FROM + condition
        params = {
            "base_id": base_id,
            "seq": snapshot_seq,
            "limit": limit,
            "offset": offset,
            **values,
        }
        total = self._named(f"SELECT count(*) AS total {where}", params)
        direction, compare = ("DESC", "<") if sort.descending else ("ASC", ">")
        key, key_type, values = sort_key(sort)
        params |= values
        if after is not None:
            where += f" AND ({key}, c.id) {compare} (%(after_key)s::{key_type}, %(after_id)s::uuid)"
            params |= {"after_key": after[0], "after_id": after[1]}
        rows = self._named(
            f"""
            SELECT c.id::text AS card_id, c.card_key, r.revision, r.content_jsonb,
                   r.type_id::text, r.fields_jsonb, r.standard_jsonb, r.published_at,
                   c.owner_user_id::text,
                   COALESCE(NULLIF(u.display_name, ''), u.username, '') AS owner_name,
                   ({key})::text AS sort_key
              {where} ORDER BY {key} {direction}, c.id {direction}
             LIMIT %(limit)s OFFSET %(offset)s
            """,  # nosec B608
            params,
        )
        return rows, int(total[0]["total"])

    def list_with_drafts(
        self,
        *,
        base_id: str,
        draft_ids: Collection[str],
        states: Collection[str],
        filters: CardFilter,
        sort: CardSort,
        limit: int,
        offset: int = 0,
    ) -> tuple[list[Row], int, int]:
        condition, values = narrow_sql(filters)
        where = _WITH_DRAFTS + condition
        params = {
            "base_id": base_id,
            "draft_ids": sorted(draft_ids),
            "states": sorted(states),
            "limit": limit,
            "offset": offset,
            **values,
        }
        [count] = self._named(
            f"SELECT count(*) AS total, count(r.draft_id) AS waiting {where}",
            params,
        )
        direction = "DESC" if sort.descending else "ASC"
        key, _key_type, values = sort_key(sort)
        rows = self._named(
            f"""
            SELECT r.id::text AS card_id, r.card_key, r.revision, r.published_revision,
                   r.content_jsonb, r.type_id::text, r.fields_jsonb, r.standard_jsonb,
                   r.published_at, r.draft_id::text, r.state, r.owner_user_id::text,
                   COALESCE(NULLIF(u.display_name, ''), u.username, '') AS owner_name
              {where} ORDER BY {key} {direction}, r.id {direction}, r.draft_id
             LIMIT %(limit)s OFFSET %(offset)s
            """,  # nosec B608
            params | values,
        )
        return rows, int(count["total"]), int(count["waiting"])

    def open_snapshot(
        self, *, base_id: str, snapshot_seq: int, actor: str, query_hash: str, minutes: int
    ) -> str:
        row = self._one(
            "INSERT INTO knowledge_list_snapshots (base_id, snapshot_seq, actor, query_hash, "
            "expires_at) VALUES (%s, %s, %s, %s, now() + make_interval(mins => %s)) "
            "RETURNING id::text",
            (base_id, snapshot_seq, actor, query_hash, minutes),
        )
        assert row is not None
        return str(row["id"])

    def use_snapshot(self, snapshot_id: str, *, minutes: int) -> Row | None:
        """An unexpired snapshot, kept for as long again."""
        return self._one(
            "UPDATE knowledge_list_snapshots SET expires_at = now() + make_interval(mins => %s) "
            "WHERE id = %s AND expires_at > now() "
            "RETURNING base_id::text, snapshot_seq, actor, query_hash",
            (minutes, snapshot_id),
        )

    def categories(self, base_id: str, *, limit: int) -> tuple[list[Row], int]:
        """The tree with the published cards of every branch, counted with what is below
        it, and how many branches there are. The upper ones come first."""
        return _with_total(
            self._all(
                f"""
                SELECT branch.name, count(DISTINCT r.card_id) AS cards, count(*) OVER () AS total
                  {_PUBLISHED}
                 CROSS JOIN LATERAL jsonb_array_elements_text(r.content_jsonb -> 'categories')
                       AS category(path)
                 CROSS JOIN LATERAL string_to_array(category.path, %s) AS parts
                 CROSS JOIN LATERAL (
                       SELECT array_to_string(parts[1:depth], %s) AS name, depth
                         FROM generate_series(1, cardinality(parts)) AS depth) AS branch
                 GROUP BY branch.name, branch.depth
                 ORDER BY branch.depth, cards DESC, branch.name LIMIT %s
                """,  # nosec B608
                (base_id, _BRANCH, _BRANCH, limit),
            )
        )

    def tags(self, base_id: str, text: str, *, limit: int) -> tuple[list[Row], int]:
        """The tags of the published cards that have the text in them, most used first, and
        how many there are."""
        return _with_total(
            self._all(
                f"""
                SELECT tag.name, count(*) AS cards, count(*) OVER () AS total
                  {_PUBLISHED}
                 CROSS JOIN LATERAL jsonb_array_elements_text(r.content_jsonb -> 'tags')
                       AS tag(name)
                 WHERE strpos(lower(tag.name), lower(%s)) > 0
                 GROUP BY tag.name ORDER BY cards DESC, tag.name LIMIT %s
                """,  # nosec B608
                (base_id, text, limit),
            )
        )

    def withdrawn(self, base_id: str) -> list[Row]:
        return self._all(
            """
            SELECT c.id::text, c.card_key, c.last_revision,
                   r.content_jsonb ->> 'title' AS title
              FROM knowledge_cards c
              LEFT JOIN knowledge_card_revisions r
                ON r.card_id = c.id AND r.revision = c.last_revision
             WHERE c.base_id = %s AND c.published_revision IS NULL AND c.deleted_at IS NULL
             ORDER BY lower(r.content_jsonb ->> 'title'), c.id LIMIT 500
            """,
            (base_id,),
        )

    # -- search ------------------------------------------------------------------------

    def search_vectors(
        self,
        *,
        account_id: str,
        audiences: Collection[str],
        base_ids: Collection[str] | None,
        vector: Sequence[float],
        min_similarity: float,
        narrow: CardFilter,
        limit: int,
    ) -> list[Row]:
        """The nearest passage of each card, nearest first."""
        # The index is approximate and its rows are filtered by access afterwards. With
        # an iterative scan it goes on until enough permitted rows are found. When few
        # passages are left, each of them is compared instead: the index would give up
        # before it reached them.
        condition, values = narrow_sql(narrow)
        where = {**self._scope(account_id, audiences, base_ids), **values}
        few = self._named(
            f"""
            SELECT count(*) <= {EXACT_PASSAGES} AS few FROM (
                SELECT 1 FROM knowledge_passages p {READABLE}
                 WHERE p.embedding IS NOT NULL {condition} LIMIT {EXACT_PASSAGES} + 1) AS left_over
            """,  # nosec B608
            where,
        )[0]["few"]
        distance = "p.embedding OPERATOR(public.<=>) %(vector)s::public.vector"
        order = f"({distance}) + 0" if few else distance
        self.cur.execute("SELECT set_config('hnsw.iterative_scan', 'strict_order', true)")
        rows = self._named(
            f"""
            SELECT p.card_id::text, p.ordinal,
                   1 - ({distance}) AS similarity
              FROM knowledge_passages p {READABLE}
             WHERE p.embedding IS NOT NULL {condition}
             ORDER BY {order}
             LIMIT %(passages)s
            """,  # nosec B608
            {**where, "vector": _vector(vector), "passages": limit * 4},
        )
        best: dict[str, Row] = {}
        for row in rows:
            if row["similarity"] >= min_similarity:
                best.setdefault(row["card_id"], row)
        return list(best.values())[:limit]

    def card_vector(self, card_id: str) -> list[float] | None:
        row = self._one(
            "SELECT public.avg(embedding)::text AS vector FROM knowledge_passages "
            "WHERE card_id = %s AND embedding IS NOT NULL",
            (card_id,),
        )
        return json.loads(row["vector"]) if row and row["vector"] else None

    def index_state(
        self,
        account_id: str,
        audiences: Collection[str],
        base_ids: Collection[str] | None,
    ) -> Row:
        """How much published text still waits for its vector, and whether it failed."""
        return self._named(
            f"""
            SELECT count(*) AS waiting, COALESCE(max(p.embedding_attempts), 0) AS attempts
              FROM knowledge_passages p {READABLE} WHERE p.embedding IS NULL
            """,  # nosec B608
            self._scope(account_id, audiences, base_ids),
        )[0]

    def is_waiting(
        self, account_id: str, audiences: Collection[str], base_ids: Collection[str]
    ) -> bool:
        return bool(
            self._named(
                f"SELECT 1 FROM knowledge_passages p {READABLE} "  # nosec B608
                "WHERE p.embedding IS NULL LIMIT 1",
                self._scope(account_id, audiences, base_ids),
            )
        )

    # -- background indexing -----------------------------------------------------------

    def accounts_to_index(self) -> list[str]:
        rows = self._all(
            """
            SELECT DISTINCT b.account_id::text FROM knowledge_passages p
              JOIN knowledge_bases b ON b.id = p.base_id AND b.status = 'active'
             WHERE p.embedding IS NULL AND p.embedding_retry_at <= now()
            """,
            (),
        )
        return [row["account_id"] for row in rows]

    def claim_passages(self, account_id: str, *, limit: int, seconds: int) -> list[Row]:
        return self._all(
            """
            WITH picked AS (
                SELECT p.card_id, p.ordinal FROM knowledge_passages p
                  JOIN knowledge_bases b ON b.id = p.base_id AND b.status = 'active'
                 WHERE p.embedding IS NULL AND p.embedding_retry_at <= now()
                   AND b.account_id = %s
                 ORDER BY p.embedding_retry_at LIMIT %s
                   FOR UPDATE OF p SKIP LOCKED
            )
            UPDATE knowledge_passages p
               SET embedding_retry_at = now() + make_interval(secs => %s)
              FROM picked, knowledge_card_revisions r
             WHERE p.card_id = picked.card_id AND p.ordinal = picked.ordinal
               AND r.card_id = p.card_id AND r.revision = p.revision
            RETURNING p.card_id::text, p.ordinal, p.heading, p.body, p.embedding_input_hash,
                      r.content_jsonb ->> 'title' AS title
            """,
            (account_id, limit, seconds),
        )

    def store_vectors(self, vectors: Sequence[tuple[str, int, str, Sequence[float]]]) -> int:
        """Store what was computed. A passage that is being published again right now is left
        out: waiting for it while holding others could stop that publication."""
        stored = 0
        for card_id, ordinal, input_hash, vector in vectors:
            self.cur.execute(
                "UPDATE knowledge_passages SET embedding = %s::public.vector, "
                "embedding_attempts = 0 WHERE (card_id, ordinal) = ("
                "SELECT card_id, ordinal FROM knowledge_passages WHERE card_id = %s "
                "AND ordinal = %s AND embedding_input_hash = %s FOR UPDATE SKIP LOCKED)",
                (_vector(vector), card_id, ordinal, input_hash),
            )
            stored += int(self.cur.rowcount)
        return stored

    def postpone_passages(self, passages: Sequence[Row], *, max_seconds: int) -> None:
        """Try later, each time after twice as long."""
        for passage in passages:
            self.cur.execute(
                """
                UPDATE knowledge_passages
                   SET embedding_attempts = embedding_attempts + 1,
                       embedding_retry_at = now() + make_interval(
                           secs => LEAST(%s, 30 * power(2, LEAST(embedding_attempts, 10))))
                 WHERE (card_id, ordinal) = (
                       SELECT card_id, ordinal FROM knowledge_passages
                        WHERE card_id = %s AND ordinal = %s AND embedding IS NULL
                          FOR UPDATE SKIP LOCKED)
                """,
                (max_seconds, passage["card_id"], passage["ordinal"]),
            )

    # -- reading -----------------------------------------------------------------------

    def published_cards(
        self,
        account_id: str,
        audiences: Collection[str],
        card_ids: Collection[str],
        narrow: CardFilter | None = None,
    ) -> dict[str, Row]:
        """The published revision of each card the caller may read; others are absent."""
        condition, values = narrow_sql(narrow)
        rows = self._named(
            f"""
            SELECT c.id::text AS card_id, c.card_key, c.base_id::text, b.name AS base_name,
                   b.audience, b.passage_chars, b.context_chars, c.owner_user_id::text,
                   COALESCE(NULLIF(u.display_name, ''), u.username, '') AS owner_name,
                   r.revision, r.content_jsonb, r.type_id::text, r.fields_jsonb,
                   r.standard_jsonb, r.published_at
              FROM knowledge_cards c
              JOIN knowledge_bases b ON b.id = c.base_id AND b.status = 'active'
              JOIN knowledge_card_revisions r
                ON r.card_id = c.id AND r.revision = c.published_revision
              LEFT JOIN users u ON u.id = c.owner_user_id
             WHERE c.account_id = %(account_id)s AND b.audience = ANY(%(audiences)s)
               AND c.id = ANY(%(card_ids)s::uuid[]) {condition}
            """,  # nosec B608
            {
                **self._scope(account_id, audiences, None),
                **values,
                "card_ids": sorted(card_ids),
            },
        )
        return {str(row["card_id"]): row for row in rows}

    def record_unanswered(self, account_id: str, question_hash: str, question: str) -> None:
        self.cur.execute(
            """
            INSERT INTO knowledge_unanswered (account_id, question_hash, question)
            VALUES (%s, %s, %s)
            ON CONFLICT (account_id, question_hash) DO UPDATE
               SET times = knowledge_unanswered.times + 1, last_asked_at = now()
            """,
            (account_id, question_hash, question),
        )

    def queue_counts(
        self, account_id: str, actor: str, audiences: Collection[str], *, days: int
    ) -> dict[str, int]:
        # Mirror drafts.review_queue, one row per reported card and each waiting link set.
        row = self._one(
            """
            SELECT (SELECT count(*) FROM knowledge_drafts d
                    JOIN knowledge_bases b ON b.id = d.base_id AND b.status = 'active'
                    WHERE d.account_id = %s AND b.audience = ANY(%s)
                      AND (d.status = 'submitted' OR (d.status = 'open' AND
                         (d.arrived_via = 'workflow' OR (d.arrived_via = 'mcp' AND d.author = %s)))))
                 + (SELECT count(DISTINCT p.card_id) FROM knowledge_card_reports p
                    JOIN knowledge_cards c ON c.id = p.card_id
                    JOIN knowledge_bases b ON b.id = c.base_id AND b.status = 'active'
                    WHERE c.account_id = %s AND c.deleted_at IS NULL AND p.resolved_at IS NULL)
                 + (SELECT count(*) FROM knowledge_computed_sets s
                    JOIN knowledge_bases b ON b.id = s.base_id AND b.deleted_at IS NULL
                    JOIN knowledge_bases t ON t.id = s.to_base_id AND t.deleted_at IS NULL
                    WHERE s.account_id = %s AND s.status = 'waiting') AS review,
                   (SELECT count(*) FROM knowledge_unanswered
                    WHERE account_id = %s AND last_asked_at > now() - make_interval(days => %s)) AS unanswered
            """,
            (account_id, sorted(audiences), actor, account_id, account_id, account_id, days),
        )
        assert row is not None
        return {"review": int(row["review"]), "unanswered": int(row["unanswered"])}

    def unanswered(
        self, account_id: str, *, days: int, page: int, per_page: int, search: str, frequency: str
    ) -> tuple[list[Row], int]:
        # A total is needed even after dismissing the last question on a page.
        rows = self._all(
            """
            WITH matching AS (
                SELECT question_hash AS id, question, times, last_asked_at
                  FROM knowledge_unanswered
                 WHERE account_id = %s AND last_asked_at > now() - make_interval(days => %s)
                   AND strpos(lower(question), lower(%s)) > 0
                   AND (%s = '' OR (%s = 'once' AND times = 1) OR (%s = 'repeated' AND times > 1))
            )
            SELECT totals.total, items.*
              FROM (SELECT count(*) AS total FROM matching) totals
              LEFT JOIN (
                  SELECT * FROM matching
                   ORDER BY times DESC, last_asked_at DESC, id LIMIT %s OFFSET %s
              ) items ON true
             ORDER BY items.times DESC, items.last_asked_at DESC, items.id
            """,
            (
                account_id,
                days,
                search,
                frequency,
                frequency,
                frequency,
                per_page,
                (page - 1) * per_page,
            ),
        )
        return [
            {k: v for k, v in row.items() if k != "total"} for row in rows if row["id"] is not None
        ], int(rows[0]["total"])

    def forget_unanswered(self, account_id: str, question_ids: Sequence[str]) -> int:
        self.cur.execute(
            "DELETE FROM knowledge_unanswered WHERE account_id = %s AND question_hash = ANY(%s)",
            (account_id, list(question_ids)),
        )
        return int(self.cur.rowcount)

    # -- reports -----------------------------------------------------------------------

    def insert_report(self, card_id: str, revision: int, message: str, reporter: str) -> None:
        self.cur.execute(
            "INSERT INTO knowledge_card_reports (card_id, revision, message, reported_by) "
            "VALUES (%s, %s, %s, %s)",
            (card_id, revision, message, reporter),
        )

    def open_reports(self, account_id: str) -> list[Row]:
        return self._all(
            """
            SELECT p.id::text, p.card_id::text, p.revision, p.message, p.reported_by,
                   p.created_at, c.base_id::text, b.name AS base_name,
                   (SELECT r.content_jsonb ->> 'title' FROM knowledge_card_revisions r
                     WHERE r.card_id = c.id AND r.revision = c.last_revision) AS title
              FROM knowledge_card_reports p
              JOIN knowledge_cards c ON c.id = p.card_id
              JOIN knowledge_bases b ON b.id = c.base_id AND b.status = 'active'
             WHERE c.account_id = %s AND c.deleted_at IS NULL AND p.resolved_at IS NULL
             ORDER BY p.created_at LIMIT 200
            """,
            (account_id,),
        )

    def resolve_reports(self, card_id: str, report_ids: Collection[str], actor: str) -> int:
        self.cur.execute(
            "UPDATE knowledge_card_reports SET resolved_at = now(), resolved_by = %s "
            "WHERE card_id = %s AND id = ANY(%s::uuid[]) AND resolved_at IS NULL",
            (actor, card_id, sorted(report_ids)),
        )
        return int(self.cur.rowcount)


__all__ = ["SearchStorage"]
