"""The filters that lists and search share (ADR 0086 §7, §10).

They are read here, once, against the types they name. The database applies them before
anything is searched or counted.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from core.application.knowledge_base.models import (
    CATEGORY_SEPARATOR,
    FieldError,
    is_uuid,
    validation_failed,
)
from core.application.knowledge_base.schema import (
    FIELD_PREFIX,
    KINDS,
    CardType,
    TypeField,
    TypeSet,
    read_value,
)
from core.application.knowledge_base.storage import LIST_SORTS
from core.application.knowledge_base.system_cards import standard_type_key

SEARCH_FILTERS = frozenset({"category", "tag", "entity_type", "fields"})
LIST_FILTER_NAMES = SEARCH_FILTERS | {"owner_user_id", "text", "review"}


@dataclass(frozen=True, slots=True)
class FieldFilter:
    key: str
    #: ``contains``, ``numbers``, ``dates``, ``is`` or ``any_of``.
    test: str
    value: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class LinkStep:
    """One link to follow: of any kind, or of one, and in one direction when it is named."""

    kind: str = ""
    #: From the card the link leads to, back to the card that has it.
    reverse: bool | None = None


@dataclass(frozen=True, slots=True)
class LinkedTo:
    """Cards that are so many links away from a card (following.py)."""

    card_id: str
    steps: tuple[LinkStep, ...]


@dataclass(frozen=True, slots=True)
class CardFilter:
    """What the cards must have in common; an empty filter keeps them all."""

    type_ids: tuple[str, ...] = ()
    category: str = ""
    tags: tuple[str, ...] = ()
    owner_user_id: str = ""
    review_before: str = ""
    text: str = ""
    fields: tuple[FieldFilter, ...] = ()
    linked: LinkedTo | None = None
    #: The cards ``linked`` led to when the request came; no part of what was asked.
    card_ids: tuple[str, ...] | None = None
    #: The type of a described card, by its key in the standard.
    standard_type: str = ""
    #: What the described system no longer has: ``only`` such cards, or ``without`` them.
    marked: str = ""

    def __bool__(self) -> bool:
        return self != CardFilter()

    def canonical(self) -> dict[str, Any]:
        return {name: value for name, value in asdict(self).items() if name != "card_ids"}


@dataclass(frozen=True, slots=True)
class CardSort:
    """``name`` is one of LIST_SORTS, or empty when a field orders the list."""

    name: str = "title"
    field: str = ""
    numeric: bool = False
    descending: bool = False


def _bounds(raw: Any) -> tuple[Any, Any]:
    """``from..to`` with either end empty, an object with two ends, or one exact value."""
    if isinstance(raw, Mapping):
        return (
            next((raw[name] for name in ("from", "min") if raw.get(name) not in (None, "")), ""),
            next((raw[name] for name in ("to", "max") if raw.get(name) not in (None, "")), ""),
        )
    if isinstance(raw, str) and ".." in raw:
        low, _separator, high = raw.partition("..")
        return low.strip(), high.strip()
    return raw, raw


def _field_filter(item: TypeField, raw: Any, path: str, errors: list[FieldError]) -> FieldFilter:
    kind = KINDS[item.kind].filter
    if kind in ("number_range", "date_range"):
        ends = tuple(read_value(item, end, path, errors) for end in _bounds(raw))
        return FieldFilter(item.key, "numbers" if kind == "number_range" else "dates", ends)
    if kind == "boolean":
        return FieldFilter(item.key, "is", (read_value(item, raw, path, errors),))
    if kind == "choice_multi":
        wanted = raw if isinstance(raw, (list, tuple)) else [raw]
        choices = TypeField(item.key, item.label, "choices", options=item.options)
        found = read_value(choices, wanted, path, errors) or ()
        return FieldFilter(item.key, "any_of", tuple(found))
    return FieldFilter(item.key, "contains", (" ".join(str(raw).split()),))


def _fields(
    raw: Any, found: Sequence[CardType], errors: list[FieldError]
) -> tuple[FieldFilter, ...]:
    if raw in (None, "", {}):
        return ()
    if not isinstance(raw, Mapping):
        errors.append(FieldError("fields", "invalid", "Values by the key of the field"))
        return ()
    if len(found) != 1:
        message = (
            "Several knowledge bases have this type. Name the base"
            if found
            else "Name the type whose fields these are"
        )
        errors.append(FieldError("base_ids" if found else "entity_type", "required", message))
        return ()
    [card_type] = found
    filters = []
    for name, value in raw.items():
        path, item = f"fields.{name}", card_type.field(str(name))
        if value is None or value in ("", [], {}, ".."):
            continue
        if item is None or "filter" not in item.settings:
            usable = ", ".join(i.key for i in card_type.fields if "filter" in i.settings)
            message = f"“{card_type.name}” has no such filter. Filters: {usable or 'none'}"
            errors.append(FieldError(path, "unknown_field", message))
            continue
        filters.append(_field_filter(item, value, path, errors))
    return tuple(sorted(filters, key=lambda item: item.key))


def parse_filter(
    raw: Mapping[str, Any], types: TypeSet, *, today: date, names: Collection[str]
) -> tuple[CardFilter, CardType | None]:
    """The filter, and the type when exactly one is meant."""
    errors = [
        FieldError(name, "unknown_field", "There is no such filter")
        for name in sorted(set(raw) - set(names))
    ]

    def text(name: str) -> str:
        return " ".join(str(raw.get(name) or "").split())

    found: list[CardType] = []
    described = ""
    if wanted := text("entity_type"):
        found = types.find(wanted)
        described = "" if found else standard_type_key(wanted)
        if not found and not described:
            message = f"There is no such type. Types: {types.names()}"
            errors.append(FieldError("entity_type", "not_found", message))
    parts = [part.strip() for part in text("category").split(CATEGORY_SEPARATOR)]
    tags = raw.get("tag") or ()
    tags = [tags] if isinstance(tags, str) else tags
    if text("owner_user_id") and not is_uuid(text("owner_user_id")):
        errors.append(FieldError("owner_user_id", "invalid", "Choose a person"))
    fields = _fields(raw.get("fields"), found, errors) if found or not wanted else ()
    if errors:
        raise validation_failed(errors, code="knowledge_filter_invalid")
    return CardFilter(
        type_ids=tuple(sorted(item.id for item in found)),
        category=f" {CATEGORY_SEPARATOR} ".join(part for part in parts if part),
        tags=tuple(sorted({tag for tag in (" ".join(str(tag).split()) for tag in tags) if tag})),
        owner_user_id=text("owner_user_id"),
        review_before=today.isoformat() if text("review") == "due" else "",
        text=text("text"),
        fields=fields,
        standard_type=described,
        marked="only" if text("review") == "absent" else "",
    ), found[0] if len(found) == 1 else None


def parse_sort(raw: str, card_type: CardType | None) -> CardSort:
    """``title``, ``updated``, ``review_by`` or ``f.<key>`` of the type, ``-`` for the
    other way round. Without one, the type's own order."""
    wanted = raw or (card_type.card_list.sort if card_type else "title")
    name, descending = wanted.removeprefix("-"), wanted.startswith("-")
    if name in LIST_SORTS:
        return CardSort(name, descending=descending)
    key = name.removeprefix(FIELD_PREFIX)
    item = card_type.field(key) if card_type else None
    if item is None or "sort" not in item.settings:
        allowed = [*LIST_SORTS]
        if card_type:
            allowed += [FIELD_PREFIX + i.key for i in card_type.fields if "sort" in i.settings]
        raise validation_failed(
            [FieldError("sort", "invalid", f"One of {', '.join(allowed)}")],
            code="knowledge_filter_invalid",
        )
    return CardSort("", item.key, item.kind == "number", descending)


__all__ = [
    "LIST_FILTER_NAMES",
    "SEARCH_FILTERS",
    "CardFilter",
    "CardSort",
    "FieldFilter",
    "LinkStep",
    "LinkedTo",
    "parse_filter",
    "parse_sort",
]
