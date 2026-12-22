"""Keep the searchable text of published cards, and nothing else, up to date."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.application.knowledge_base.chunking import card_passages
from core.application.knowledge_base.models import LANGUAGES
from core.application.knowledge_base.schema import CardType, TypeSet
from core.application.knowledge_base.storage import KnowledgeStorage
from core.application.knowledge_base.system_cards import is_marked, standard_lines


def index_card(
    storage: KnowledgeStorage,
    *,
    base_id: str,
    language: str,
    card_id: str,
    card_key: str,
    revision: int,
    content: Mapping[str, Any],
    card_type: CardType | None,
    fields: Mapping[str, Any],
    standard: Mapping[str, Any],
) -> None:
    """Replace the card's passages in the publishing transaction, so that word search is
    never behind. Vectors follow in the background. A card whose subject is gone from the
    system has none until its owner decides."""
    lines = standard_lines(standard, searched=True)
    storage.replace_passages(
        base_id=base_id,
        card_id=card_id,
        revision=revision,
        language=LANGUAGES[language],
        passages=[]
        if is_marked(standard)
        else card_passages(content, card_key, card_type, fields, lines),
    )


def reindex_base(
    storage: KnowledgeStorage, base_id: str, language: str, *, type_id: str | None = None
) -> None:
    """All cards of the base, or those of one type. A passage whose text did not change
    keeps its vector."""
    types = TypeSet(storage.types(base_id))
    for row in storage.published(base_id, type_id):
        index_card(
            storage,
            base_id=base_id,
            language=language,
            card_id=str(row["card_id"]),
            card_key=str(row["card_key"]),
            revision=int(row["revision"]),
            content=row["content_jsonb"],
            card_type=types.get(row["type_id"]),
            fields=row["fields_jsonb"],
            standard=row["standard_jsonb"],
        )


__all__ = ["index_card", "reindex_base"]
