"""Archive and erase (ADR 0086 §6). Archiving is the reversible step; there is no trash.

Erasing removes the content from every revision, draft, search passage and relation at
once. What was erased is written down by ID only, so that it can be erased again after an
older backup is restored: such a backup still contains it.
"""

from __future__ import annotations

from typing import Any

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import actor_of, open_base
from core.application.knowledge_base.files import forget_file
from core.application.knowledge_base.models import conflict, is_uuid
from core.application.knowledge_base.publication import card_not_found
from core.application.knowledge_base.storage import KnowledgeStorage, StorageSession
from core.application.management.scope import ScopeContext


def archive_base(
    session: StorageSession, scope: ScopeContext, base_id: str, *, archived: bool = True
) -> dict[str, Any]:
    """Stop, or allow again, every read of a base. Its content stays."""
    status = "archived" if archived else "active"
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
        if base["status"] != status:
            actor = actor_of(scope)
            storage.update_base(base_id, {"status": status, "updated_by": actor[1]})
            storage.audit(
                account_id=str(scope.account_id),
                command="base.archive" if archived else "base.unarchive",
                actor=actor,
                target={"base_id": base_id},
                payload={},
            )
    return {"id": base_id, "status": status}


def _record(
    storage: KnowledgeStorage, scope: ScopeContext, base_id: str, card_id: str | None
) -> None:
    actor = actor_of(scope)
    storage.record_erasure(str(scope.account_id), base_id, actor[1], card_id=card_id)
    storage.audit(
        account_id=str(scope.account_id),
        command="base.erase" if card_id is None else "card.erase",
        actor=actor,
        target={"base_id": base_id, **({"card_id": card_id} if card_id else {})},
        payload={},
    )


def delete_base(session: StorageSession, scope: ScopeContext, base_id: str) -> dict[str, Any]:
    """Erase a base with all its cards, history and drafts. This cannot be undone."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
        _record(storage, scope, base_id, None)
        storage.delete_base(base_id)
    return {"id": base_id, "status": "erased"}


def card_files(
    session: StorageSession, scope: ScopeContext, base_id: str, card_id: str
) -> list[dict[str, Any]]:
    """The originals of a card, which may hold the same personal data, and how many other
    cards need each of them. Asked before the card is erased."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.MANAGE)
        if not is_uuid(card_id) or storage.card(base_id, card_id) is None:
            raise card_not_found()
        return [dict(row) for row in storage.files_of_card(card_id)]


def erase_card(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    card_id: str,
    *,
    with_files: bool = False,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Erase one card everywhere: revisions, drafts, passages, relations and reports.
    ``with_files`` also deletes the originals that no other card needs. With
    ``expected_revision`` a text published since the person looked is not erased unseen."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
        card = storage.card(base_id, card_id) if is_uuid(card_id) else None
        if card is None:
            raise card_not_found()
        if expected_revision is not None and expected_revision != card["last_revision"]:
            raise conflict(
                "Someone published this card again since you opened it. Look at it first",
                "knowledge_card_changed",
                revision=card["last_revision"],
            )
        _record(storage, scope, base_id, card_id)
        for row in storage.files_of_card(card_id) if with_files else ():
            if not row["other_cards"]:
                forget_file(storage, scope, base_id, row["file_id"])
        storage.delete_card_from_drafts(card_id)
        storage.delete_card(card_id)
        storage.forget_words(base_id)
    return {"card_id": card_id, "status": "erased"}


__all__ = ["archive_base", "card_files", "delete_base", "erase_card"]
