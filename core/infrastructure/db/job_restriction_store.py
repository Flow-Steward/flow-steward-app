"""The mark of a restricted run (ADR 0086 §4): a column of its own, because ``jobs.meta`` is
replaced as a whole while a run goes on."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any
from uuid import UUID

#: Where a run says from which run it was started or repeated.
ORIGIN_KEYS = ("parent_job_id", "invoke_parent_job_id", "rerun_from_job_id")


#: This run and every run above it. A text that is no ID ends the chain; the comparison by
#: ID keeps the walk on the primary key.
CHAIN_SQL = """
    WITH RECURSIVE chain (id, parent) AS (
        SELECT j.id, j.meta ->> 'parent_job_id' FROM jobs j WHERE j.id = %s
        UNION
        SELECT j.id, j.meta ->> 'parent_job_id'
          FROM chain JOIN jobs j ON j.id = CASE
               WHEN pg_input_is_valid(chain.parent, 'uuid') THEN chain.parent::uuid END
    )
"""


def _ids(values: Iterable[Any]) -> list[str]:
    found = set()
    for value in values:
        try:
            found.add(str(UUID(str(value))))
        except ValueError:
            continue
    return sorted(found)


def restrict_run(cur: Any, job_id: str) -> None:
    """Mark the run and every run that invoked it, because they get its result."""
    cur.execute(
        CHAIN_SQL
        + """
        , marked AS (
            SELECT j.id FROM jobs j
             WHERE j.id IN (SELECT id FROM chain) AND NOT j.restricted
             ORDER BY j.id FOR UPDATE
        )
        UPDATE jobs SET restricted = true FROM marked WHERE jobs.id = marked.id
        """,
        (job_id,),
    )


def inherits_restriction(cur: Any, meta: Mapping[str, Any] | None) -> bool:
    """Whether a new run starts from a restricted one: its inputs may carry the same data."""
    origins = _ids((meta or {}).get(key) for key in ORIGIN_KEYS)
    if not origins:
        return False
    cur.execute("SELECT 1 FROM jobs WHERE id = ANY(%s::uuid[]) AND restricted LIMIT 1", (origins,))
    return cur.fetchone() is not None


def restricted_job_ids(conn: Any, job_ids: Iterable[Any]) -> frozenset[str]:
    """Which of these runs are restricted."""
    ids = _ids(job_ids)
    if not ids:
        return frozenset()
    with conn.cursor() as cur:
        cur.execute("SELECT id::text FROM jobs WHERE id = ANY(%s::uuid[]) AND restricted", (ids,))
        return frozenset(str(row[0]) for row in cur.fetchall())


__all__ = ["CHAIN_SQL", "ORIGIN_KEYS", "inherits_restriction", "restrict_run", "restricted_job_ids"]
