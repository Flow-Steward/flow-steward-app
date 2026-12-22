"""Reads of closed bases go into the audit log (ADR 0086 §2): who, how, which cards."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from core.application.knowledge_base.access import Action, AllowedScope, Audience
from core.application.knowledge_base.bases import actor_of
from core.application.knowledge_base.relations import first_links, linked_cards
from core.application.knowledge_base.run_access import NamedBasesScope
from core.application.knowledge_base.storage import KnowledgeStorage
from core.application.management.errors import ServiceError
from core.application.management.scope import ScopeContext

#: What a link says to the code that shows it, and not to the reader.
_INTERNAL = ("audience", "step", "kind_name", "marked")


def record_read(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    allowed: AllowedScope,
    card_ids: Sequence[str],
    how: str,
) -> None:
    """Write down a read of a closed base: who, with which token, which cards.

    It is part of the reading transaction. If it cannot be written, nothing is returned.
    """
    if not allowed.closed or not card_ids:
        return
    try:
        storage.audit(
            account_id=allowed.account_id,
            command="read",
            actor=actor_of(scope),
            target={"base_id": allowed.base_id, "card_ids": list(card_ids)},
            payload={"how": how, "credential": scope.credential_id or ""},
        )
    except ServiceError:
        raise
    except Exception as exc:
        message = "This read could not be recorded, so it was refused. Try again"
        raise ServiceError(
            message,
            status_code=503,
            payload={"error": message, "code": "knowledge_read_not_recorded"},
        ) from exc


def record_reads(
    storage: KnowledgeStorage, scope: ScopeContext, cards: Mapping[str, tuple[str, str]], how: str
) -> None:
    """The same for cards of several bases, given as card ID: (base ID, audience)."""
    by_base: dict[tuple[str, str], list[str]] = {}
    for card_id, base in cards.items():
        by_base.setdefault(base, []).append(card_id)
    for (base_id, audience), card_ids in by_base.items():
        closed = audience != Audience.ALL_EMPLOYEES
        allowed = AllowedScope(base_id, str(scope.account_id), Action.READ, closed)
        record_read(storage, scope, allowed, card_ids, how)


def read_links(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    audiences: Collection[str],
    card_ids: Sequence[str],
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """The links shown beside cards, ``relations``, and the longer lists they come from,
    ``more_relations``. A title from another closed base is a read of it. What the system no
    longer has is for a person to decide on, so assistants and workflows are not led to it."""
    person = actor_of(scope)[0] == "human"
    linked = linked_cards(storage, str(scope.account_id), audiences, card_ids)
    views = {}
    seen: dict[str, tuple[str, str]] = {}
    for card_id, all_links in linked.items():
        if isinstance(scope, NamedBasesScope):
            all_links = [item for item in all_links if item["base_id"] in scope.base_ids]
        if not person:
            all_links = [item for item in all_links if not item["marked"]]
        shown, more = first_links(card_id, all_links)
        seen |= {link["card_id"]: (link["base_id"], link["audience"]) for link in shown}
        shown = [
            {key: value for key, value in link.items() if key not in _INTERNAL} for link in shown
        ]
        views[card_id] = {"relations": shown, **({"more_relations": more} if more else {})}
    others = {card_id: base for card_id, base in seen.items() if card_id not in card_ids}
    record_reads(storage, scope, others, "link")
    return views


__all__ = ["read_links", "record_read", "record_reads"]
