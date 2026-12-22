"""Links that follow from data and that nobody writes by hand (ADR 0086 §10).

Which screw mostly goes with a board, which walks are chosen in tours for older people: a
query of the company counts it, and only pairs of cards with a strength and a number of
cases come here. What was counted, this module does not know. A set is replaced as a whole;
it makes no revision of a card and never touches the links that people wrote.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NoReturn

from core.application.knowledge_base.access import (
    MANAGE_PERMISSION,
    Action,
    readable_audiences,
    require_permission,
)
from core.application.knowledge_base.bases import actor_of, is_manager, open_base
from core.application.knowledge_base.models import FieldError, is_uuid, validation_failed
from core.application.knowledge_base.narrowing import LinkedTo
from core.application.knowledge_base.read_log import record_reads
from core.application.knowledge_base.relation_kinds import (
    KindSet,
    RelationKind,
    list_kinds,
    open_kinds,
)
from core.application.knowledge_base.relations import LINKS_SHOWN, card_path
from core.application.knowledge_base.run_access import NamedBasesScope, RunScope
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.errors import ServiceForbiddenError, ServiceNotFoundError
from core.application.management.scope import ScopeContext

#: The strongest links of one kind that a card keeps in one set.
LINKS_PER_CARD = 20
#: One set of a workflow, and one that an assistant sends word by word.
MAX_LINKS = 50_000
MAX_SENT = 1_000
MAX_NOTE = 2_000
#: What an administrator sees of a waiting set.
_EXAMPLES = 10
_KEYS_SHOWN = 20
ASSISTANT = "assistant"
PARTS = ("from", "to", "strength", "cases")


@dataclass(frozen=True, slots=True)
class Pair:
    source: str
    target: str
    strength: float
    cases: int


def _refuse(
    path: str, code: str, message: str, *, reason: str = "knowledge_links_invalid"
) -> NoReturn:
    raise validation_failed([FieldError(path, code, message)], code=reason)


def _number(value: Any, path: str) -> float:
    try:
        number = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        number = math.nan
    if not math.isfinite(number):
        _refuse(path, "invalid", "A number is expected")
    return number


def read_pairs(rows: Any, most: int) -> list[Pair]:
    """The pairs as card keys. A row without a key or a number is a mistake of the query, so
    it stops the whole set."""
    if not isinstance(rows, (list, tuple)):
        _refuse("links", "invalid", "The links are not a list of rows")
    if not rows:
        message = "There are no links, so nothing was changed. Check where they are counted"
        _refuse("links", "empty", message, reason="knowledge_source_empty")
    if len(rows) > most:
        _refuse("links", "too_many", f"At most {most} links in one set")
    pairs: dict[tuple[str, str], Pair] = {}
    for index, row in enumerate(rows):
        path = f"links[{index}]"
        if not isinstance(row, Mapping):
            _refuse(path, "invalid", f"A link has {', '.join(PARTS)}")
        ends = [
            str(row.get(name) if row.get(name) is not None else "").strip() for name in PARTS[:2]
        ]
        for name, key in zip(PARTS[:2], ends, strict=True):
            if not key:
                _refuse(f"{path}.{name}", "required", "Name the card by its key")
        cases = _number(row.get("cases"), f"{path}.cases")
        if cases < 1 or cases != int(cases):
            _refuse(f"{path}.cases", "invalid", "The number of cases is a whole number from 1")
        pair = Pair(ends[0], ends[1], _number(row.get("strength"), f"{path}.strength"), int(cases))
        if (pair.source, pair.target) in pairs:
            message = f"The pair “{pair.source}” and “{pair.target}” is there twice"
            _refuse(path, "repeated", message)
        pairs[pair.source, pair.target] = pair
    return list(pairs.values())


def _once(pairs: Collection[Pair], kind: RelationKind) -> list[Pair]:
    """A link that reads the same from both cards is kept once, whichever way it came."""
    if kind.reverse_name:
        return list(pairs)
    kept: dict[frozenset[str], Pair] = {}
    for pair in pairs:
        ends = frozenset((pair.source, pair.target))
        if ends not in kept or pair.strength > kept[ends].strength:
            kept[ends] = pair
    return list(kept.values())


def _strongest(pairs: Collection[Pair], kind: RelationKind) -> list[Pair]:
    """Every card keeps its own strongest links. A popular card at the other end may be led
    to by more; where both ends read the same, a link stays when either of them keeps it."""
    kept: list[Pair] = []
    taken: Counter[str] = Counter()
    for pair in sorted(pairs, key=lambda p: (-p.strength, -p.cases, p.source, p.target)):
        ends = (pair.source,) if kind.reverse_name else (pair.source, pair.target)
        if any(taken[end] < LINKS_PER_CARD for end in ends):
            kept.append(pair)
        taken.update(ends)
    return kept


def _between_cards(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    kinds: KindSet,
    kind: RelationKind,
    bases: tuple[str, str],
    pairs: Sequence[Pair],
    least: float = -math.inf,
) -> tuple[list[Pair], dict[str, Any]]:
    """The pairs by card ID, and what was left out of them."""
    strong = [pair for pair in pairs if pair.strength >= least]
    ids: list[dict[str, str]] = []
    for base_id, keys in zip(
        bases, ({p.source for p in strong}, {p.target for p in strong}), strict=True
    ):
        found = storage.cards_by_key(base_id, keys)
        ids.append({key: str(row["id"]) for key, row in found.items()})

    def with_itself(pair: Pair) -> bool:
        """How a plain query counts the cases of one card. In two bases one key may name
        two cards, which may be linked."""
        known = pair.source in ids[0] and pair.target in ids[1]
        return pair.source == pair.target and (bases[0] == bases[1] or not known)

    weak, pairs = len(pairs) - len(strong), [pair for pair in strong if not with_itself(pair)]
    if not pairs:
        message = "No pair is left: every one is a card with itself or weaker than asked"
        _refuse("links", "empty", message, reason="knowledge_source_empty")
    unknown = {p.source for p in pairs} - set(ids[0]) | {p.target for p in pairs} - set(ids[1])
    known = [
        Pair(ids[0][p.source], ids[1][p.target], p.strength, p.cases)
        for p in pairs
        if p.source in ids[0] and p.target in ids[1]
    ]
    wanted = kinds.ends(kind)
    if any(wanted):
        types = storage.card_types(
            str(scope.account_id), {card for pair in known for card in (pair.source, pair.target)}
        )

        def fits(pair: Pair) -> bool:
            ends = (pair.source, pair.target)
            return all(
                not allowed or types.get(card) in allowed
                for card, allowed in zip(ends, wanted, strict=True)
            )

        fitting = [pair for pair in known if fits(pair)]
    else:
        fitting = known
    different = _once([pair for pair in fitting if pair.source != pair.target], kind)
    kept = _strongest(different, kind)
    counts = {
        "links": len(kept),
        "cards": len({pair.source for pair in kept}),
        # Pairs whose card is not in the base, and those of a type the kind does not connect.
        "unknown": len(pairs) - len(known),
        "wrong_type": len(known) - len(fitting),
        # Weaker than asked, or than the twenty a card keeps.
        "weaker": weak + len(different) - len(kept),
    }
    if not kept:
        examples = ", ".join(sorted(unknown)[:3])
        message = "None of these links is between two cards that exist" + (
            f". Unknown keys: {examples}" if examples else " and that this kind connects"
        )
        _refuse("links", "not_found", message, reason="knowledge_links_unknown")
    return kept, {**counts, "unknown_keys": sorted(unknown)[:_KEYS_SHOWN]}


def _open_second(storage: KnowledgeStorage, scope: ScopeContext, base_id: str) -> None:
    """The other card may be in a base that the run reads or updates."""
    try:
        open_base(storage, scope, base_id, Action.READ)
    except ServiceForbiddenError:
        if not isinstance(scope, RunScope):
            raise
        open_base(storage, scope, base_id, Action.PUBLISH)


def _kind(kinds: KindSet, name: Any) -> RelationKind:
    kind = kinds.find(str(name or "")) if name else None
    if kind is None:
        message = f"There is no such kind of link. Kinds: {kinds.names()}"
        _refuse("link_kind", "not_found", message)
    return kind


def save_links(
    session: StorageSession, scope: RunScope, bases: Sequence[str], request: Mapping[str, Any]
) -> dict[str, Any]:
    """Put the pairs in the place of what this workflow counted before for the same kind and
    the same bases. Readers see the old set or the new one."""
    if request.get("incomplete"):
        message = "The source gave only a part of the links, so nothing was changed"
        _refuse("links", "incomplete", message, reason="knowledge_source_incomplete")
    pairs = read_pairs(request.get("links"), MAX_LINKS)
    least = request.get("min_strength")
    least = -math.inf if least in (None, "") else _number(least, "min_strength")
    with session() as storage:
        first, second = bases[0], bases[-1]
        open_base(storage, scope, first, Action.PUBLISH)
        _open_second(storage, scope, second)
        kinds = open_kinds(storage, scope, lock="share")
        kind = _kind(kinds, request.get("link_kind"))
        kept, counts = _between_cards(storage, scope, kinds, kind, (first, second), pairs, least)
        saved = storage.replace_computed_set(
            {
                "account_id": str(scope.account_id),
                "base_id": first,
                "to_base_id": second,
                "kind": kind.id,
                "source": f"workflow:{scope.run.workflow_id}",
                "status": "active",
                "author": actor_of(scope)[1],
                "note": "",
                "counts": counts,
            },
            [(pair.source, pair.target, pair.strength, pair.cases) for pair in kept],
        )
    return {
        "status": "saved",
        "base_id": first,
        "to_base_id": second,
        "kind": kind.id,
        "kind_name": kind.name,
        "calculated_at": saved["calculated_at"],
        "counts": {key: value for key, value in counts.items() if key != "unknown_keys"},
        "unknown_keys": counts["unknown_keys"],
    }


# -- counted by an assistant ---------------------------------------------------------------


def propose_links(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    *,
    kind: str,
    links: Any,
    to_base_id: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Keep a set until an administrator confirms it. The same person's next set of the kind
    for the same bases takes its place."""
    pairs = read_pairs(links, MAX_SENT)
    text = str(note or "").strip()
    if not text or len(text) > MAX_NOTE:
        message = f"Say in up to {MAX_NOTE} characters what was counted, from which data"
        _refuse("note", "required", message)
    second = to_base_id or base_id
    with session() as storage:
        open_base(storage, scope, base_id, Action.WRITE_DRAFT)
        _open_second(storage, scope, second)
        kinds = open_kinds(storage, scope, lock="share")
        found = _kind(kinds, kind)
        kept, counts = _between_cards(storage, scope, kinds, found, (base_id, second), pairs)
        saved = storage.replace_computed_set(
            {
                "account_id": str(scope.account_id),
                "base_id": base_id,
                "to_base_id": second,
                "kind": found.id,
                "source": ASSISTANT,
                "status": "waiting",
                "author": actor_of(scope)[1],
                "note": text,
                "counts": counts,
            },
            [(pair.source, pair.target, pair.strength, pair.cases) for pair in kept],
        )
    return {
        "set_id": saved["id"],
        "status": "waiting",
        "kind": found.id,
        "kind_name": found.name,
        "counts": {key: value for key, value in counts.items() if key != "unknown_keys"},
        "unknown_keys": counts["unknown_keys"],
    }


