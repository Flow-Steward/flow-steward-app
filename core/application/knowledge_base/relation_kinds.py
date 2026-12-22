"""What a link between two cards means (ADR 0086 §5).

Flow Steward knows four kinds of link, and a company adds its own: "Usually fixed with",
"Suits". A kind belongs to the account, because a link may lead to another base. A link
keeps the code or the ID of its kind, so renaming a kind changes no link, and a new kind
changes no table.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from core.application.knowledge_base.access import (
    MANAGE_PERMISSION,
    READ_PERMISSION,
    Audience,
    readable_audiences,
    require_permission,
)
from core.application.knowledge_base.bases import actor_of, is_manager
from core.application.knowledge_base.models import FieldError, conflict, validation_failed
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext

MAX_KINDS = 100
MAX_NAME = 200
MAX_MEANING = 2000
_FIELDS = frozenset(
    {"name", "reverse_name", "meaning", "from_types", "to_types", "hidden", "revision"}
)


@dataclass(frozen=True, slots=True)
class RelationKind:
    """``name`` is read from the card that has the link, ``reverse_name`` from the card it
    leads to; an empty one means that the link reads the same from both."""

    id: str
    name: str
    reverse_name: str = ""
    #: What the link says. Assistants read it before they use the kind.
    meaning: str = ""
    #: Types of the cards at each end, by ID; empty when any card fits.
    from_types: tuple[str, ...] = ()
    to_types: tuple[str, ...] = ()
    hidden: bool = False
    revision: int = 0
    #: Proposed with a draft (proposals.py); no published link can have it yet.
    proposed: bool = False

    @property
    def built_in(self) -> bool:
        return self.id in BUILT_IN

    def reads(self, *, reverse: bool) -> str:
        """The link as one of its cards shows it. The interface translates the codes of
        the built-in kinds."""
        if self.built_in:
            return _REVERSE_CODES.get(self.id, self.id) if reverse else self.id
        return self.reverse_name if reverse and self.reverse_name else self.name


#: Known from the first version. Their codes are stored in links and never change.
BUILT_IN = {
    kind.id: kind
    for kind in (
        RelationKind(
            "applies_to",
            "Applies to",
            "Has a condition",
            "The rule, price or condition of this card holds for the other card",
        ),
        RelationKind(
            "part_of", "Part of", "Has a part", "What this card describes belongs to the other card"
        ),
        RelationKind(
            "contradicts",
            "Contradicts",
            meaning="The two cards disagree. Show both and ask which one is right",
        ),
        RelationKind(
            "related",
            "Related",
            meaning="The other card is worth reading too. For when no other kind fits",
        ),
    )
}
_REVERSE_CODES = {"applies_to": "has_condition", "part_of": "has_part"}
_RESERVED = {
    text.casefold()
    for kind in BUILT_IN.values()
    for text in (kind.id, kind.name, kind.reverse_name, *_REVERSE_CODES.values())
    if text
}


def _load(row: Row) -> RelationKind:
    return RelationKind(
        id=str(row["id"]),
        name=row["name"],
        reverse_name=row["reverse_name"],
        meaning=row["meaning"],
        from_types=tuple(row["from_type_ids"]),
        to_types=tuple(row["to_type_ids"]),
        hidden=bool(row["hidden"]),
        revision=int(row["revision"]),
    )


class KindSet:
    """The kinds of one account, as one person may use them.

    ``types`` are the account's card types by ID, and ``visible`` those in bases this
    person can read. A kind that connects only types of closed bases is not mentioned.
    """

    def __init__(
        self,
        rows: Iterable[Row],
        types: Mapping[str, Mapping[str, str]] | None = None,
        visible: Collection[str] | None = None,
    ) -> None:
        self.types = types or {}
        self._visible = set(self.types if visible is None else visible)
        own = sorted((_load(row) for row in rows), key=lambda kind: kind.name.casefold())
        self._kinds = {**BUILT_IN, **{kind.id: kind for kind in own}}
        self._proposed: dict[str, RelationKind] = {}

    def propose(self, kinds: Iterable[RelationKind]) -> None:
        """Let the links of one draft have kinds that nobody confirmed yet."""
        self._proposed = {kind.id: kind for kind in kinds}

    def get(self, kind_id: str) -> RelationKind:
        """The kind of a stored link."""
        return self._kinds.get(kind_id) or self._proposed.get(kind_id) or BUILT_IN["related"]

    def ends(self, kind: RelationKind) -> tuple[frozenset[str], frozenset[str]]:
        """The types a kind asks for at each end. A type that is gone asks for nothing."""
        source, target = (
            frozenset(item for item in ids if item in self.types)
            for ids in (kind.from_types, kind.to_types)
        )
        return source, target

    def open(self) -> list[RelationKind]:
        """The kinds this person may know about, the built-in ones first."""
        return [
            kind
            for kind in self._kinds.values()
            if all(not ids or ids & self._visible for ids in self.ends(kind))
        ]

    def find(self, name: str) -> RelationKind | None:
        """By code or ID, or by name in any case."""
        wanted = " ".join(name.split()).casefold()
        known = [*self.open(), *self._proposed.values()]
        return next(
            (kind for kind in known if wanted in (kind.id.casefold(), kind.name.casefold())),
            None,
        )

    def names(self) -> str:
        """What may be written in a new link, for the message about a wrong one."""
        return ", ".join(
            kind.id if kind.built_in else f"“{kind.name}”"
            for kind in self.open()
            if not kind.hidden
        )

    def type_names(self, ids: Collection[str]) -> str:
        return ", ".join(
            sorted({self.types[item]["name"] for item in ids if item in self._visible})
        )

    def view(self, kind: RelationKind) -> dict[str, Any]:
        source, target = (
            [{"id": item, **self.types[item]} for item in sorted(ids & self._visible)]
            for ids in self.ends(kind)
        )
        return {
            "kind": kind.id,
            "name": kind.name,
            "reverse_name": kind.reverse_name,
            "meaning": kind.meaning,
            "from_types": source,
            "to_types": target,
            "built_in": kind.built_in,
            "hidden": kind.hidden,
            "revision": kind.revision,
        }


def open_kinds(
    storage: KnowledgeStorage, scope: ScopeContext, *, lock: str = "", types: bool = False
) -> KindSet:
    """``types`` reads the account's card types even when no kind asks for one."""
    account_id, everyone = str(scope.account_id), {item.value for item in Audience}
    rows = storage.relation_kinds(account_id, lock=lock)
    if not types and not any(row["from_type_ids"] or row["to_type_ids"] for row in rows):
        return KindSet(rows)
    bases = {row["id"]: row for row in storage.bases(account_id, everyone, archived=False)}
    known = {
        row["id"]: {
            "name": row["name"],
            "base_id": row["base_id"],
            "base_name": bases[row["base_id"]]["name"],
        }
        for row in storage.readable_types(account_id, everyone, None)
        if row["base_id"] in bases
    }
    audiences = readable_audiences(scope)
    visible = {
        type_id
        for type_id, item in known.items()
        if bases[item["base_id"]]["audience"] in audiences
    }
    return KindSet(rows, known, visible)


