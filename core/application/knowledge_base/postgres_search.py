"""Exact lists and the three search signals in PostgreSQL.

Every query here takes the account, the audiences the caller may read and active bases
only: access is part of the query, so a closed card never leaves the database.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from core.application.knowledge_base.models import LANGUAGES
from core.application.knowledge_base.narrowing import CardFilter, CardSort, FieldFilter
from core.application.knowledge_base.postgres_catalog import CatalogStorage
from core.application.knowledge_base.storage import Row
from core.application.knowledge_base.words import is_stop_word

#: How alike a misspelt word and a word of the text must be.
WORD_SIMILARITY = 0.7

#: Sort keys as text, so that one comparison continues any list from any row.
_SORT_KEYS: dict[str, str] = {
    "title": "lower(r.content_jsonb ->> 'title')",
    "updated": "to_char(r.published_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US')",
    "review_by": "COALESCE(NULLIF(r.content_jsonb ->> 'review_by', ''), '9999-12-31')",
}
#: The value of one field. The key is a parameter: a definition never becomes SQL.
_VALUE = "(r.fields_jsonb ->> %({name}_key)s::text)"
#: The type is checked by the value itself, because PostgreSQL may compute this for a card
#: of another type before it applies the filter by type.
_NUMBER = (
    "(CASE WHEN jsonb_typeof(r.fields_jsonb -> %({name}_key)s::text) = 'number' "
    "THEN (r.fields_jsonb ->> %({name}_key)s::text)::numeric END)"
)


def _sort_key(sort: CardSort) -> tuple[str, str, dict[str, Any]]:
    """(expression, the type the last value is compared as, parameters). A card without
    the value comes last in both directions."""
    if not sort.field:
        return _SORT_KEYS[sort.name], "text", {}
    params = {"sort_key": sort.field}
    if sort.numeric:
        end = "-Infinity" if sort.descending else "Infinity"
        return f"COALESCE({_NUMBER.format(name='sort')}, '{end}'::numeric)", "numeric", params
    value = f"NULLIF({_VALUE.format(name='sort')}, '')"
    present, absent = ("1", "0") if sort.descending else ("0", "1")
    return f"COALESCE('{present}' || lower({value}), '{absent}')", "text", params


def _field_sql(item: FieldFilter, name: str) -> tuple[str, dict[str, Any]]:
    value, params = _VALUE.format(name=name), {f"{name}_key": item.key}
    if item.test == "contains":
        params[name] = item.value[0]
        return f" AND strpos(lower({value}), lower(%({name})s)) > 0", params
    if item.test == "is":
        params[name] = "true" if item.value[0] else "false"
        return f" AND {value} = %({name})s", params
    if item.test == "any_of":
        params[name] = list(item.value)
        held = f"r.fields_jsonb -> %({name}_key)s::text"
        # One choice is a string and several are a list; both are asked in the same way.
        return f" AND jsonb_exists_any({held}, %({name})s::text[])", params
    number = item.test == "numbers"
    left, cast = (_NUMBER.format(name=name), "numeric") if number else (value, "text")
    sql = ""
    for end, compare in zip(("from", "to"), (">=", "<="), strict=True):
        bound = item.value[0 if end == "from" else 1]
        if bound is not None:
            params[f"{name}_{end}"] = str(bound)
            sql += f" AND {left} {compare} %({name}_{end})s::{cast}"
    return sql, params


def _narrow(narrow: CardFilter | None) -> tuple[str, dict[str, Any]]:
    """Conditions on a card ``c`` and its revision ``r``."""
    if not narrow:
        return "", {}
    sql, params = "", {}
    if narrow.type_ids:
        sql += " AND r.type_id = ANY(%(type_ids)s::uuid[])"
        params["type_ids"] = list(narrow.type_ids)
    for name in ("category", "owner_user_id", "review_before", "text"):
        if value := getattr(narrow, name):
            sql += _LIST_FILTERS[name]
            params[name] = value
    if narrow.tags:
        sql += _LIST_FILTERS["tags"]
        params["tags"] = [tag.lower() for tag in narrow.tags]
    if narrow.card_ids is not None:
        sql += " AND c.id = ANY(%(linked_ids)s::uuid[])"
        params["linked_ids"] = list(narrow.card_ids)
    if narrow.standard_type:
        sql += " AND r.standard_jsonb ->> 'type' = %(standard_type)s"
        params["standard_type"] = narrow.standard_type
    if narrow.marked:
        same = "=" if narrow.marked == "only" else "IS DISTINCT FROM"
        sql += f" AND r.standard_jsonb ->> 'absent' {same} 'marked'"
    for index, item in enumerate(narrow.fields):
        condition, values = _field_sql(item, f"field{index}")
        sql += condition
        params |= values
    return sql, params


_LIST_FROM = """
    FROM knowledge_cards c
    JOIN knowledge_card_revisions r ON r.card_id = c.id
     AND r.published_from <= %(seq)s
     AND (r.published_until IS NULL OR r.published_until > %(seq)s)
    LEFT JOIN users u ON u.id = c.owner_user_id
   WHERE c.base_id = %(base_id)s AND c.published_revision IS NOT NULL
     -- Withdrawn since, even if a corrected text was published again afterwards.
     AND NOT EXISTS (
         SELECT 1 FROM knowledge_publications j
          WHERE j.base_id = c.base_id AND j.snapshot_seq > %(seq)s AND j.kind = 'unpublish'
            AND j.result_jsonb -> 'cards' @> jsonb_build_array(
                    jsonb_build_object('card_id', c.id::text)))
