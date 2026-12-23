"""A newer version of an original that left cards as they were (ADR 0086 §5).

The text of such a card is not published again. Only its reference moves, to the version that
is there now and to the place of its row in it, so that the card does not count as made from
an older file and that file can be removed.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from core.application.knowledge_base.models import file_references
from core.application.knowledge_base.storage import KnowledgeStorage, Row

Sources = Sequence[Mapping[str, Any]]


def with_newer(sources: Sources, original: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    """The sources with the newer version of the same file, or None when nothing moves."""
    moved = [dict(source) for source in sources]
    for source in moved:
        if str(source.get("file_id") or "") != original["file_id"]:
            continue
        if int(source.get("version") or 0) > int(original["version"]):
            return None
        before = dict(source)
        for part in ("row", "page", "sheet"):
            source.pop(part, None)
        source.update(original)
        return moved if source != before else None
    return None


def _goes_back(before: Sources, now: Sources) -> bool:
    """A file loaded later was published first: its version is the newer one."""
    published = dict(file_references(before))
    return any(published.get(file, 0) > version for file, version in file_references(now))


def store_sources(storage: KnowledgeStorage, moved: Sequence[tuple[Row, Sources]]) -> None:
    """Move the references of published revisions, unless they would go back."""
    changed = [
        (str(row["card_id"]), int(row["revision"]), list(sources))
        for row, sources in moved
        if list(sources) != (row["content_jsonb"].get("sources") or [])
        and not _goes_back(row["content_jsonb"].get("sources") or (), sources)
    ]
    if changed:
        storage.move_sources(changed)
        storage.set_revision_files(
            [(card, revision, file_references(sources)) for card, revision, sources in changed]
        )


def move_originals(
    storage: KnowledgeStorage, base: Row, moved: Mapping[str, Mapping[str, Any]]
) -> None:
    """``moved`` says by card where its unchanged row is in the newer original."""
    if not moved:
        return
    # A version that nothing used for a long time is removed; its reference stays where it was.
    files = storage.file_versions(str(base["id"]), {item["file_id"] for item in moved.values()})
    stored = {(row["file_id"], int(row["version"])) for row in files}
    published = storage.revisions_of(
        {
            card_id: int(card["published_revision"])
            for card_id, card in storage.cards_by_id(str(base["account_id"]), set(moved)).items()
            if card["published_revision"]
        }
    )
    found = []
    for card_id, row in published.items():
        original = moved[card_id]
        sources = with_newer(row["content_jsonb"].get("sources") or (), original)
        if sources and (original["file_id"], int(original["version"])) in stored:
            found.append((row, sources))
    store_sources(storage, found)


__all__ = ["move_originals", "store_sources", "with_newer"]
