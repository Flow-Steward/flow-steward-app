"""The cards of a system description inside a knowledge base (ADR 0086 §5).

The standard fixes the fields, so they are not one of the base's own types. A card keeps
their values in ``standard_jsonb``: the version, the type and the values, and on the card
of the system the manifest as well, so that both are published together. What the fields
are and when they are complete is decided by :mod:`system_standard` alone.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from functools import cache
from typing import Any

from core.application.knowledge_base.models import FieldError
from core.application.knowledge_base.schema import CardType, TypeField, value_text
from core.application.knowledge_base.storage import Row
from core.application.knowledge_base.system_standard import (
    ERROR,
    Problem,
    Standard,
    StandardField,
    StandardType,
    forbidden_content,
    latest_standard,
    links_of,
    load_standards,
    missing_in_manifest,
    missing_values,
    read_manifest,
    read_values,
    valid_key,
)

#: The system no longer has what the card describes. It is not searched and assistants do
#: not list it until its owner decides: unpublish it, or keep it.
MARKED = "marked"
KEPT = "kept"
ABSENT_NOTICE = "absent_from_system"
SYSTEM_PREFIX = "system."
#: Says how well the other values are known. It is shown, and nobody searches for it.
_NOT_SEARCHED = frozenset({"sources", "not_applicable"})

_KEYS = frozenset({"version", "type", "fields", "manifest", "absent"})


def standard_of(
    stored: Mapping[str, Any] | None,
) -> tuple[Standard, StandardType] | None:
    """The version and the type of a stored card; ``None`` for a card of any other kind."""
    if not stored or not stored.get("type"):
        return None
    standard = load_standards().get(str(stored.get("version"))) or latest_standard()
    card_type = standard.type(str(stored["type"]))
    return (standard, card_type) if card_type else None


def standard_type_key(name: str) -> str:
    """The key of the type people and assistants name, whatever its case."""
    wanted = name.casefold()
    return next(
        (
            item.key
            for item in latest_standard().types
            if wanted in (item.key, item.label.casefold())
        ),
        "",
    )


def is_marked(stored: Mapping[str, Any] | None) -> bool:
    return (stored or {}).get("absent") == MARKED


# -- for forms, readers and search -------------------------------------------------------


def _type_field(item: StandardField) -> TypeField:
    return TypeField(
        key=item.key,
        label=item.label,
        kind=item.kind,
        required=item.required,
        options=tuple(value for value, _label in item.options),
        fields=tuple(_type_field(inside) for inside in item.fields),
    )


def _field_view(item: StandardField) -> dict[str, Any]:
    """The same view as a field of the base's own types, with its hint."""
    return {
        **_type_field(item).view(),
        "fields": [_field_view(inside) for inside in item.fields],
        "option_labels": dict(item.options),
        "hint": item.hint,
    }


@cache
def _views() -> list[dict[str, Any]]:
    return [
        {
            "version": standard.id,
            "types": [
                {
                    "type": item.key,
                    "name": item.label,
                    "text": {"label": item.text.label, "hint": item.text.hint},
                    "fields": [_field_view(entry) for entry in item.fields],
                }
                for item in standard.types
            ],
        }
        for standard in load_standards().values()
    ]


def standard_views() -> list[dict[str, Any]]:
    """Every version with its types, as a form draws them; the newest is the last."""
    return _views()


def short_standard(stored: Mapping[str, Any] | None) -> dict[str, Any]:
    """What a list says about a described card; nothing for any other card."""
    found = standard_of(stored)
    if found is None or stored is None:
        return {}
    view = {
        "version": found[0].id,
        "type": found[1].key,
        "name": found[1].label,
        "absent": str(stored.get("absent") or ""),
    }
    return {"standard": view}


def visible_standard(stored: Mapping[str, Any] | None) -> dict[str, Any]:
    """The same with the values, for a reader of the card."""
    view = short_standard(stored)
    if view and stored:
        view["standard"]["fields"] = dict(stored.get("fields") or {})
        if stored.get("manifest"):
            view["standard"]["manifest"] = dict(stored["manifest"])
    return view


def standard_notices(stored: Mapping[str, Any] | None) -> list[str]:
    return [ABSENT_NOTICE] if is_marked(stored) else []


@cache
def _as_card_type(version: str, key: str) -> CardType:
    card_type = load_standards()[version].type(key)
    assert card_type is not None
    return CardType(card_type.label, tuple(_type_field(item) for item in card_type.fields))


def _words(item: StandardField, value: Any) -> Any:
    """Choices by the words people read."""
    labels = dict(item.options)
    if item.kind == "choice":
        return labels.get(value, value)
    if item.kind == "choices":
        return [labels.get(entry, entry) for entry in value]
    inside = {entry.key: entry for entry in item.fields}
    if item.kind == "group":
        return {key: _words(inside[key], entry) for key, entry in value.items() if key in inside}
    if item.kind == "rows":
        return [
            {key: _words(inside[key], entry) for key, entry in row.items() if key in inside}
            for row in value
        ]
    return value


def standard_lines(stored: Mapping[str, Any] | None, *, searched: bool = False) -> list[str]:
    """The values as people read them: "Unit: Euro cents"."""
    found = standard_of(stored)
    if found is None or stored is None:
        return []
    standard, card_type = found
    values = stored.get("fields") or {}
    shown = _as_card_type(standard.id, card_type.key)
    lines = []
    for item, field in zip(card_type.fields, shown.fields, strict=True):
        if item.key in values and not (searched and item.key in _NOT_SEARCHED):
            lines.append(f"{item.label}: {value_text(field, _words(item, values[item.key]))}")
    return lines


