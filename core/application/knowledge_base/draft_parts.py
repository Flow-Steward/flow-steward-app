"""Some cards of a draft on their own, while the others keep waiting (ADR 0086 §6)."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import open_base
from core.application.knowledge_base.batches import check_batch
from core.application.knowledge_base.draft_saving import store_cards
from core.application.knowledge_base.drafts import (
    DRAFTED_FIELDS,
    published_whole,
    require_open,
    visible_draft,
)
from core.application.knowledge_base.models import FieldError, conflict, validation_failed
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.scope import ScopeContext


def take_out(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base: Row,
    draft_id: str,
    expected_revision: int,
    card_ids: Collection[str],
    *,
    older_confirmed: bool,
) -> tuple[str, int]:
    """Move the chosen cards into a draft of their own, so that the others keep waiting in
    theirs. Returns the draft that has only them: the same one when nothing would stay behind."""
    draft = visible_draft(storage, scope, str(base["id"]), draft_id, lock=True)
    rows = storage.draft_cards(draft_id)
    chosen = [row for row in rows if str(row["card_id"]) in card_ids]
    if len(chosen) == len(rows):
        return draft_id, expected_revision
    require_open(draft, expected_revision)
    if len(chosen) != len(set(card_ids)):
        raise validation_failed(
            [FieldError("card_ids", "unknown", "Choose cards of this draft")],
            code="knowledge_card_invalid",
        )
    if published_whole(base, draft, rows):
        raise conflict("This draft is published as a whole", "knowledge_draft_whole")
    check_batch(storage, draft_id, chosen, older_confirmed=older_confirmed)
    part = storage.insert_draft(
        {
            "base_id": base["id"],
            "account_id": draft["account_id"],
            "author": draft["author"],
            "arrived_via": draft["arrived_via"],
            "idempotency_key": None,
            "proposals_jsonb": draft["proposals_jsonb"],
        }
    )
    store_cards(storage, part, [{field: row[field] for field in DRAFTED_FIELDS} for row in chosen])
    storage.delete_draft_cards(draft_id, {str(row["card_id"]) for row in chosen})
    storage.update_draft(draft_id, {"revision": int(draft["revision"]) + 1})
    return part, 1


def submit_cards(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    card_ids: Collection[str],
    *,
    expected_revision: int,
) -> dict[str, Any]:
    """Send only these cards for review. The others stay with their author."""
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.WRITE_DRAFT, lock=True)
        draft = visible_draft(storage, scope, base_id, draft_id, lock=True)
        require_open(draft, expected_revision)
        part, revision = take_out(
            storage, scope, base, draft_id, expected_revision, card_ids, older_confirmed=False
        )
        storage.update_draft(part, {"status": "submitted", "comment": ""})
    return {"draft_id": part, "revision": revision, "status": "submitted"}


__all__ = ["submit_cards", "take_out"]
