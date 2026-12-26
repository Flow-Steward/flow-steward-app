"""Keep the searchable text of published cards, and nothing else, up to date."""

from __future__ import annotations

from collections.abc import Sequence

from core.application.knowledge_base.chunking import MAX_PASSAGE, card_passages
from core.application.knowledge_base.models import LANGUAGES
from core.application.knowledge_base.schema import TypeSet
from core.application.knowledge_base.storage import KnowledgeStorage, Row
from core.application.knowledge_base.system_cards import is_marked, standard_lines


def index_cards(
    storage: KnowledgeStorage,
    base_id: str,
    language: str,
    types: TypeSet,
    rows: Sequence[Row],
    *,
    passage_chars: int = MAX_PASSAGE,
) -> None:
    """Replace the passages of published revisions in the publishing transaction, so that
    word search is never behind. Vectors follow in the background. A card whose subject is
    gone from the system has none until its owner decides."""
    storage.replace_passages(
        base_id=base_id,
        language=LANGUAGES[language],
        cards=[
            (str(row["card_id"]), int(row["revision"]), _passages(row, types, passage_chars))
            for row in rows
        ],
    )


def _passages(row: Row, types: TypeSet, passage_chars: int) -> list[Row]:
    if is_marked(row["standard_jsonb"]):
        return []
    lines = standard_lines(row["standard_jsonb"], searched=True)
    return card_passages(
        row["content_jsonb"],
        str(row["card_key"]),
        types.get(row["type_id"]),
        row["fields_jsonb"],
        lines,
        passage_chars=passage_chars,
    )


def reindex_base(
    storage: KnowledgeStorage,
    base_id: str,
    language: str,
    *,
    type_id: str | None = None,
    passage_chars: int = MAX_PASSAGE,
) -> None:
    """All cards of the base, or those of one type. A passage whose text did not change
    keeps its vector."""
    types = TypeSet(storage.types(base_id))
    index_cards(
        storage,
        base_id,
        language,
        types,
        storage.published(base_id, type_id),
        passage_chars=passage_chars,
    )


__all__ = ["index_cards", "reindex_base"]
