"""What a draft proposes to add to the way knowledge is organised (ADR 0086 §5).

An assistant that finds no fitting kind of link or type of card sends a new one with its
draft. It stays a part of the draft, under the ID it will have, until an administrator
confirms it or picks an existing one instead, and until then what uses it is not published.
Every sort of proposal has its own section in ``knowledge_drafts.proposals_jsonb``.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import replace
from typing import Any

from core.application.knowledge_base.models import FieldError
from core.application.knowledge_base.relation_kinds import KindSet, RelationKind, read_kind
from core.application.knowledge_base.schema import (
    MAX_TYPES,
    CardType,
    TypeSet,
    load_type,
    parse_type,
)
from core.application.knowledge_base.storage import Row

RELATION_KINDS = "relation_kinds"
TYPES = "types"
MAX_PROPOSED = 10
_FIELDS = ("name", "reverse_name", "meaning")

Proposals = dict[str, list[dict[str, Any]]]


def stored_proposals(draft: Row | None) -> Proposals:
    return dict((draft or {}).get("proposals_jsonb") or {})


def _kind(item: Mapping[str, str]) -> RelationKind:
    return RelationKind(item["id"], *(item[name] for name in _FIELDS), proposed=True)


def with_proposed(kinds: KindSet, proposals: Proposals) -> KindSet:
    kinds.propose(_kind(item) for item in proposals.get(RELATION_KINDS, ()))
    return kinds


def proposed_type(item: Mapping[str, Any]) -> CardType:
    row = {**item, "definition_jsonb": item["definition"], "base_id": "", "revision": 0}
    return replace(load_type(row), proposed=True)


def with_proposed_types(types: TypeSet, proposals: Proposals) -> TypeSet:
    types.propose(proposed_type(item) for item in proposals.get(TYPES, ()))
    return types


def _with_known_keys(raw: Mapping[str, Any], current: CardType | None) -> Mapping[str, Any]:
    """A field sent again by its name alone is the one the draft has values in."""
    fields = raw.get("fields")
    if current is None or not isinstance(fields, (list, tuple)):
        return raw
    keys = {field.label.casefold(): field.key for field in current.fields}

    def named(item: Any) -> Any:
        if not isinstance(item, Mapping) or item.get("key"):
            return item
        label = " ".join(str(item.get("label") or "").split()).casefold()
        return {**item, "key": keys[label]} if label in keys else item

    return {**raw, "fields": [named(item) for item in fields]}


def read_proposals(
    kinds: KindSet, types: TypeSet, raw: Mapping[str, Any] | None, stored: Proposals
) -> tuple[Proposals, list[FieldError]]:
    """What was sent, added to what the draft proposes already. The same name again is the
    same proposal with a better text."""
    sent = raw or {}
    message = "Only relation_kinds and types can be proposed"
    errors = [
        FieldError(f"proposals.{name}", "unknown_field", message)
        for name in sorted(set(sent) - {RELATION_KINDS, TYPES})
    ]

    def section(name: str, read: Any) -> list[dict[str, Any]]:
        known = {item["name"].casefold(): item for item in stored.get(name, ())}
        items = sent.get(name) or ()
        if not isinstance(items, (list, tuple)) or not all(isinstance(i, Mapping) for i in items):
            errors.append(FieldError(f"proposals.{name}", "invalid", "A list is expected"))
            items = ()
        for index, item in enumerate(items):
            value, problems = read(item, known)
            errors.extend(problem.under(f"proposals.{name}[{index}]") for problem in problems)
            key = value["name"].casefold()
            known[key] = {"id": known.get(key, {}).get("id") or str(uuid.uuid4()), **value}
        if len(known) > MAX_PROPOSED:
            message = f"At most {MAX_PROPOSED} new ones in one draft"
            errors.append(FieldError(f"proposals.{name}", "too_many", message))
        return list(known.values())

    def read_link(item: Mapping[str, Any], _known: Any) -> tuple[dict[str, Any], list[FieldError]]:
        kind, problems = read_kind(kinds, item, RelationKind("", ""), allowed=_FIELDS)
        return {name: getattr(kind, name) for name in _FIELDS}, problems

    def read_type(
        item: Mapping[str, Any], known: Mapping[str, Any]
    ) -> tuple[dict[str, Any], list[FieldError]]:
        before = known.get(" ".join(str(item.get("name") or "").split()).casefold())
        current = proposed_type(before) if before else None
        wanted, problems = parse_type(_with_known_keys(item, current), current)
        if types.find(wanted.name):
            text = f"This base already has the type “{wanted.name}”. Use it"
            problems.append(FieldError("name", "duplicate", text))
        elif len(list(types)) >= MAX_TYPES:
            problems.append(FieldError("name", "too_many", f"At most {MAX_TYPES} types in a base"))
        if not wanted.fields and not problems:
            problems.append(FieldError("fields", "required", "Name the fields of the type"))
        return {"name": wanted.name, "definition": wanted.definition()}, problems

    result = {**stored, RELATION_KINDS: section(RELATION_KINDS, read_link)}
    return {**result, TYPES: section(TYPES, read_type)}, errors


def _links(rows: Iterable[Row]) -> list[str]:
    return [
        str(link["kind"])
        for row in rows
        for link in (row.get("content_jsonb") or {}).get("relations") or ()
    ]


def _types(rows: Iterable[Row]) -> list[str]:
    return [str(row["type_id"]) for row in rows if row.get("type_id")]


def used_proposals(proposals: Proposals, rows: Collection[Row]) -> Proposals:
    """Without the kinds and types that nothing in the draft uses."""
    used = {RELATION_KINDS: set(_links(rows)), TYPES: set(_types(rows))}
    left = {
        name: [item for item in items if name not in used or item["id"] in used[name]]
        for name, items in proposals.items()
    }
    return {name: items for name, items in left.items() if items}


def proposal_views(proposals: Proposals, rows: Collection[Row]) -> dict[str, Any]:
    """What waits for an administrator, and how much of the draft depends on it."""
    waiting = used_proposals(proposals, rows)
    links, cards = Counter(_links(rows)), Counter(_types(rows))
    return {
        RELATION_KINDS: [
            {
                "kind": item["id"],
                **{name: item[name] for name in _FIELDS},
                "link_count": links[item["id"]],
            }
            for item in waiting.get(RELATION_KINDS, ())
        ],
        TYPES: [
            {
                "type_id": item["id"],
                "name": item["name"],
                "fields": [field.view() for field in proposed_type(item).fields],
                "card_count": cards[item["id"]],
            }
            for item in waiting.get(TYPES, ())
        ],
    }


def unconfirmed(row: Row, kinds: KindSet, types: TypeSet) -> list[FieldError]:
    """What keeps a card from being published while its type or a link is only proposed."""
    errors = []
    card_type = types.get(row["type_id"])
    if card_type is not None and card_type.proposed:
        message = (
            f"“{card_type.name}” is a proposed type. An administrator confirms it, or picks "
            "another one, before it is published"
        )
        errors.append(FieldError("entity_type", "not_confirmed", message))
    for index, link in enumerate(row["content_jsonb"].get("relations") or ()):
        kind = kinds.get(str(link["kind"]))
        if kind.proposed:
            message = (
                f"“{kind.name}” is a proposed kind of link. An administrator confirms it, or "
                "picks another one, before it is published"
            )
            errors.append(FieldError(f"relations[{index}].kind", "not_confirmed", message))
    return errors


__all__ = [
    "RELATION_KINDS",
    "TYPES",
    "proposal_views",
    "proposed_type",
    "read_proposals",
    "stored_proposals",
    "unconfirmed",
    "used_proposals",
    "with_proposed",
    "with_proposed_types",
]
