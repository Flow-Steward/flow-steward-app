"""Exact lists read one publication number from the first page to the last (ADR 0086 §6).

The number fixes the data, not the right to it: every page checks access again, and a
card unpublished meanwhile disappears from the pages still to come.
"""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import asdict
from typing import Any

from core.application.canonical_json import canonical_json_hash
from core.application.knowledge_base.models import is_uuid
from core.application.knowledge_base.narrowing import CardFilter, CardSort
from core.application.knowledge_base.storage import KnowledgeStorage
from core.application.management.errors import ServiceConflictError, ServiceValidationError

SNAPSHOT_MINUTES = 15


def query_hash(base_id: str, filters: CardFilter, sort: CardSort) -> str:
    return canonical_json_hash(
        {"base_id": base_id, "filters": filters.canonical(), "sort": asdict(sort)}
    )


def encode_cursor(snapshot_id: str, sort_key: str, card_id: str) -> str:
    raw = json.dumps([snapshot_id, sort_key, card_id], ensure_ascii=False).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[str, str, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        snapshot_id, sort_key, card_id = json.loads(raw)
    except (binascii.Error, ValueError, TypeError) as exc:
        raise _invalid() from exc
    if not (is_uuid(snapshot_id) and is_uuid(card_id) and isinstance(sort_key, str)):
        raise _invalid()
    return snapshot_id, sort_key, card_id


def _invalid() -> ServiceValidationError:
    message = "The page cursor does not belong to this list"
    return ServiceValidationError(
        message, payload={"error": message, "code": "knowledge_cursor_invalid"}
    )


def resume(
    storage: KnowledgeStorage, cursor: str, *, actor: str, expected_hash: str
) -> tuple[str, int, tuple[str, str]]:
    """The snapshot, its number and the last row already shown."""
    snapshot_id, sort_key, card_id = _decode_cursor(cursor)
    snapshot: dict[str, Any] | None = storage.use_snapshot(snapshot_id, minutes=SNAPSHOT_MINUTES)
    if snapshot is None:
        message = "This list is too old to continue. Start it again from the first page"
        raise ServiceConflictError(
            message, payload={"error": message, "code": "knowledge_cursor_expired"}
        )
    if snapshot["actor"] != actor or snapshot["query_hash"] != expected_hash:
        raise _invalid()
    return snapshot_id, int(snapshot["snapshot_seq"]), (sort_key, card_id)


__all__ = ["SNAPSHOT_MINUTES", "encode_cursor", "query_hash", "resume"]