@dataclass(frozen=True, slots=True)
class NewLink:
    """A link the card did not have before."""

    source: str
    target: str
    kind: RelationKind
    path: str


def wrong_ends(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    kinds: KindSet,
    links: Sequence[NewLink],
    drafted: Mapping[str, str | None],
) -> list[FieldError]:
    """A kind that connects certain types is not used between others. ``drafted`` are the
    types of the draft's own cards, which go before the published ones."""
    asked = [(link, *kinds.ends(link.kind)) for link in links]
    asked = [(link, source, target) for link, source, target in asked if source or target]
    if not asked:
        return []
    cards = {card for link, _source, _target in asked for card in (link.source, link.target)}
    types = {**storage.card_types(str(scope.account_id), cards), **drafted}
    errors = []
    for link, source, target in asked:
        for card, wanted, which in (
            (link.source, source, "starts from"),
            (link.target, target, "leads to"),
        ):
            if wanted and types.get(card) not in wanted:
                names = kinds.type_names(wanted)
                message = f"“{link.kind.name}” {which} a card of the type {names}"
                errors.append(FieldError(f"{link.path}.kind", "wrong_type", message))
    return errors


def list_kinds(session: StorageSession, scope: ScopeContext) -> dict[str, Any]:
    """Every kind with its meaning; for an administrator also how many links have it and
    the types a kind may connect."""
    require_permission(scope, READ_PERMISSION)
    with session() as storage:
        kinds = open_kinds(storage, scope, types=is_manager(scope))
        view: dict[str, Any] = {"kinds": [kinds.view(kind) for kind in kinds.open()]}
        if is_manager(scope):
            counts = storage.relation_counts(str(scope.account_id))
            for item in view["kinds"]:
                item["link_count"] = counts.get(item["kind"], 0)
            view["types"] = [{"id": type_id, **item} for type_id, item in kinds.types.items()]
    return view


