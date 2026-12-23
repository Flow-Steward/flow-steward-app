"""Keep the check of the chosen embedding provider from running out (ADR 0086 §10).

A provider is trusted for 30 days after its last check. Nobody would renew one that
only builds search vectors, and search by meaning would stop without a word. So it is
checked again shortly before that. A short request goes first: when the provider does
not answer it, the check that still holds is left alone and renewal is tried later.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from core.application.knowledge_base.semantic import Embed
from core.application.management.errors import ServiceError
from core.application.management.scope import ScopeContext

logger = logging.getLogger(__name__)

RENEW_AFTER_DAYS = 27
RETRY_FAILED_HOURS = 24

_DUE = """
    SELECT p.account_id::text, p.id::text, p.verification_status
      FROM system_settings s
      JOIN model_providers p
        ON p.account_id = s.account_id
       AND 'custom:' || p.id::text = s.setting_value_jsonb ->> 'provider'
     WHERE s.setting_key = 'embedding_settings' AND p.enabled AND p.provider_type = 'openai'
       AND (
           (p.verification_status = 'passed'
            AND p.verified_at < now() - make_interval(days => %s))
           OR (p.verification_status IN ('failed', 'stale')
               AND p.updated_at < now() - make_interval(hours => %s)))
"""


def retry_failed_passages(conn: Any, *, account_id: str) -> int:
    """Index at once what an earlier key failed on; returns how many passages.

    After failures a passage waits up to an hour. A provider that was just chosen or
    checked again deserves a try now. Passages never tried are taken anyway.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH failed AS (
                SELECT p.card_id, p.ordinal FROM knowledge_passages p
                  JOIN knowledge_bases b ON b.id = p.base_id AND b.account_id = %s
                 WHERE p.embedding IS NULL AND p.embedding_attempts > 0
                   FOR UPDATE OF p SKIP LOCKED
            )
            UPDATE knowledge_passages p
               SET embedding_attempts = 0, embedding_retry_at = now()
              FROM failed
             WHERE p.card_id = failed.card_id AND p.ordinal = failed.ordinal
            """,
            (account_id,),
        )
        return int(cur.rowcount)


def renew_embedding_checks(
    get_logger: Callable[[], Any],
    embedder: Callable[[str], Embed | None],
    reverify: Callable[[str, ScopeContext], dict[str, Any]],
) -> int:
    """Renew what is due; returns how many providers passed."""
    with get_logger().conn.cursor() as cur:
        cur.execute(_DUE, (RENEW_AFTER_DAYS, RETRY_FAILED_HOURS))
        due = cur.fetchall()
    renewed = 0
    for account_id, provider_id, status in due:
        try:
            embed = embedder(account_id)
            if status == "passed" and embed is not None:
                embed(["test"])
            result = reverify(provider_id, ScopeContext(account_id=account_id))
        except ServiceError:
            continue  # checked too often, or removed meanwhile
        except Exception as exc:
            logger.warning(
                "The embedding provider did not answer; its check is not renewed yet: %s",
                type(exc).__name__,
            )
            continue
        if result.get("verification_status") == "passed":
            renewed += 1
        else:
            logger.warning("The embedding provider failed its check; search by meaning is off")
    return renewed


__all__ = ["RENEW_AFTER_DAYS", "renew_embedding_checks", "retry_failed_passages"]
