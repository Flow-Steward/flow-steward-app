"""Cards like a card: similar goods, cases or articles (ADR 0086 §10).

The vectors stored for search are compared, so nothing is sent to the provider. A card is
compared with the cards of its own type in its own base, unless the caller names others.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from core.application.knowledge_base.access import (
    READ_PERMISSION,
    Action,
    readable_audiences,
    require_permission,
)
from core.application.knowledge_base.bases import open_base
from core.application.knowledge_base.models import is_uuid
from core.application.knowledge_base.narrowing import SEARCH_FILTERS, parse_filter
from core.application.knowledge_base.queries import card_not_found, today
from core.application.knowledge_base.schema import TypeSet
from core.application.knowledge_base.search import (
    DEFAULT_RESULTS,
    MAX_RESULTS,
    bases_in_project,
    open_hits,
    search_warnings,
)
from core.application.knowledge_base.semantic import SemanticState
from core.application.knowledge_base.storage import StorageSession
from core.application.knowledge_base.system_cards import is_marked
from core.application.management.scope import ScopeContext

#: Texts of one type are all somewhat alike, so more is asked than of an answer.
MIN_SIMILARITY = 0.5


def similar_cards(
    session: StorageSession,
    scope: ScopeContext,
    card_id: str,
    *,
    base_ids: Sequence[str] = (),
    project_id: str = "",
    filters: Mapping[str, Any] | None = None,
    limit: int = DEFAULT_RESULTS,
    most: int = MAX_RESULTS,
    how: str = "similar",
) -> dict[str, Any]:
    """The published cards most like ``card_id``, the nearest first, without the card itself."""
    require_permission(scope, READ_PERMISSION)
    account_id, audiences = str(scope.account_id), readable_audiences(scope)
    size = max(1, min(int(limit), most))
    with session() as storage:
        found = (
            storage.published_cards(account_id, audiences, [card_id]) if is_uuid(card_id) else {}
        )
        card = found.get(card_id)
        if card is None:
            raise card_not_found()
        open_base(storage, scope, card["base_id"], Action.READ)
        for base_id in base_ids:
            open_base(storage, scope, base_id, Action.READ)
        named = set(base_ids) or None
        if project_id:
            named = bases_in_project(storage, scope, project_id, named)
        named = named or {card["base_id"]}
        types = TypeSet(storage.readable_types(account_id, audiences, named | {card["base_id"]}))
        narrow, _type = parse_filter(filters or {}, types, today=today(), names=SEARCH_FILTERS)
        own = types.get(card["type_id"])
        if own and not narrow.type_ids and not narrow.standard_type:
            # Another base has a type of its own for the same things, by the same name.
            alike = [item.id for item in types.find(own.name) if item.base_id in named]
            narrow = replace(narrow, type_ids=tuple(sorted(alike)))
        vector = storage.card_vector(card_id)
        near = (
            storage.search_vectors(
                account_id=account_id,
                audiences=audiences,
                base_ids=named,
                vector=vector,
                min_similarity=MIN_SIMILARITY,
                narrow=narrow,
                limit=size + 1,
            )
            if vector
            else []
        )
        near = [row for row in near if row["card_id"] != card_id][:size]
        hits = open_hits(storage, scope, [row["card_id"] for row in near], how)
    likeness = {row["card_id"]: round(float(row["similarity"]), 3) for row in near}
    results = [
        {**hit, "similarity": likeness[hit["card_id"]]}
        for hit in hits.view(types, {row["card_id"]: row["ordinal"] for row in near})
        if not is_marked(hits.cards[hit["card_id"]]["standard_jsonb"])
    ]
    return {
        "status": "found" if results else "not_found",
        "similar_to": {"card_id": card_id, "title": card["content_jsonb"]["title"]},
        "results": results,
        # Without a vector of its own the card cannot be compared yet.
        "semantic_search": (SemanticState.ON if vector else SemanticState.UNAVAILABLE).value,
        "warnings": [] if vector else search_warnings("semantic_indexing"),
    }


__all__ = ["MIN_SIMILARITY", "similar_cards"]