def _set_view(row: Row, kinds: KindSet) -> dict[str, Any]:
    names = ("id", "base_id", "base_name", "to_base_id", "to_base_name", "status", "author")
    source = str(row["source"])
    return {
        **{name: row[name] for name in names},
        "kind": row["kind"],
        "relation": kinds.get(row["kind"]).reads(reverse=False),
        "workflow_id": source.removeprefix("workflow:") if source != ASSISTANT else "",
        "workflow_name": row["workflow_name"] or "",
        "note": row["note"],
        "counts": row["counts_jsonb"],
        "calculated_at": row["calculated_at"],
    }


def computed_sets(
    storage: KnowledgeStorage, scope: ScopeContext, kinds: KindSet, *, status: str
) -> list[dict[str, Any]]:
    """The sets of the account, for its administrator; a waiting one with examples."""
    views = []
    for row in storage.computed_sets(str(scope.account_id), status=status):
        view = _set_view(row, kinds)
        if status == "waiting":
            view["links"] = storage.computed_examples(row["id"], _EXAMPLES)
        views.append(view)
    return views


def _own_set(storage: KnowledgeStorage, scope: ScopeContext, set_id: str) -> Row:
    require_permission(scope, MANAGE_PERMISSION)
    rows = storage.computed_sets(str(scope.account_id), lock=True) if is_uuid(set_id) else []
    row = next((row for row in rows if row["id"] == set_id), None)
    if row is None:
        message = "These links are no longer here"
        raise ServiceNotFoundError(
            message, payload={"error": message, "code": "knowledge_links_not_found"}
        )
    return row


