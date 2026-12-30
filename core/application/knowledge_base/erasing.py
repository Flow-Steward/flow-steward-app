"""Erase knowledge for good (ADR 0086 §6): out of the trash, by a person or by the cleanup.

Erasing removes the content from every revision, draft, search passage and relation at
once. What was erased is written down by ID only, so that it can be erased again after an
older backup is restored: such a backup still contains it.
"""

from __future__ import annotations

from core.application.knowledge_base.storage import KnowledgeStorage, Row

#: Who did it: the kind of principal and the name.
Actor = tuple[str, str]


def _record(
    storage: KnowledgeStorage,
    account_id: str,
    base_id: str,
    actor: Actor,
    command: str,
    *,
    card_id: str | None = None,
    file_id: str | None = None,
) -> None:
    storage.record_erasure(account_id, base_id, actor[1], card_id=card_id, file_id=file_id)
    named = {"card_id": card_id, "file_id": file_id}
    storage.audit(
        account_id=account_id,
        command=command,
        actor=actor,
        target={"base_id": base_id, **{key: value for key, value in named.items() if value}},
        payload={},
    )


def erase_file(
    storage: KnowledgeStorage, account_id: str, base_id: str, file_id: str, actor: Actor
) -> None:
    # An older backup still knows the file, and the storage may still have it.
    _record(storage, account_id, base_id, actor, "file.delete", file_id=file_id)
    storage.delete_file(file_id)


def erase_base(storage: KnowledgeStorage, account_id: str, base_id: str, actor: Actor) -> None:
    """With all its cards, history, drafts and documents."""
    _record(storage, account_id, base_id, actor, "base.erase")
    storage.delete_base(base_id)


def erase_card(storage: KnowledgeStorage, card: Row, actor: Actor) -> None:
    """Everywhere: revisions, drafts, passages, relations and reports. Its documents go too
    if that was asked for when it was deleted, except those another card needs by now."""
    account_id, base_id, card_id = (str(card[key]) for key in ("account_id", "base_id", "id"))
    _record(storage, account_id, base_id, actor, "card.erase", card_id=card_id)
    for row in storage.files_of_card(card_id) if card["erase_files"] else ():
        if not row["other_cards"]:
            erase_file(storage, account_id, base_id, str(row["file_id"]), actor)
    storage.delete_card_from_drafts(card_id)
    storage.delete_card(card_id)
    storage.forget_words(base_id)


__all__ = ["erase_base", "erase_card", "erase_file"]