"""
_LIST_FILTERS: dict[str, str] = {
    "category": """ AND EXISTS (
        SELECT 1 FROM jsonb_array_elements_text(r.content_jsonb -> 'categories') AS item(path)
         WHERE lower(item.path) = lower(%(category)s)
            OR starts_with(lower(item.path), lower(%(category)s) || ' / '))""",
    # Every named tag, in any case.
    "tags": """ AND %(tags)s::text[] <@ ARRAY(
        SELECT lower(item.tag)
          FROM jsonb_array_elements_text(r.content_jsonb -> 'tags') AS item(tag))""",
    "owner_user_id": " AND c.owner_user_id = %(owner_user_id)s",
    "review_before": """ AND r.content_jsonb ->> 'review_by' <> ''
        AND r.content_jsonb ->> 'review_by' < %(review_before)s""",
    "text": """ AND strpos(lower(concat_ws(E'\\n', r.content_jsonb ->> 'title',
        r.content_jsonb ->> 'description')), lower(%(text)s)) > 0""",
}
#: Joined to passages ``p``: published, in an active base the caller may read.
_READABLE = """
    JOIN knowledge_cards c ON c.id = p.card_id AND c.published_revision = p.revision
    JOIN knowledge_card_revisions r ON r.card_id = p.card_id AND r.revision = p.revision
    JOIN knowledge_bases b ON b.id = p.base_id AND b.status = 'active'
     AND b.account_id = %(account_id)s AND b.audience = ANY(%(audiences)s)
     AND (%(base_ids)s::uuid[] IS NULL OR b.id = ANY(%(base_ids)s::uuid[]))
