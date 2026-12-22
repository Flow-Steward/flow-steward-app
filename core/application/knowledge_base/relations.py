"""Cards linked to a card, with the name of the link (ADR 0086 §10).

Relation rows are the source of truth. Both ends of a link are checked, so a card in a
base the reader cannot open is neither returned nor hinted at.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any

from core.application.knowledge_base.relation_kinds import KindSet
from core.application.knowledge_base.storage import KnowledgeStorage, Row

#: How many links of one kind a card is shown with; the list has them all.
LINKS_SHOWN = 10


def card_path(base_id: str, card_id: str, revision: int) -> str:
    """The page of one revision; the interface says when it was replaced."""
    return f"/knowledge/{base_id}/cards/{card_id}?revision={revision}"


def linked_cards(
    storage: KnowledgeStorage, account_id: str, audiences: Collection[str], card_ids: Sequence[str]
) -> dict[str, list[dict[str, Any]]]:
    """For each card, the cards one link away that the reader may open, kind by kind."""
    linked: dict[str, list[dict[str, Any]]] = {card_id: [] for card_id in card_ids}
    rows = storage.relations(account_id, set(card_ids))
    kinds = KindSet(storage.relation_kinds(account_id)) if rows else KindSet(())
    for row in rows:
        if row["source_audience"] not in audiences or row["target_audience"] not in audiences:
            continue
        for near, far in (("source", "target"), ("target", "source")):
            card_id = str(row[f"{near}_card_id"])
            if card_id in linked:
                linked[card_id].append(_view(row, far, kinds))
    for links in linked.values():
        links.sort(key=lambda link: (link["relation"], link["title"].lower(), link["card_id"]))
    return linked


def _view(row: Row, end: str, kinds: KindSet) -> dict[str, Any]:
    base_id, card_id = str(row[f"{end}_base_id"]), str(row[f"{end}_card_id"])
    revision, reverse = int(row[f"{end}_revision"]), end == "source"
    kind = kinds.get(row["kind"])
    direction = "in" if reverse else "out"
    return {
        "relation": kind.reads(reverse=reverse),
        "kind": row["kind"],
        "kind_name": kind.name,
        # "out" for a link this card has itself, "in" for one that leads to it.
        "direction": direction,
        # What a list is asked for; a kind that reads the same from both cards goes both ways.
        "step": f"{row['kind']}:{direction}" if kind.reverse_name else row["kind"],
        "card_id": card_id,
        "base_id": base_id,
        "base_name": row[f"{end}_base_name"],
        "title": row[f"{end}_title"],
        "revision": revision,
        "audience": row[f"{end}_audience"],
        "marked": bool(row.get(f"{end}_marked")),
        "path": card_path(base_id, card_id, revision),
    }


def first_links(
    card_id: str, links: Sequence[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The first links of each kind, and for a kind with more of them the lists that have
    them all: one for each base, ready to be asked for."""
    shown: list[dict[str, Any]] = []
    groups: dict[str, list[dict[str, Any]]] = {}
    for link in links:
        groups.setdefault(link["step"], []).append(link)
    more = []
    for step, group in groups.items():
        shown += group[:LINKS_SHOWN]
        if len(group) <= LINKS_SHOWN:
            continue
        bases: dict[str, dict[str, Any]] = {}
        for link in group:
            entry = bases.setdefault(
                link["base_id"],
                {
                    "relation": link["relation"],
                    "base_id": link["base_id"],
                    "base_name": link["base_name"],
                    "total": 0,
                    "linked_to": {"card_id": card_id, "kinds": [step], "hops": 1},
                },
            )
            entry["total"] += 1
        more += bases.values()
    return shown, more


__all__ = ["LINKS_SHOWN", "card_path", "first_links", "linked_cards"]