def _audit(storage: KnowledgeStorage, scope: ScopeContext, command: str, row: Row) -> None:
    storage.audit(
        account_id=str(scope.account_id),
        command=command,
        actor=actor_of(scope),
        target={"base_id": row["base_id"], "to_base_id": row["to_base_id"]},
        payload={"kind": row["kind"], "source": row["source"], "author": row["author"]},
    )


def confirm_links(session: StorageSession, scope: ScopeContext, set_id: str) -> dict[str, Any]:
    """What an assistant counted becomes visible, in the place of what one counted before."""
    with session() as storage:
        row = _own_set(storage, scope, set_id)
        if row["status"] == "waiting":
            open_base(storage, scope, row["base_id"], Action.PUBLISH)
            storage.activate_computed_set(set_id)
            _audit(storage, scope, "confirm_computed_links", row)
    return {"id": set_id, "status": "active"}


def delete_links(session: StorageSession, scope: ScopeContext, set_id: str) -> dict[str, Any]:
    """Take a counted set away. The next run of its workflow brings it back."""
    with session() as storage:
        row = _own_set(storage, scope, set_id)
        storage.delete_computed_set(set_id)
        _audit(storage, scope, "delete_computed_links", row)
    return {"id": set_id, "deleted": True}


# -- on a card -----------------------------------------------------------------------------


