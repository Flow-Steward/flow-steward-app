"""What a draft proposes to add to the way knowledge is organised (ADR 0086 §5).

An assistant that finds no fitting kind of link sends a new one with its draft. It stays a
part of the draft, under the ID it will have, until an administrator confirms it or picks an
existing kind instead, and until then links of that kind are not published. Every sort of
proposal has its own section in ``knowledge_drafts.proposals_jsonb``.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Mapping
from typing import Any

from core.application.knowledge_base.models import FieldError
from core.application.knowledge_base.relation_kinds import KindSet, RelationKind, read_kind
from core.application.knowledge_base.storage import Row

RELATION_KINDS = "relation_kinds"
MAX_PROPOSED = 10
_FIELDS = ("name", "reverse_name", "meaning")

Proposals = dict[str, list[dict[str, str]]]


def stored_proposals(draft: Row | None) -> Proposals:
    return dict((draft or {}).get("proposals_jsonb") or {})


def _kind(item: Mapping[str, str]) -> RelationKind:
    return RelationKind(item["id"], *(item[name] for name in _FIELDS), proposed=True)


def with_proposed(kinds: KindSet, proposals: Proposals) -> KindSet:
    kinds.propose(_kind(item) for item in proposals.get(RELATION_KINDS, ()))
    return kinds


def read_proposals(
    kinds: KindSet, raw: Mapping[str, Any] | None, stored: Proposals
) -> tuple[Proposals, list[FieldError]]:
    """What was sent, added to what the draft proposes already. The same name again is the
    same proposal with a better text."""
    sent = raw or {}
    errors = [
        FieldError(f"proposals.{name}", "unknown_field", "Only relation_kinds can be proposed")
        for name in sorted(set(sent) - {RELATION_KINDS})
    ]
    known = {item["name"].casefold(): item for item in stored.get(RELATION_KINDS, ())}
    items = sent.get(RELATION_KINDS) or ()
    if not isinstance(items, (list, tuple)) or not all(isinstance(i, Mapping) for i in items):
        errors.append(FieldError(f"proposals.{RELATION_KINDS}", "invalid", "A list is expected"))
        items = ()
    for index, item in enumerate(items):
        kind, problems = read_kind(kinds, item, RelationKind("", ""), allowed=_FIELDS)
        errors += [problem.under(f"proposals.{RELATION_KINDS}[{index}]") for problem in problems]
        same = known.get(kind.name.casefold(), {"id": str(uuid.uuid4())})
        known[kind.name.casefold()] = {
            "id": same["id"],
            **{name: getattr(kind, name) for name in _FIELDS},
        }
    if len(known) > MAX_PROPOSED:
        message = f"At most {MAX_PROPOSED} new kinds of link in one draft"
        errors.append(FieldError(f"proposals.{RELATION_KINDS}", "too_many", message))
    return {**stored, RELATION_KINDS: list(known.values())}, errors


def _links(rows: Iterable[Row]) -> list[str]:
    return [
        str(link["kind"]) for row in rows for link in row["content_jsonb"].get("relations") or ()
    ]


def used_proposals(proposals: Proposals, rows: Iterable[Row]) -> Proposals:
    """Without the kinds no card of the draft has a link of."""
    used = set(_links(rows))
    left = [item for item in proposals.get(RELATION_KINDS, ()) if item["id"] in used]
    others = {name: items for name, items in proposals.items() if name != RELATION_KINDS}
    return {**others, **({RELATION_KINDS: left} if left else {})}


def proposal_views(proposals: Proposals, rows: Collection[Row]) -> Proposals | dict[str, Any]:
    """What waits for an administrator, and how many links of the draft depend on it."""
    links = _links(rows)
    kinds = used_proposals(proposals, rows).get(RELATION_KINDS, ())
    return {
        RELATION_KINDS: [
            {
                "kind": item["id"],
                **{name: item[name] for name in _FIELDS},
                "link_count": links.count(item["id"]),
            }
            for item in kinds
        ]
    }


def unconfirmed(row: Row, kinds: KindSet) -> list[FieldError]:
    """Links that cannot be published yet, because their kind is only proposed."""
    errors = []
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
    "proposal_views",
    "read_proposals",
    "stored_proposals",
    "unconfirmed",
    "used_proposals",
    "with_proposed",
]