def _own(kinds: KindSet, kind_id: str) -> RelationKind:
    kind = kinds.get(kind_id)
    if kind.id != kind_id:
        message = "There is no such kind of link"
        raise ServiceNotFoundError(
            message, payload={"error": message, "code": "knowledge_relation_kind_not_found"}
        )
    if kind.built_in:
        raise conflict(
            "This kind of link is part of Flow Steward and stays as it is",
            "knowledge_relation_kind_built_in",
        )
    return kind


def read_kind(
    kinds: KindSet,
    raw: Mapping[str, Any],
    before: RelationKind,
    *,
    allowed: Collection[str] = _FIELDS,
) -> tuple[RelationKind, list[FieldError]]:
    """What was sent over what was there; a part not sent stays."""
    errors = [
        FieldError(name, "unknown_field", "A kind of link has no such field")
        for name in sorted(set(raw) - set(allowed))
    ]

    def text(name: str, limit: int) -> str:
        value = " ".join(str(raw.get(name, getattr(before, name)) or "").split())
        if len(value) > limit:
            errors.append(FieldError(name, "too_long", f"At most {limit} characters"))
        return value

    def types(name: str) -> tuple[str, ...]:
        stored = getattr(before, name)
        if name not in raw:
            return stored
        wanted = raw[name] or ()
        if not isinstance(wanted, (list, tuple)) or not set(map(str, wanted)) <= set(kinds.types):
            errors.append(FieldError(name, "not_found", "There is no such type"))
            return ()
        # A type in an archived base was not shown, so it was not taken out either.
        away = [item for item in stored if item not in kinds.types]
        return tuple(dict.fromkeys([*map(str, wanted), *away]))

    kind = replace(
        before,
        name=text("name", MAX_NAME),
        reverse_name=text("reverse_name", MAX_NAME),
        meaning=text("meaning", MAX_MEANING),
        from_types=types("from_types"),
        to_types=types("to_types"),
        hidden=bool(raw.get("hidden", before.hidden)),
    )
    if kind.reverse_name.casefold() == kind.name.casefold():
        kind = replace(kind, reverse_name="")
    for name, message in (
        ("name", "Give the kind a name, as it reads from the card that has the link"),
        ("meaning", "Say what the link means. Assistants read this before they use it"),
    ):
        if not getattr(kind, name):
            errors.append(FieldError(name, "required", message))
    for name in ("name", "reverse_name"):
        if getattr(kind, name).casefold() in _RESERVED:
            errors.append(FieldError(name, "duplicate", "Flow Steward has a kind with this name"))
    if any(
        other.id != kind.id and other.name.casefold() == kind.name.casefold()
        for other in kinds.open()
        if not other.built_in
    ):
        errors.append(FieldError("name", "duplicate", "There is already a kind with this name"))
    return kind, errors


def _checked(kinds: KindSet, raw: Mapping[str, Any], before: RelationKind) -> RelationKind:
    kind, errors = read_kind(kinds, raw, before)
    if errors:
        raise validation_failed(errors, code="knowledge_relation_kind_invalid")
    return kind


