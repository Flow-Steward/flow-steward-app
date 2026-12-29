"""Follow links from card to card (ADR 0086 §10).

Search follows them from its best hits, and a list or a search can be narrowed to the cards
linked to one card, directly or through one card between them. The links come from the graph
or from the tables, whichever is up to date, and hold identifiers only. Which cards may be
read is asked at every step, so a card the reader cannot open leads nowhere.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from core.application.knowledge_base.access import Action, readable_audiences
from core.application.knowledge_base.bases import open_base
from core.application.knowledge_base.models import FieldError, is_uuid, validation_failed
from core.application.knowledge_base.narrowing import CardFilter, LinkedTo, LinkStep
from core.application.knowledge_base.read_log import record_reads
from core.application.knowledge_base.relation_kinds import KindSet, open_kinds
from core.application.knowledge_base.relations import card_path
from core.application.knowledge_base.run_access import NamedBasesScope
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.scope import ScopeContext

MAX_HOPS = 2
#: In the place of a kind: links of all kinds, at this step.
ANY_KIND = "*"
#: How many cards are offered while a link is written.
TARGETS = 20
#: ``part_of:in`` follows only the links that lead to the card, ``part_of:out`` only its own.
_DIRECTIONS = {"in": True, "out": False}


def _step(text: str, kinds: KindSet) -> LinkStep | None:
    name, separator, direction = text.rpartition(":")
    if not separator or direction not in _DIRECTIONS:
        name, direction = text, ""
    if name == ANY_KIND:
        return LinkStep("", _DIRECTIONS.get(direction))
    kind = kinds.find(name)
    return LinkStep(kind.id, _DIRECTIONS.get(direction)) if kind else None


def parse_linked_to(raw: Mapping[str, Any], kinds: KindSet) -> LinkedTo:
    errors = [
        FieldError(f"linked_to.{name}", "unknown_field", "Name card_id, kinds and hops")
        for name in sorted(set(raw) - {"card_id", "kinds", "hops"})
    ]
    card_id = str(raw.get("card_id") or "").strip()
    if not is_uuid(card_id):
        errors.append(FieldError("linked_to.card_id", "required", "The ID of a card is expected"))
    hops = str(raw.get("hops") or 1)
    if hops not in {str(number + 1) for number in range(MAX_HOPS)}:
        errors.append(FieldError("linked_to.hops", "invalid", f"1 to {MAX_HOPS} is expected"))
        hops = "1"
    named = raw.get("kinds") or ()
    named = [str(item) for item in ([named] if isinstance(named, str) else named) if item]
    if len(named) not in (0, 1, int(hops)):
        message = "Name one kind of link for every step, or one kind for each step"
        errors.append(FieldError("linked_to.kinds", "invalid", message))
    steps = []
    for index, name in enumerate(named):
        step = _step(name, kinds)
        if step is None:
            message = f"There is no such kind of link. Kinds: {kinds.names()}"
            errors.append(FieldError(f"linked_to.kinds[{index}]", "not_found", message))
        else:
            steps.append(step)
    if errors:
        raise validation_failed(errors, code="knowledge_filter_invalid")
    steps = steps or [LinkStep()]
    return LinkedTo(card_id, tuple(steps if len(steps) == int(hops) else steps * int(hops)))


def _ends(
    links: Iterable[tuple[str, str, str]], cards: Collection[str], step: LinkStep
) -> set[str]:
    """The other ends of the links that the step allows."""
    found = set()
    for source, target, kind in links:
        if step.kind and kind != step.kind:
            continue
        if source in cards and step.reverse is not True:
            found.add(target)
        if target in cards and step.reverse is not False:
            found.add(source)
    return found


def linked_ids(
    storage: KnowledgeStorage, account_id: str, audiences: Collection[str], wanted: LinkedTo
) -> tuple[str, ...]:
    """Every card at the end of the last step, except the one it started from."""
    reached = {wanted.card_id}
    for step in wanted.steps:
        # Search does not follow what was only counted; whoever asks for a link gets both.
        links = [*storage.links(account_id, reached), *storage.computed_ends(account_id, reached)]
        found = _ends(links, reached, step)
        reached = storage.readable_cards(account_id, audiences, found) if found else set()
    return tuple(sorted(reached - {wanted.card_id}))


def narrow_to_linked(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    narrow: CardFilter,
    raw: Mapping[str, Any] | None,
) -> tuple[CardFilter, Row | None]:
    """The filter that also asks for the link, and the card the links start from. A card
    the reader cannot open is answered like one that does not exist."""
    if not raw:
        return narrow, None
    account_id, audiences = str(scope.account_id), readable_audiences(scope)
    linked = parse_linked_to(raw, open_kinds(storage, scope))
    card = storage.published_cards(account_id, audiences, [linked.card_id]).get(linked.card_id)
    closed = isinstance(scope, NamedBasesScope) and card and card["base_id"] not in scope.base_ids
    if card is None or closed:
        raise validation_failed(
            [FieldError("linked_to.card_id", "not_found", "There is no such card")],
            code="knowledge_filter_invalid",
        )
    ids = linked_ids(storage, account_id, audiences, linked)
    return replace(narrow, linked=linked, card_ids=ids), card


def linked_view(linked: LinkedTo, card: Row) -> dict[str, Any]:
    """What a list says about the card its links start from."""
    names = {None: "", True: ":in", False: ":out"}
    kinds = [f"{step.kind}{names[step.reverse]}" for step in linked.steps if step.kind]
    return {
        "card_id": linked.card_id,
        "base_id": card["base_id"],
        "base_name": card["base_name"],
        "title": card["content_jsonb"]["title"],
        "path": card_path(card["base_id"], linked.card_id, int(card["revision"])),
        "kinds": list(dict.fromkeys(kinds)),
        "hops": len(linked.steps),
    }


def pointed_to(
    storage: KnowledgeStorage, account_id: str, best: Sequence[str]
) -> dict[str, list[str]]:
    """The cards one link away from the best hits, each with the hits that lead to it.
    What the best hit leads to comes first."""
    links = storage.links(account_id, best) if best else []
    pointed: dict[str, list[str]] = {}
    for card_id in best:
        for other in sorted(_ends(links, {card_id}, LinkStep())):
            pointed.setdefault(other, []).append(card_id)
    return pointed


def link_targets(
    session: StorageSession, scope: ScopeContext, base_id: str, kind: str, text: str
) -> dict[str, Any]:
    """Cards a new link of the kind may lead to, for the person who writes the card: from
    every base they read, by a part of the title."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.READ)
        kinds = open_kinds(storage, scope)
        found = kinds.find(kind)
        rows = storage.link_targets(
            str(scope.account_id),
            readable_audiences(scope),
            base_id=base_id,
            type_ids=kinds.ends(found)[1] if found else (),
            text=" ".join(text.split()),
            limit=TARGETS,
        )
        shown = {row["card_id"]: (row["base_id"], row.pop("audience")) for row in rows}
        record_reads(storage, scope, shown, "link")
    return {"cards": rows}


__all__ = [
    "link_targets",
    "linked_ids",
    "linked_view",
    "narrow_to_linked",
    "parse_linked_to",
    "pointed_to",
]