# -- for saving and publishing -----------------------------------------------------------


def _errors(problems: list[Problem], prefix: str, text_key: str = "") -> list[FieldError]:
    """Paths of the form: the text of the card is its description."""
    return [
        FieldError(
            "description" if item.field and item.field == text_key else f"{prefix}{item.field}",
            item.code,
            item.message,
        )
        for item in problems
        if item.level == ERROR
    ]


def linked_keys(stored: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    """(kind of the link, key of the card) for every card the values name."""
    found = standard_of(stored)
    if found is None or stored is None:
        return []
    named = links_of(found[1], stored.get("fields") or {})
    return list(dict.fromkeys((kind, key) for _path, kind, _type, key in named))


def change_standard(
    before: Mapping[str, Any], raw: Any, card_key: str
) -> tuple[dict[str, Any], list[FieldError]]:
    """``before`` with what was sent. A value that is not sent stays, and an empty one is
    taken out, as with the fields of the base's own types."""
    kept = dict(before)
    if not isinstance(raw, Mapping) or not isinstance(raw.get("fields") or {}, Mapping):
        return kept, [FieldError("standard", "invalid", "An object is expected")]
    if not raw:
        return kept, []
    errors = [
        FieldError(f"standard.{name}", "unknown_field", "The standard has no such part")
        for name in sorted(set(map(str, raw)) - _KEYS)
    ]
    version = str(raw.get("version") or before.get("version") or latest_standard().id)
    standard = load_standards().get(version)
    if standard is None:
        message = f"This version is not known here. Known: {', '.join(load_standards())}"
        return kept, [*errors, FieldError("standard.version", "unknown_standard", message)]
    key_type = standard.type_of(card_key) if valid_key(standard, card_key) else None
    if key_type is None or str(raw.get("type") or key_type.key) != key_type.key:
        types = ", ".join(f"{item.key}.name" for item in standard.types)
        message = f"The key of a described card says its type, one of: {types}"
        return kept, [*errors, FieldError("card_key", "invalid", message)]
    sent = {**(before.get("fields") or {}), **(raw.get("fields") or {})}
    if version != before.get("version"):
        # Fields the other version does not have are not a mistake of the sender.
        known = {item.key for item in key_type.fields} | set(raw.get("fields") or {})
        sent = {key: value for key, value in sent.items() if key in known}
    values, problems = read_values(key_type, sent)
    errors += _errors(problems, "standard.")
    errors += _errors(forbidden_content(values), "standard.")
    result: dict[str, Any] = {"version": version, "type": key_type.key, "fields": values}
    manifest = raw.get("manifest", before.get("manifest"))
    if manifest:
        if key_type.key != "system" or not isinstance(manifest, Mapping):
            message = "Only the card of the system says what was studied"
            errors.append(FieldError("standard.manifest", "invalid", message))
        else:
            read, problems = read_manifest(standard, {**manifest, "system": card_key})
            errors += _errors(problems, "standard.manifest.")
            errors += _errors(forbidden_content(read), "standard.manifest.")
            result["manifest"] = {**read, "standard": version}
    absent = str(raw.get("absent", before.get("absent")) or "")
    if absent not in ("", MARKED, KEPT):
        errors.append(FieldError("standard.absent", "invalid", f"{MARKED} or {KEPT}"))
    elif absent:
        result["absent"] = absent
    return result, errors


def standard_problems(row: Row, known_keys: Collection[str]) -> list[FieldError]:
    """What keeps a described card from being published. ``known_keys`` are the cards that
    are published, or will be with this one."""
    stored = row.get("standard_jsonb") or {}
    found = standard_of(stored)
    if found is None:
        return []
    standard, card_type = found
    values = stored.get("fields") or {}
    text = str(row["content_jsonb"].get("description") or "")
    # The card itself already asks for its text.
    problems = [
        item
        for item in missing_values(standard, card_type, values, text)
        if not (item.field == card_type.text.key and item.code == "required")
    ]
    problems += [
        Problem("", path, "not_found", f"There is no published card {key}")
        for path, _kind, _type, key in links_of(card_type, values)
        if key not in known_keys
    ]
    problems += forbidden_content({card_type.text.key: text})
    errors = _errors(problems, "standard.", card_type.text.key)
    if card_type.key == "system" and not stored.get("manifest"):
        message = "The card of the system says what was studied. Import the folder it is from"
        errors.append(FieldError("standard.manifest", "required", message))
    for path, label in missing_in_manifest(standard, stored.get("manifest") or {}):
        message = f"“{label}” is missing in this row"
        errors.append(FieldError(f"standard.manifest.{path}", "required", message))
    return errors


def named_keys(rows: Collection[Row]) -> set[str]:
    """Every key the described cards name."""
    return {key for row in rows for _kind, key in linked_keys(row.get("standard_jsonb"))}


__all__ = [
    "ABSENT_NOTICE",
    "KEPT",
    "MARKED",
    "SYSTEM_PREFIX",
    "change_standard",
    "is_marked",
    "linked_keys",
    "named_keys",
    "short_standard",
    "standard_lines",
    "standard_notices",
    "standard_of",
    "standard_problems",
    "standard_type_key",
    "standard_views",
    "visible_standard",
]