def _values(kind: RelationKind, scope: ScopeContext) -> dict[str, Any]:
    return {
        "name": kind.name,
        "reverse_name": kind.reverse_name,
        "meaning": kind.meaning,
        "from_type_ids": list(kind.from_types),
        "to_type_ids": list(kind.to_types),
        "hidden": kind.hidden,
        "actor": actor_of(scope)[1],
    }


def _audit(storage: KnowledgeStorage, scope: ScopeContext, command: str, kind_id: str) -> None:
    storage.audit(
        account_id=str(scope.account_id),
        command=f"relation_kind.{command}",
        actor=actor_of(scope),
        target={"relation_kind_id": kind_id},
        payload={},
    )


def _saved(storage: KnowledgeStorage, scope: ScopeContext, kind_id: str) -> dict[str, Any]:
    kinds = open_kinds(storage, scope)
    return kinds.view(kinds.get(kind_id))


def add_kind(
    storage: KnowledgeStorage, scope: ScopeContext, raw: Mapping[str, Any], *, kind_id: str = ""
) -> str:
    """A new kind; with the ID it was proposed under, so that the links of the draft, which
    already have it, stay as they are."""
    require_permission(scope, MANAGE_PERMISSION)
    kinds = open_kinds(storage, scope, lock="update", types=True)
    if len(kinds.open()) - len(BUILT_IN) >= MAX_KINDS:
        raise validation_failed(
            [FieldError("name", "too_many", f"At most {MAX_KINDS} kinds of your own")],
            code="knowledge_relation_kind_invalid",
        )
    values = _values(_checked(kinds, raw, RelationKind("", "")), scope)
    kind_id = storage.insert_relation_kind(
        str(scope.account_id), {**values, "id": kind_id or str(uuid.uuid4())}
    )
    _audit(storage, scope, "create", kind_id)
    return kind_id


def create_kind(
    session: StorageSession, scope: ScopeContext, raw: Mapping[str, Any]
) -> dict[str, Any]:
    with session() as storage:
        return _saved(storage, scope, add_kind(storage, scope, raw))


def update_kind(
    session: StorageSession, scope: ScopeContext, kind_id: str, raw: Mapping[str, Any]
) -> dict[str, Any]:
    """Rename, explain, narrow or hide a kind. The links that have it stay as they are."""
    require_permission(scope, MANAGE_PERMISSION)
    with session() as storage:
        kinds = open_kinds(storage, scope, lock="update", types=True)
        before = _own(kinds, kind_id)
        if raw.get("revision") != before.revision:
            raise conflict(
                "Someone changed this kind of link since you opened it. Open it again",
                "knowledge_relation_kind_changed",
                revision=before.revision,
            )
        storage.update_relation_kind(kind_id, _values(_checked(kinds, raw, before), scope))
        _audit(storage, scope, "update", kind_id)
        return _saved(storage, scope, kind_id)


def delete_kind(session: StorageSession, scope: ScopeContext, kind_id: str) -> dict[str, Any]:
    """Only a kind no card ever had: an old version of a card is shown with its links."""
    require_permission(scope, MANAGE_PERMISSION)
    with session() as storage:
        _own(open_kinds(storage, scope, lock="update"), kind_id)
        cards = storage.relation_kind_usage(str(scope.account_id), kind_id)
        if cards:
            raise conflict(
                "Cards, or older versions of them, have links of this kind. Hide it instead",
                "knowledge_relation_kind_in_use",
                cards=cards,
            )
        if any(row["kind"] == kind_id for row in storage.computed_sets(str(scope.account_id))):
            raise conflict(
                "There are calculated links of this kind. Delete them first",
                "knowledge_relation_kind_in_use",
            )
        storage.delete_relation_kind(kind_id)
        _audit(storage, scope, "delete", kind_id)
    return {"kind": kind_id, "status": "deleted"}


__all__ = [
    "BUILT_IN",
    "KindSet",
    "NewLink",
    "RelationKind",
    "add_kind",
    "create_kind",
    "delete_kind",
    "list_kinds",
    "open_kinds",
    "read_kind",
    "update_kind",
    "wrong_ends",
]
