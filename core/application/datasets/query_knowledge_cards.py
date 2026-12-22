"""The knowledge cards a saved query relies on, and whether they changed since.

A query that counts arrivals follows a definition somebody wrote. The version keeps the
cards and their revisions; when one of them is published again or withdrawn, the query is
marked "check this". Nothing is stopped and nothing is rewritten.
"""

from __future__ import annotations

from typing import Any

from core.application.datasets.query_versions import normalize_knowledge_cards
from core.application.datasets.saved_query_errors import SavedQueryContractError
from core.application.knowledge_base.access import READ_PERMISSION, holds, readable_audiences
from core.application.knowledge_base.postgres import postgres_session
from core.application.knowledge_base.relations import card_path
from core.application.management.scope import ScopeContext


def _rows(db: Any, scope: ScopeContext, card_ids: set[str]) -> dict[str, dict[str, Any]]:
    """The cards the caller may read; every other one looks as if it did not exist."""
    if not card_ids or not holds(scope, READ_PERMISSION):
        return {}
    with postgres_session(lambda: db)() as storage:
        rows = storage.cards_by_id(str(scope.account_id), card_ids)
    audiences = readable_audiences(scope)
    return {key: dict(row) for key, row in rows.items() if row["audience"] in audiences}


def chosen_cards(db: Any, scope: ScopeContext, raw: Any) -> list[dict[str, Any]]:
    """The cards named in a save, each with the revision the author read."""
    if not raw:
        return []
    named = [dict(card) if isinstance(card, dict) else {} for card in raw]
    # A card without a revision means its present one.
    checked = normalize_knowledge_cards([{"revision": 1, **card} for card in named])
    rows = _rows(db, scope, {card["card_id"] for card in checked})
    given = {str(card.get("card_id") or "").lower(): card.get("revision") for card in named}
    cards = []
    for index, card in enumerate(checked):
        row = rows.get(card["card_id"])
        if row is None or row["published_revision"] is None or row["base_id"] != card["base_id"]:
            raise SavedQueryContractError(
                "saved_query_knowledge_card_unknown",
                f"knowledge_cards.{index}",
                f"There is no published knowledge card {card['card_id']} in this knowledge base",
            )
        if not given.get(card["card_id"]):
            card["revision"] = int(row["published_revision"])
        cards.append(card)
    return cards


def with_card_states(
    db: Any, scope: ScopeContext, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Each row with ``knowledge_cards`` described and ``needs_check`` set."""
    wanted = {card["card_id"] for row in rows for card in row.get("knowledge_cards_jsonb") or []}
    known = _rows(db, scope, wanted)
    result = []
    for row in rows:
        cards = [_state(card, known) for card in row.get("knowledge_cards_jsonb") or []]
        needs_check = any(card["status"] != "current" for card in cards)
        result.append({**row, "knowledge_cards": cards, "needs_check": needs_check})
    return result


def _state(card: dict[str, Any], known: dict[str, dict[str, Any]]) -> dict[str, Any]:
    row = known.get(card["card_id"])
    current = row["published_revision"] if row else None
    if row is None or current is None:
        return {**card, "title": str((row or {}).get("title") or ""), "status": "withdrawn"}
    seen = int(card.get("checked_revision") or card["revision"])
    return {
        **card,
        "title": row["title"],
        "base_name": row["base_name"],
        "current_revision": int(current),
        "path": card_path(card["base_id"], card["card_id"], int(current)),
        "status": "current" if int(current) == seen else "changed",
    }


def checked_cards(
    db: Any, scope: ScopeContext, cards: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The cards after a person confirmed the query against their present text."""
    states = with_card_states(db, scope, [{"knowledge_cards_jsonb": cards}])[0]["knowledge_cards"]
    return [
        {**card, "checked_revision": state["current_revision"]}
        if state["status"] == "changed"
        else card
        for card, state in zip(cards, states, strict=True)
    ]


__all__ = ["checked_cards", "chosen_cards", "with_card_states"]
