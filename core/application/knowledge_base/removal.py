"""Archive, trash and erase (ADR 0086 §6).

A base that is archived is put aside for as long as its administrators like. A base or a
card that is deleted goes to the trash of Flow Steward: nobody finds or reads it, and an
administrator restores it as it was or erases it for good. The cleanup erases what stayed
there longer than the trash keeps things.
"""

from __future__ import annotations

from typing import Any

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import actor_of, open_base
from core.application.knowledge_base.erasing import erase_base, erase_card
from core.application.knowledge_base.models import conflict, is_uuid
from core.application.knowledge_base.publication import (
    card_not_found,
    publish_again,
    withdraw_card,
)
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.scope import ScopeContext

#: The names of a base and a card in the trash of Flow Steward.
BASE, CARD = "knowledge_base", "knowledge_card"


def _audit(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    command: str,
    base_id: str,
    card_id: str | None = None,
) -> None:
    storage.audit(
        account_id=str(scope.account_id),
        command=command,
        actor=actor_of(scope),
        target={"base_id": base_id, **({"card_id": card_id} if card_id else {})},
        payload={},
    )


def archive_base(
    session: StorageSession, scope: ScopeContext, base_id: str, *, archived: bool = True
) -> dict[str, Any]:
    """Stop, or allow again, every read of a base. Its content stays."""
    status = "archived" if archived else "active"
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
        if base["status"] != status:
            storage.update_base(base_id, {"status": status, "updated_by": actor_of(scope)[1]})
            _audit(storage, scope, "base.archive" if archived else "base.unarchive", base_id)
    return {"id": base_id, "status": status}


def trash_base(session: StorageSession, scope: ScopeContext, base_id: str) -> dict[str, Any]:
    """Delete a base: it leaves every search, list and workflow at once."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
        storage.trash_base(base_id, actor_of(scope)[1])
        _audit(storage, scope, "base.trash", base_id)
    return {"id": base_id, "status": "trashed"}


def card_files(
    session: StorageSession, scope: ScopeContext, base_id: str, card_id: str
) -> list[dict[str, Any]]:
    """The originals of a card, which may hold the same personal data, and how many other
    cards need each of them. Asked before the card is deleted."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.MANAGE)
        if not is_uuid(card_id) or storage.card(base_id, card_id) is None:
            raise card_not_found()
        return [dict(row) for row in storage.files_of_card(card_id)]


def trash_card(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    card_id: str,
    *,
    with_files: bool = False,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Delete one card: it is unpublished at once and waits in the trash with its history.
    ``with_files`` erases the originals that no other card needs together with the card. With
    ``expected_revision`` a text published since the person looked is not deleted unseen."""
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
        card = storage.card(base_id, card_id) if is_uuid(card_id) else None
        if card is None:
            raise card_not_found()
        if expected_revision is not None and expected_revision != card["last_revision"]:
            raise conflict(
                "Someone published this card again since you opened it. Look at it first",
                "knowledge_card_changed",
                revision=card["last_revision"],
            )
        withdraw_card(storage, scope, base, card)
        storage.trash_card(
            card_id,
            actor_of(scope)[1],
            was_published=card["published_revision"] is not None,
            erase_files=with_files,
        )
        _audit(storage, scope, "card.trash", base_id, card_id)
    return {"card_id": card_id, "status": "trashed"}


def _trashed_card(storage: KnowledgeStorage, scope: ScopeContext, card_id: str) -> tuple[Row, Row]:
    """The base, locked, and its card in the trash."""
    found = storage.cards_by_id(str(scope.account_id), {card_id}) if is_uuid(card_id) else {}
    if card_id not in found:
        raise card_not_found()
    base_id = str(found[card_id]["base_id"])
    base, _allowed = open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
    # Read again: somebody else may have restored it before the base was locked.
    card = storage.card(base_id, card_id, trashed=True)
    if card is None:
        raise card_not_found()
    return base, card


def trash(session: StorageSession, scope: ScopeContext, entity: str, entity_id: str) -> None:
    """The delete command of the trash. A card is named there without its base."""
    if entity == BASE:
        trash_base(session, scope, entity_id)
        return
    with session() as storage:
        found = storage.cards_by_id(
            str(scope.account_id), {entity_id} if is_uuid(entity_id) else ()
        )
    if entity_id not in found:
        raise card_not_found()
    trash_card(session, scope, str(found[entity_id]["base_id"]), entity_id)


def restore(session: StorageSession, scope: ScopeContext, entity: str, entity_id: str) -> None:
    """Out of the trash, as it was: an archived base archived, a published card published."""
    with session() as storage:
        if entity == BASE:
            open_base(storage, scope, entity_id, Action.CHANGE_CONTENT, lock=True, trashed=True)
            storage.untrash_base(entity_id)
            _audit(storage, scope, "base.restore", entity_id)
            return
        base, card = _trashed_card(storage, scope, entity_id)
        storage.untrash_card(entity_id)
        if card["was_published"]:
            # Who wrote the text stays the same: a workflow goes on filling its card.
            publish_again(storage, scope, base, card, int(card["last_revision"]), via="")
        if base["workflow_only"]:
            # What people did with it before only workflows could change the cards.
            storage.read_again(str(base["id"]))
        _audit(storage, scope, "card.restore", str(base["id"]), entity_id)


def erase(session: StorageSession, scope: ScopeContext, entity: str, entity_id: str) -> None:
    """Out of the trash for good. This cannot be undone."""
    with session() as storage:
        if entity == BASE:
            open_base(storage, scope, entity_id, Action.CHANGE_CONTENT, lock=True, trashed=True)
            erase_base(storage, str(scope.account_id), entity_id, actor_of(scope))
            return
        _base, card = _trashed_card(storage, scope, entity_id)
        erase_card(storage, card, actor_of(scope))


__all__ = [
    "BASE",
    "CARD",
    "archive_base",
    "card_files",
    "erase",
    "restore",
    "trash",
    "trash_base",
    "trash_card",
]