def computed_links(
    storage: KnowledgeStorage, scope: ScopeContext, kinds: KindSet, card_id: str
) -> list[dict[str, Any]]:
    """What the data links to a card, strongest first: one group for each way of reading a
    kind and each base, with its total and the list that has them all."""
    same = [kind.id for kind in kinds.open() if not kind.reverse_name]
    rows = storage.computed_links_of(
        str(scope.account_id),
        readable_audiences(scope),
        card_id,
        same_both_ways=same,
        base_ids=sorted(scope.base_ids) if isinstance(scope, NamedBasesScope) else None,
        marked=actor_of(scope)[0] == "human",
        limit=LINKS_SHOWN,
    )
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    seen: dict[str, tuple[str, str]] = {}
    for row in rows:
        kind = kinds.get(row["kind"])
        step = f"{row['kind']}:{row['direction']}" if row["direction"] else row["kind"]
        group = groups.setdefault(
            (step, row["base_id"]),
            {
                "relation": kind.reads(reverse=row["direction"] == "in"),
                "kind": row["kind"],
                "kind_name": kind.name,
                "base_id": row["base_id"],
                "base_name": row["base_name"],
                "total": int(row["total"]),
                "calculated_at": row["calculated_at"],
                "linked_to": {"card_id": card_id, "kinds": [step], "hops": 1},
                "cards": [],
            },
        )
        group["calculated_at"] = min(group["calculated_at"], row["calculated_at"])
        seen[row["card_id"]] = (row["base_id"], row["audience"])
        group["cards"].append(
            {
                "card_id": row["card_id"],
                "title": row["title"],
                "strength": row["strength"],
                "cases": row["cases"],
                "path": card_path(row["base_id"], row["card_id"], int(row["revision"])),
            }
        )
    record_reads(storage, scope, seen, "link")
    return list(groups.values())


def link_facts(
    storage: KnowledgeStorage, scope: ScopeContext, linked: LinkedTo | None, card_ids: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """For a list of cards one link away: how strong a counted link is, and from how many
    cases. A link that a person wrote has no such numbers."""
    if linked is None or len(linked.steps) != 1 or not card_ids:
        return {}
    [step] = linked.steps
    rows = storage.computed_facts(
        str(scope.account_id), linked.card_id, card_ids, kind=step.kind, reverse=step.reverse
    )
    names = ("strength", "cases", "calculated_at")
    return {row["card_id"]: {"computed_link": {name: row[name] for name in names}} for row in rows}


def kinds_with_computed(session: StorageSession, scope: ScopeContext) -> dict[str, Any]:
    """The kinds of links, and for an administrator the sets that were counted."""
    view = list_kinds(session, scope)
    if is_manager(scope):
        with session() as storage:
            kinds = open_kinds(storage, scope)
            view["computed_links"] = computed_sets(storage, scope, kinds, status="active")
    return view


__all__ = [
    "ASSISTANT",
    "LINKS_PER_CARD",
    "MAX_LINKS",
    "MAX_NOTE",
    "MAX_SENT",
    "computed_links",
    "computed_sets",
    "confirm_links",
    "delete_links",
    "kinds_with_computed",
    "link_facts",
    "propose_links",
    "read_pairs",
    "save_links",
]
