# ruff: noqa: F403, F405
# mypy: ignore-errors
"""The stored versions of saved dataset queries (ADR 0086 section 16)."""

from __future__ import annotations

from .db_store_common import *  # NOSONAR

#: A query with the explanation and approval of its latest version. ``approved_version`` is
#: the newest version a workflow may run.
SELECT_QUERY_WITH_VERSION_SQL = """
SELECT q.*, v.explanation_jsonb, v.knowledge_cards_jsonb, v.origin AS version_origin,
       v.approved_at, v.approved_by AS version_approved_by,
       (SELECT max(a.version) FROM dataset_query_versions a
         WHERE a.query_template_id = q.query_template_id
           AND a.approved_at IS NOT NULL) AS approved_version
  FROM dataset_query_templates q
  LEFT JOIN dataset_query_versions v
    ON v.query_template_id = q.query_template_id AND v.version = q.version
"""


def insert_dataset_query_version(cur, snapshot: dict, *, origin: str, author: str) -> None:
    cur.execute(
        """
        INSERT INTO dataset_query_versions (
            query_template_id, version, query_language, query_definition_jsonb,
            params_schema_jsonb, output_schema_jsonb, explanation_jsonb,
            knowledge_cards_jsonb, origin, created_by, approved_at, approved_by
        ) VALUES (
            %(query_template_id)s, %(version)s, %(query_language)s,
            %(query_definition_jsonb)s, %(params_schema_jsonb)s, %(output_schema_jsonb)s,
            %(explanation_jsonb)s, %(knowledge_cards_jsonb)s, %(origin)s, %(author)s,
            CASE WHEN %(approver)s::text IS NULL THEN NULL ELSE now() END, %(approver)s
        )
        """,
        {
            **{
                key: json.dumps(snapshot[key]) if key.endswith("_jsonb") else snapshot[key]
                for key in (
                    "query_template_id",
                    "version",
                    "query_language",
                    "query_definition_jsonb",
                    "params_schema_jsonb",
                    "output_schema_jsonb",
                    "explanation_jsonb",
                    "knowledge_cards_jsonb",
                )
            },
            "origin": origin,
            "author": str(author or ""),
            "approver": snapshot["approved_by"] or None,
        },
    )


class RegistryDBStoreDatasetQueryVersionsMixin:
    def get_dataset_query_version(self, query_template_id: str, version: int) -> dict | None:
        with self._cursor() as cur:
            cur.execute(
                "SELECT * FROM dataset_query_versions WHERE query_template_id = %s AND version = %s",
                (str(query_template_id), int(version)),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    def list_dataset_query_versions(self, query_template_id: str) -> list[dict]:
        """All versions, the newest first."""
        with self._cursor() as cur:
            cur.execute(
                "SELECT * FROM dataset_query_versions WHERE query_template_id = %s "
                "ORDER BY version DESC",
                (str(query_template_id),),
            )
            return [dict(row) for row in cur.fetchall()]

    def approve_dataset_query_version(
        self, query_template_id: str, version: int, *, approved_by: str, knowledge_cards: list[dict]
    ) -> dict:
        """Record the approval, or a repeated check of the version's knowledge cards."""
        with self._transaction() as cur:
            cur.execute(
                """
                UPDATE dataset_query_versions
                   SET approved_at = COALESCE(approved_at, now()),
                       approved_by = COALESCE(approved_by, %s),
                       knowledge_cards_jsonb = %s
                 WHERE query_template_id = %s AND version = %s
                RETURNING *
                """,
                (approved_by, json.dumps(knowledge_cards), str(query_template_id), int(version)),
            )
            row = cur.fetchone()
            if not row:
                raise KeyError(f"Version {version} of saved query '{query_template_id}' not found")
            return dict(row)


__all__ = [
    "SELECT_QUERY_WITH_VERSION_SQL",
    "RegistryDBStoreDatasetQueryVersionsMixin",
    "insert_dataset_query_version",
]
