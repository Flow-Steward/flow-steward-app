"""What a draft still has to settle about the file it was filled from (ADR 0086 §6).

A file of prepared cards is published whole or not at all. Its good lines are cards of the
draft; the others are kept here with their errors, and nothing is published until each has
been sent again or left out. The file itself is not kept.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from core.application.knowledge_base.models import conflict
from core.application.knowledge_base.storage import KnowledgeStorage, Row

#: Titles of cards given as examples of a longer list.
SHOWN_CARDS = 20


@dataclass(frozen=True, slots=True)
class Batch:
    last_line: int = 0
    unchanged: int = 0
    exported_on: str = ""
    #: Lines that are not in the draft: line, card_id, card_key, type_id, title and errors.
    problems: tuple[dict[str, Any], ...] = ()
    #: Published cards of the same types that no line names. They stay as they are.
    missing: frozenset[str] = frozenset()
    #: Cards published after the date of the file.
    newer: frozenset[str] = field(default_factory=frozenset)

    def stored(self) -> dict[str, Any]:
        return {
            "last_line": self.last_line,
            "unchanged": self.unchanged,
            "exported_on": self.exported_on or None,
            "problems": sorted(self.problems, key=lambda item: item["line"]),
            "missing": sorted(self.missing),
            "newer": sorted(self.newer),
        }


def _day(value: date | str | None) -> str:
    return value.isoformat() if isinstance(value, date) else str(value or "")


def load_batch(storage: KnowledgeStorage, draft_id: str | None) -> Batch | None:
    row = storage.batch(draft_id) if draft_id else None
    if row is None:
        return None
    return Batch(
        last_line=int(row["last_line"]),
        unchanged=int(row["unchanged"]),
        exported_on=_day(row["exported_on"]),
        problems=tuple(row["problems_jsonb"]),
        missing=frozenset(row["missing_jsonb"]),
        newer=frozenset(row["newer_jsonb"]),
    )


def without_lines(batch: Batch, lines: Collection[int]) -> Batch:
    return replace(
        batch, problems=tuple(item for item in batch.problems if item["line"] not in lines)
    )


def settle_cards(storage: KnowledgeStorage, draft_id: str, saved: Sequence[Row]) -> None:
    """A card saved into the draft by hand answers the line of the same key."""
    batch = load_batch(storage, draft_id)
    if batch is None or not batch.problems:
        return
    keys = {str(row["card_key"]) for row in saved}
    left = tuple(item for item in batch.problems if item["card_key"] not in keys)
    if len(left) != len(batch.problems):
        storage.put_batch(draft_id, replace(batch, problems=left).stored())


def _older(batch: Batch, rows: Sequence[Row]) -> int:
    return sum(str(row["card_id"]) in batch.newer for row in rows)


def check_batch(
    storage: KnowledgeStorage, draft_id: str, rows: Sequence[Row], *, older_confirmed: bool
) -> None:
    """Refuse to publish a file in part, and an old one without a person's word."""
    batch = load_batch(storage, draft_id)
    if batch is None:
        return
    if batch.problems:
        count = len(batch.problems)
        raise conflict(
            f"{count} lines of the file have errors. Correct them or leave them out: the file "
            "is published as a whole",
            "knowledge_batch_has_errors",
            lines=[item["line"] for item in batch.problems[:100]],
            count=count,
        )
    older = _older(batch, rows)
    if older and not older_confirmed:
        raise conflict(
            f"The data in the file is from {batch.exported_on}, and {older} of its cards were "
            "changed later. A person has to confirm in the interface that the file is right",
            "knowledge_batch_older",
            exported_on=batch.exported_on,
            cards=older,
        )


def batch_view(
    storage: KnowledgeStorage, account_id: str, batch: Batch | None, rows: Sequence[Row]
) -> dict[str, Any] | None:
    """What the reviewer of the draft reads about the file."""
    if batch is None:
        return None
    missing: Mapping[str, Row] = storage.cards_by_id(account_id, sorted(batch.missing)[:200])
    titles = sorted(
        (str(card["title"] or card["card_key"]), card_id)
        for card_id, card in missing.items()
        if card["published_revision"]
    )
    return {
        "unchanged": batch.unchanged,
        "exported_on": batch.exported_on,
        "problems": [
            {key: item[key] for key in ("line", "card_key", "title", "errors")}
            for item in batch.problems
        ],
        "missing_count": len(batch.missing),
        "missing": [{"card_id": key, "title": title} for title, key in titles[:SHOWN_CARDS]],
        "older_cards": _older(batch, rows),
    }


__all__ = [
    "Batch",
    "batch_view",
    "check_batch",
    "load_batch",
    "settle_cards",
    "without_lines",
]
