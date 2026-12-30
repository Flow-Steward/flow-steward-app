"""What cards of other systems were made from, as publications and pages need it. How they
are compared and saved is in ``sync``."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from core.application.knowledge_base.storage import KnowledgeStorage, Row


def withdrawn_by_person(known: Row) -> bool:
    """The card was unpublished, and not because its record had gone, or it is in the trash."""
    if known["deleted_at"]:
        return True
    return bool(known["card_id"] and known["published_revision"] is None and not known["gone_at"])


def remember(
    storage: KnowledgeStorage, base_id: str, workflow_id: str, records: Sequence[Mapping[str, Any]]
) -> None:
    """Write down records that have no card of their own."""
    for record in records:
        storage.put_sync_records(
            base_id,
            workflow_id,
            record["set"],
            [(record["key"], record["hash"], None, True, record.get("rows_set"))],
        )


def gone_cards(storage: KnowledgeStorage, draft: Row) -> list[Row]:
    """The published cards this draft unpublishes. A person may have moved first."""
    gone = (draft.get("sync_jsonb") or {}).get("gone") or {}
    cards = storage.cards_by_id(str(draft["account_id"]), set(gone))
    sources = storage.sync_records_of_cards(list(cards))
    return [
        card
        for card_id, card in sorted(cards.items(), key=lambda item: str(item[1]["card_key"]))
        if card["published_revision"] and (sources.get(card_id) or {}).get("owned")
    ]


def settle(storage: KnowledgeStorage, base_id: str, draft: Row, published: Collection[str]) -> None:
    """After a publication: remember what the published cards were made from."""
    sync = draft.get("sync_jsonb") or {}
    if not sync:
        return
    workflow = str(sync["workflow_id"])
    storage.put_sync_records(
        base_id,
        workflow,
        str(sync["set"]),
        [
            (record["key"], record["hash"], card_id, bool(record["owned"]), None)
            for card_id, record in (sync.get("records") or {}).items()
            if card_id in published
        ],
    )
    remember(storage, base_id, workflow, sync.get("completes") or ())
    # A long source leaves many entries here, and nobody reads them any more.
    storage.update_draft(str(draft["id"]), {"sync_jsonb": emptied(sync)})


def emptied(sync: Mapping[str, Any]) -> dict[str, Any]:
    """What a closed draft still says: how new the source was and which state it had, so that
    a late run does not bring an older one back."""
    names = ("workflow_id", "set", "as_of", "source_version")
    kept = {name: sync[name] for name in names if sync.get(name)}
    return kept if "as_of" in kept else {}


def updated_by(storage: KnowledgeStorage, card_id: str) -> dict[str, str] | None:
    """The workflow that keeps the card up to date, for its page and its editor."""
    source = storage.sync_records_of_cards([card_id]).get(card_id)
    if source is None or source["workflow_name"] is None:
        return None
    return {"workflow_id": str(source["workflow_id"]), "name": str(source["workflow_name"])}


__all__ = ["emptied", "gone_cards", "remember", "settle", "updated_by", "withdrawn_by_person"]
