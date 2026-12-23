"""Which runs have result fields an administrator hid from operators (ADR 0075).

The names come from the workflow as it is configured now, so hiding a field covers older runs
too. An extension's workflow and a deleted one have no settings of their own in the registry:
for them the settings the run was started with count.

A run is found together with the runs around it: one that invoked a run with a hidden field
holds its result in its steps, and one that was invoked works for the run above it.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from core.infrastructure.db.job_restriction_store import _ids

#: The names of the hidden result fields of the run ``r``.
_NAMES = """ARRAY(
    SELECT f.key
      FROM (
        SELECT CASE
                 WHEN w.id IS NOT NULL AND w.projection_mode <> 'derived'
                      AND NOT (starts_with(w.workflow_id, 'extension.')
                               AND COALESCE(w.source_install_id, '') <> '')
                 THEN w.settings
                 ELSE s.definition_jsonb -> 'settings'
               END -> 'operator' -> 'result' -> 'fields' AS fields
          FROM (SELECT 1) one
          LEFT JOIN registry_workflows w ON w.workflow_key = COALESCE(
               NULLIF(r.selected_workflow, ''), NULLIF(r.selected_workflow_key, ''),
               NULLIF(r.meta ->> 'selected_workflow_id', ''))
          LEFT JOIN workflow_definition_snapshots s ON s.id = r.workflow_definition_snapshot_id
      ) c
      CROSS JOIN LATERAL jsonb_each(
        CASE WHEN jsonb_typeof(c.fields) = 'object' THEN c.fields ELSE '{}'::jsonb END) f
     WHERE f.value ->> 'hidden' = 'true'
)"""

#: From each run up to the runs that invoked it and down to those it invoked. A text that is
#: no ID ends the walk, which stays on the primary key.
_STEP = """
    SELECT a.root, n.id, n.way
      FROM around a
      JOIN jobs r ON r.id = a.id
      CROSS JOIN LATERAL (
        SELECT CASE WHEN pg_input_is_valid(r.meta ->> 'invoke_parent_job_id', 'uuid')
                    THEN (r.meta ->> 'invoke_parent_job_id')::uuid END AS id, 'up' AS way
         WHERE a.way <> 'down'
        UNION ALL
        SELECT CASE WHEN pg_input_is_valid(k, 'uuid') THEN k::uuid END, 'down'
          FROM jsonb_object_keys(
            CASE WHEN jsonb_typeof(r.meta -> 'invoke_children') = 'object'
                 THEN r.meta -> 'invoke_children' ELSE '{}'::jsonb END) k
         WHERE a.way <> 'up'
      ) n
     WHERE n.id IS NOT NULL
"""

_READ = f"""
WITH RECURSIVE around (root, id, way) AS (
    SELECT j.id, j.id, 'own' FROM jobs j WHERE j.id = ANY(%s::uuid[])
    UNION
    {_STEP}
)
SELECT a.root::text, a.way, found.names
  FROM around a
  JOIN jobs r ON r.id = a.id
  CROSS JOIN LATERAL (SELECT {_NAMES} AS names) found
 WHERE cardinality(found.names) > 0
"""  # nosec B608 -- constants of this module


def hidden_result_sql(alias: str, *, invoked_only: bool = False) -> str:
    """Whether the run ``alias`` of a query is one with hidden fields, or one around it.

    ``invoked_only``: only when a run above it hides something.
    """
    way = "a.way = 'up' AND " if invoked_only else ""
    return (
        "EXISTS (WITH RECURSIVE around (root, id, way) AS ("  # nosec B608 -- constants and alias
        f"SELECT {alias}.id, {alias}.id, 'own' UNION {_STEP}) "
        "SELECT 1 FROM around a JOIN jobs r ON r.id = a.id "
        f"WHERE {way}cardinality({_NAMES}) > 0)"
    )


def hidden_result_fields(
    conn: Any, job_ids: Iterable[Any]
) -> dict[str, tuple[frozenset[str], bool]]:
    """By run: the names it must not tell, and whether a run above it hides some of them.
    A run without a hidden field anywhere around it is left out."""
    ids = _ids(job_ids)
    if not ids:
        return {}
    with conn.cursor() as cur:
        cur.execute(_READ, (ids,))
        rows = cur.fetchall()
    found: dict[str, tuple[frozenset[str], bool]] = {}
    for row in rows:
        root, way, names = tuple(row.values()) if isinstance(row, dict) else tuple(row)
        before, invoked = found.get(root, (frozenset(), False))
        # What a run below it hides is hidden in the result of that one, not here.
        own = frozenset() if way == "down" else frozenset(names)
        found[root] = (before | own, invoked or way == "up")
    return found


__all__ = ["hidden_result_fields", "hidden_result_sql"]
