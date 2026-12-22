"""Search by words in PostgreSQL (ADR 0086 §10).

A word matches by its form in the base's language, exactly and without diacritics, or,
for longer words, with a small misspelling. The best cards have the most words of the
question, so the passages with all of them are asked for first, then those with one word
less. Each step is answered by the index, and a large catalogue is not read through.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.application.knowledge_base.models import LANGUAGES
from core.application.knowledge_base.narrowing import CardFilter
from core.application.knowledge_base.postgres_catalog import CatalogStorage
from core.application.knowledge_base.postgres_narrowing import READABLE, narrow_sql
from core.application.knowledge_base.storage import Row
from core.application.knowledge_base.words import at_least, is_stop_word, steps

#: How alike a misspelt word and a word of the base must be, and how many are tried.
WORD_SIMILARITY = 0.7
VARIANTS = 20
#: Of more passages with equally many words only so many are compared further.
MAX_COMPARED = 3_000


@dataclass(frozen=True, slots=True)
class _Term:
    form: str
    exact: str
    #: Any of the ways in which the word may stand in a passage.
    any: str


def _quoted(word: str) -> str:
    return "'" + word.replace("\\", "\\\\").replace("'", "''") + "'"


#: Whole words of passages ``p`` that people may misspell. A code is never guessed.
_WORDS = """
    SELECT DISTINCT p.base_id, found.word
      FROM knowledge_passages p
     CROSS JOIN LATERAL unnest(tsvector_to_array(p.words_plain)) AS found(word)
     WHERE p.base_id = %(base_id)s
       AND char_length(found.word) BETWEEN 4 AND 60 AND found.word !~ '[0-9]'