"""


def _vector(values: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(value)) for value in values) + "]"


class SearchStorage(CatalogStorage):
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
    ) -> tuple[list[Row], int]:
        condition, values = _narrow(filters)
        where = _LIST_FROM + condition
        params = {"base_id": base_id, "seq": snapshot_seq, "limit": limit, **values}
        total = self._named(f"SELECT count(*) AS total {where}", params)
        direction, compare = ("DESC", "<") if sort.descending else ("ASC", ">")
        key, key_type, values = _sort_key(sort)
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
              {where} ORDER BY {key} {direction}, c.id {direction} LIMIT %(limit)s
            """,  # nosec B608
            params,
        )
        return rows, int(total[0]["total"])

    def _named(self, query: str, params: Mapping[str, Any]) -> list[Row]:
        self.cur.execute(query, dict(params))
        return [dict(row) for row in self.cur.fetchall()]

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

    def facets(self, base_id: str) -> dict[str, list[str]]:
        """The categories and tags the published cards use."""
        rows = self._all(
            """
            SELECT DISTINCT facet.kind, facet.value
              FROM knowledge_cards c
              JOIN knowledge_card_revisions r
                ON r.card_id = c.id AND r.revision = c.published_revision
             CROSS JOIN LATERAL (
                   SELECT 'categories' AS kind, value
                     FROM jsonb_array_elements_text(r.content_jsonb -> 'categories')
                    UNION ALL
                   SELECT 'tags', value FROM jsonb_array_elements_text(r.content_jsonb -> 'tags')
                   ) AS facet
             WHERE c.base_id = %s AND facet.value <> ''
             ORDER BY 1, 2
            """,
            (base_id,),
        )
        facets: dict[str, list[str]] = {"categories": [], "tags": []}
        for row in rows:
            facets[row["kind"]].append(row["value"])
        return facets

    def withdrawn(self, base_id: str) -> list[Row]:
        return self._all(
            """
            SELECT c.id::text, c.card_key, r.content_jsonb ->> 'title' AS title
              FROM knowledge_cards c
              LEFT JOIN knowledge_card_revisions r
                ON r.card_id = c.id AND r.revision = c.last_revision
             WHERE c.base_id = %s AND c.published_revision IS NULL
             ORDER BY lower(r.content_jsonb ->> 'title'), c.id LIMIT 500
            """,
            (base_id,),
        )

    # -- search ------------------------------------------------------------------------

    def _scope(
        self, account_id: str, audiences: Collection[str], base_ids: Collection[str] | None
    ) -> dict[str, Any]:
        return {
            "account_id": account_id,
            "audiences": sorted(audiences),
            "base_ids": None if base_ids is None else sorted(base_ids),
        }

    def search_words(
        self,
        *,
        account_id: str,
        audiences: Collection[str],
        base_ids: Collection[str] | None,
        words: Sequence[str],
        narrow: CardFilter,
        limit: int,
    ) -> list[Row]:
        """The best passage of each card, by the share of the question's words it holds.

        A word matches by its form in the base's language, exactly and without
        diacritics, or, for longer words, with a small misspelling.
        """
        terms = [
            (language, config, word)
            for language, config in LANGUAGES.items()
            for word in words
            if not is_stop_word(language, word)
        ]
        if not terms:
            return []
        self.cur.execute(
            "SELECT set_config('pg_trgm.word_similarity_threshold', %s, true)",
            (str(WORD_SIMILARITY),),
        )
        condition, values = _narrow(narrow)
        return self._named(
            f"""
            WITH terms AS MATERIALIZED (
                SELECT term.language, term.word,
                       plainto_tsquery(term.config::regconfig, term.word) AS form,
                       plainto_tsquery('simple', public.unaccent(term.word)) AS exact
                  FROM unnest(%(languages)s::text[], %(configs)s::text[], %(words)s::text[])
                       AS term(language, config, word)
                 WHERE term.language IN (
                           SELECT b.language FROM knowledge_bases b
                            WHERE b.account_id = %(account_id)s AND b.status = 'active')
                   AND numnode(plainto_tsquery(term.config::regconfig, term.word)) > 0
            ), totals AS (
                SELECT language, count(*) AS words FROM terms GROUP BY language
            ), hits AS (
                SELECT p.card_id, p.ordinal, count(DISTINCT t.word)::float / max(n.words) AS share,
                       sum(ts_rank(p.words_language, t.form) + ts_rank(p.words_plain, t.exact))
                           AS weight
                  FROM knowledge_passages p {_READABLE}
                  JOIN terms t ON t.language = b.language
                   AND (p.words_language @@ t.form OR p.words_plain @@ t.exact
                        -- A passage without words is searched by meaning only.
                        OR (char_length(t.word) >= 5 AND p.words_plain <> ''::tsvector
                            AND t.word OPERATOR(public.<%%) p.body))
                  JOIN totals n ON n.language = t.language
                 WHERE true {condition}
                 GROUP BY p.card_id, p.ordinal
            ), best AS (
                SELECT DISTINCT ON (card_id) card_id, ordinal, share, weight
                  FROM hits ORDER BY card_id, share DESC, weight DESC, ordinal
            )
            SELECT card_id::text, ordinal, share, weight FROM best
             ORDER BY share DESC, weight DESC, card_id LIMIT %(limit)s
            """,  # nosec B608
            {
                **self._scope(account_id, audiences, base_ids),
                **values,
                "languages": [term[0] for term in terms],
                "configs": [term[1] for term in terms],
                "words": [term[2] for term in terms],
                "limit": limit,
            },
        )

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
        # an iterative scan it goes on until enough permitted rows are found. A narrowed
        # search compares every passage that is left instead: the index would give up
        # before it reached the few that fit.
        condition, values = _narrow(narrow)
        distance = "p.embedding OPERATOR(public.<=>) %(vector)s::public.vector"
        order = f"({distance}) + 0" if narrow else distance
        self.cur.execute("SELECT set_config('hnsw.iterative_scan', 'strict_order', true)")
        rows = self._named(
            f"""
            SELECT p.card_id::text, p.ordinal,
                   1 - ({distance}) AS similarity
              FROM knowledge_passages p {_READABLE}
             WHERE p.embedding IS NOT NULL {condition}
             ORDER BY {order}
             LIMIT %(passages)s
            """,  # nosec B608
            {
                **self._scope(account_id, audiences, base_ids),
                **values,
                "vector": _vector(vector),
                "passages": limit * 4,
            },
        )
        best: dict[str, Row] = {}
        for row in rows:
            if row["similarity"] >= min_similarity:
                best.setdefault(row["card_id"], row)
        return list(best.values())[:limit]

    def index_state(
        self,
        account_id: str,
        audiences: Collection[str],
        base_ids: Collection[str] | None,
        narrow: CardFilter | None = None,
    ) -> Row:
        """How much published text still waits for its vector, and whether it failed."""
        condition, values = _narrow(narrow)
        return self._named(
            f"""
            SELECT count(*) AS waiting, COALESCE(max(p.embedding_attempts), 0) AS attempts
              FROM knowledge_passages p {_READABLE} WHERE p.embedding IS NULL {condition}
            """,  # nosec B608
            {**self._scope(account_id, audiences, base_ids), **values},
        )[0]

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
        stored = 0
        for card_id, ordinal, input_hash, vector in vectors:
            self.cur.execute(
                "UPDATE knowledge_passages SET embedding = %s::public.vector, "
                "embedding_attempts = 0 "
                "WHERE card_id = %s AND ordinal = %s AND embedding_input_hash = %s",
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
                 WHERE card_id = %s AND ordinal = %s AND embedding IS NULL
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
        condition, values = _narrow(narrow)
        rows = self._named(
            f"""
            SELECT c.id::text AS card_id, c.card_key, c.base_id::text, b.name AS base_name,
                   b.audience, c.owner_user_id::text,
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

    def unanswered(self, account_id: str, *, days: int) -> list[Row]:
        return self._all(
            "SELECT question_hash AS id, question, times, last_asked_at FROM knowledge_unanswered "
            "WHERE account_id = %s AND last_asked_at > now() - make_interval(days => %s) "
            "ORDER BY times DESC, last_asked_at DESC LIMIT 200",
            (account_id, days),
        )

    def forget_unanswered(self, account_id: str, question_hash: str) -> None:
        self.cur.execute(
            "DELETE FROM knowledge_unanswered WHERE account_id = %s AND question_hash = %s",
            (account_id, question_hash),
        )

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
             WHERE c.account_id = %s AND p.resolved_at IS NULL
             ORDER BY p.created_at LIMIT 200
            """,
            (account_id,),
        )

    def resolve_reports(self, card_id: str, actor: str) -> int:
        self.cur.execute(
            "UPDATE knowledge_card_reports SET resolved_at = now(), resolved_by = %s "
            "WHERE card_id = %s AND resolved_at IS NULL",
            (actor, card_id),
        )
        return int(self.cur.rowcount)


__all__ = ["SearchStorage"]
