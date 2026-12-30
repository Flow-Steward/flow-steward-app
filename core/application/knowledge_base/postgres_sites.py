"""Website keys: which bases one opens, and how much it asked in the last minute."""

from __future__ import annotations

from collections.abc import Collection

from core.application.knowledge_base.postgres_batches import BatchStorage
from core.application.knowledge_base.storage import Row

#: The minute that is being counted is over.
_PAST = "now() - s.minute_from >= INTERVAL '1 minute'"


class SiteStorage(BatchStorage):
    def insert_site(
        self,
        account_id: str,
        service_account_key: str,
        base_ids: Collection[str],
        *,
        internal: bool = False,
    ) -> str:
        row = self._one(
            """
            INSERT INTO knowledge_sites (service_account_id, account_id, internal)
            SELECT id, account_id, %s FROM service_accounts
             WHERE account_id = %s AND service_account_key = %s
            RETURNING service_account_id::text AS id
            """,
            (internal, account_id, service_account_key),
        )
        assert row is not None  # made by the same command just before
        self.cur.execute(
            """
            INSERT INTO knowledge_site_bases (site_id, base_id, account_id)
            SELECT %s, b.id, b.account_id FROM knowledge_bases b
             WHERE b.account_id = %s AND b.id = ANY(%s::uuid[])
            """,
            (row["id"], account_id, sorted(base_ids)),
        )
        return str(row["id"])

    def sites(self, account_id: str) -> list[Row]:
        return self._all(
            """
            SELECT s.service_account_id::text AS id, a.display_name AS name, a.created_at,
                   s.internal,
                   a.is_active AND COALESCE(t.works, FALSE) AS active, t.last_used_at,
                   (SELECT COALESCE(jsonb_agg(jsonb_build_object(
                               'id', b.id, 'name', b.name, 'audience', b.audience,
                               'status', b.status) ORDER BY lower(b.name), b.id), '[]'::jsonb)
                      FROM knowledge_site_bases o JOIN knowledge_bases b ON b.id = o.base_id
                     WHERE o.site_id = s.service_account_id
                       AND b.deleted_at IS NULL) AS bases
              FROM knowledge_sites s
              JOIN service_accounts a ON a.id = s.service_account_id
              LEFT JOIN LATERAL (
                   SELECT bool_or(NOT m.revoked AND (m.expires_at IS NULL
                                                     OR m.expires_at > now())) AS works,
                          max(m.last_used_at) AS last_used_at
                     FROM machine_tokens m WHERE m.service_account_id = a.id) t ON TRUE
             WHERE s.account_id = %s
             ORDER BY lower(a.display_name), a.id
            """,
            (account_id,),
        )

    def delete_site(self, account_id: str, site_id: str) -> bool:
        """With its service account, whose tokens go with it."""
        self.cur.execute(
            """
            DELETE FROM service_accounts a USING knowledge_sites s
             WHERE s.service_account_id = a.id AND s.account_id = %s AND a.id = %s
            """,
            (account_id, site_id),
        )
        return bool(self.cur.rowcount)

    def count_site_request(self, account_id: str, service_account_key: str) -> Row | None:
        return self._one(
            f"""
            UPDATE knowledge_sites s
               SET minute_from = CASE WHEN {_PAST} THEN now() ELSE s.minute_from END,
                   requests = CASE WHEN {_PAST} THEN 1 ELSE s.requests + 1 END,
                   questions = CASE WHEN {_PAST} THEN 0 ELSE s.questions END
              FROM service_accounts a
             WHERE a.id = s.service_account_id AND a.account_id = %s
               AND a.service_account_key = %s
            RETURNING s.service_account_id::text AS id, s.internal, s.requests,
                      GREATEST(1, 60 - extract(epoch FROM now() - s.minute_from)::integer)
                          AS seconds_left,
                      ARRAY(SELECT o.base_id::text FROM knowledge_site_bases o
                             WHERE o.site_id = s.service_account_id) AS base_ids
            """,  # nosec B608
            (account_id, service_account_key),
        )

    def count_site_question(self, site_id: str) -> int:
        row = self._one(
            "UPDATE knowledge_sites SET questions = questions + 1 "
            "WHERE service_account_id = %s RETURNING questions",
            (site_id,),
        )
        # Deleted while it was asking: nothing more is sent for it.
        return int(row["questions"]) if row else 1_000_000