"""


class WordStorage(CatalogStorage):
    def add_words(self, base_id: str, card_ids: Sequence[str]) -> None:
        """Those of new passages. A word that is used no more does no harm and stays."""
        self.cur.execute(
            f"INSERT INTO knowledge_words (base_id, word) {_WORDS} "  # nosec B608
            "AND p.card_id = ANY(%(card_ids)s::uuid[]) ORDER BY 2 ON CONFLICT DO NOTHING",
            {"base_id": base_id, "card_ids": card_ids},
        )

    def forget_words(self, base_id: str) -> None:
        """After an erasure: only what the passages that are left still use."""
        self.cur.execute(
            "DELETE FROM knowledge_words w WHERE w.base_id = %(base_id)s "  # nosec B608
            f"AND (w.base_id, w.word) NOT IN ({_WORDS})",
            {"base_id": base_id},
        )

    def _named(self, query: str, params: Mapping[str, Any]) -> list[Row]:
        self.cur.execute(query, dict(params))
        return [dict(row) for row in self.cur.fetchall()]

    def _scope(
        self, account_id: str, audiences: Collection[str], base_ids: Collection[str] | None
    ) -> dict[str, Any]:
        return {
            "account_id": account_id,
            "audiences": sorted(audiences),
            "base_ids": None if base_ids is None else sorted(base_ids),
        }

    def _terms(self, language: str, words: Sequence[str], base_ids: Sequence[str]) -> list[_Term]:
        """The words that count in this language, each with the words of these bases that
        look like it."""
        rows = self._named(
            """
            SELECT form::text, exact::text, ARRAY(
                       SELECT w.word FROM knowledge_words w
                        WHERE char_length(term.word) >= 5 AND w.base_id = ANY(%(bases)s::uuid[])
                          AND term.plain OPERATOR(public.<%%) w.word
                        GROUP BY w.word
                        ORDER BY public.word_similarity(term.plain, w.word) DESC, w.word
                        LIMIT %(variants)s) AS variants
              FROM (SELECT word, public.unaccent(word) AS plain,
                           plainto_tsquery(%(config)s::regconfig, word) AS form,
                           plainto_tsquery('simple', public.unaccent(word)) AS exact, position
                      FROM unnest(%(words)s::text[]) WITH ORDINALITY AS item(word, position)
                   ) AS term
             WHERE numnode(form) > 0 ORDER BY position
            """,
            {
                "bases": base_ids,
                "variants": VARIANTS,
                "config": LANGUAGES[language],
                "words": [word for word in words if not is_stop_word(language, word)],
            },
        )
        return [
            _Term(
                row["form"],
                row["exact"],
                " | ".join(
                    f"({part})"
                    for part in (row["form"], row["exact"], *map(_quoted, row["variants"]))
                    if part
                ),
            )
            for row in rows
        ]

    def _with_words(
        self,
        terms: Sequence[_Term],
        needed: int,
        where: Mapping[str, Any],
        narrow: CardFilter,
    ) -> list[Row]:
        """The best passage of each card that has at least so many of the words."""
        condition, values = narrow_sql(narrow)
        return self._named(
            f"""
            WITH hits AS MATERIALIZED (
                SELECT p.card_id, p.ordinal, p.words_language, p.words_plain
                  FROM knowledge_passages p {READABLE}
                 WHERE p.words_language || p.words_plain @@ %(match)s::tsquery {condition}
                 LIMIT %(compared)s
            ), scored AS (
                SELECT h.card_id, h.ordinal, count(*)::float / %(total)s AS share,
                       sum(ts_rank(h.words_language, t.form::tsquery)
                           + ts_rank(h.words_plain, t.exact::tsquery)) AS weight
                  FROM hits h
                  JOIN unnest(%(forms)s::text[], %(exacts)s::text[], %(any)s::text[])
                       AS t(form, exact, any_way)
                    ON h.words_language || h.words_plain @@ t.any_way::tsquery
                 GROUP BY h.card_id, h.ordinal
            )
            SELECT DISTINCT ON (card_id) card_id::text, ordinal, share, weight,
                   (SELECT count(*) FROM hits) AS compared
              FROM scored ORDER BY card_id, share DESC, weight DESC, ordinal
            """,  # nosec B608
            {
                **where,
                **values,
                "match": at_least([term.any for term in terms], needed),
                "compared": MAX_COMPARED,
                "total": len(terms),
                "forms": [term.form for term in terms],
                "exacts": [term.exact for term in terms],
                "any": [term.any for term in terms],
            },
        )

    def search_words(
        self,
        *,
        account_id: str,
        audiences: Collection[str],
        base_ids: Collection[str] | None,
        words: Sequence[str],
        narrow: CardFilter,
        min_share: float,
        limit: int,
    ) -> list[Row]:
        """The best passage of each card, by the share of the question's words it holds."""
        self.cur.execute(
            "SELECT set_config('pg_trgm.word_similarity_threshold', %s, true)",
            (str(WORD_SIMILARITY),),
        )
        languages = self._named(
            """
            SELECT b.language, array_agg(b.id::text) AS base_ids FROM knowledge_bases b
             WHERE b.account_id = %(account_id)s AND b.status = 'active'
               AND b.audience = ANY(%(audiences)s)
               AND (%(base_ids)s::uuid[] IS NULL OR b.id = ANY(%(base_ids)s::uuid[]))
             GROUP BY b.language ORDER BY b.language
            """,
            self._scope(account_id, audiences, base_ids),
        )
        best: dict[str, Row] = {}
        for row in languages:
            terms = self._terms(row["language"], words, row["base_ids"])
            where = self._scope(account_id, audiences, row["base_ids"])
            found: dict[str, Row] = {}
            for needed in steps(len(terms), min_share):
                rows = self._with_words(terms, needed, where, narrow)
                found = {item["card_id"]: item for item in rows} | found
                if len(found) >= limit or (rows and rows[0]["compared"] >= MAX_COMPARED):
                    break
            best |= found
        order = sorted(
            best.values(), key=lambda item: (-item["share"], -item["weight"], item["card_id"])
        )
        return order[:limit]


__all__ = ["WordStorage"]
