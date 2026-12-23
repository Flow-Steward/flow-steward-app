"""Card types: their fields, their list and the values of a card (ADR 0086 §5).

An administrator creates the types, so a definition is data: the values of every type lie
in the same ``fields_jsonb``, by the key of the field. Beside them, under ``_hidden``, lie
the values of the types the card had before. Only :func:`visible_values` decides what a
reader, an assistant or an export may see.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any
from urllib.parse import urlsplit

from core.application.knowledge_base.models import FieldError
from core.application.knowledge_base.storage import LIST_SORTS, Row
from core.application.registry.workflow_operator_form_model import FILTER_TYPES_BY_KIND

HIDDEN = "_hidden"
#: Where values without a type are kept when a card gets one.
_UNTYPED = "-"
FIELD_PREFIX = "f."

MAX_TYPES = 100
MAX_FIELDS = 100
MAX_SUB_FIELDS = 30
MAX_OPTIONS = 300
MAX_NAME = 200
MAX_TEXT = 2000
MAX_LONG_TEXT = 20_000
MAX_ROWS = 200

#: What a list can show and filter by besides the fields. The title is always there.
LIST_COLUMNS = ("categories", "tags", "owner", "updated", "review_by")
LIST_FILTERS = ("category", "tag", "owner", "review")

_KEY = re.compile(r"[a-z][a-z0-9_]{0,59}")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_YES_NO = {"true": True, "yes": True, "false": False, "no": False}


@dataclass(frozen=True, slots=True)
class Kind:
    """A kind of field, as one of the operator form's kinds and inputs (ADR 0075)."""

    form_kind: str
    widget: str
    #: The key of the operator form's filter table; empty when there is no filter.
    filter_kind: str = ""
    sort: bool = False
    column: bool = True
    #: The settings a new field of this kind starts with.
    defaults: frozenset[str] = frozenset()

    @property
    def filter(self) -> str:
        return FILTER_TYPES_BY_KIND[self.filter_kind][-1] if self.filter_kind else ""


_FOUND = frozenset({"search", "meaning"})
KINDS: dict[str, Kind] = {
    "text": Kind("string", "text", "string", sort=True, defaults=_FOUND),
    "long_text": Kind("string", "textarea", column=False, defaults=_FOUND),
    "number": Kind("number", "number", "number", sort=True, defaults=frozenset({"filter", "sort"})),
    "date": Kind("string", "date", "date", sort=True, defaults=frozenset({"filter", "sort"})),
    "choice": Kind("select", "select", "select", sort=True, defaults=_FOUND | {"filter"}),
    "choices": Kind("select_list", "multiselect", "select_list", defaults=_FOUND | {"filter"}),
    "yes_no": Kind("boolean", "true_false", "boolean", sort=True, defaults=frozenset({"filter"})),
    "link": Kind("string", "url", "string", sort=True, defaults=frozenset({"search"})),
    "email": Kind("string", "email", "string", sort=True, defaults=frozenset({"search"})),
    "group": Kind("object", "group", column=False, defaults=_FOUND),
    "rows": Kind("object_list", "repeater", column=False, defaults=_FOUND),
}
_NESTED = frozenset({"group", "rows"})
_WITH_OPTIONS = frozenset({"choice", "choices"})
SETTINGS = ("search", "meaning", "filter", "sort", "import_key")


@dataclass(frozen=True, slots=True)
class TypeField:
    key: str
    label: str
    kind: str
    required: bool = False
    options: tuple[str, ...] = ()
    fields: tuple[TypeField, ...] = ()
    settings: frozenset[str] = frozenset()
    #: Taken out of the type while cards had values. The key stays taken.
    removed: bool = False

    def stored(self) -> dict[str, Any]:
        value: dict[str, Any] = {"key": self.key, "label": self.label, "kind": self.kind}
        if self.required:
            value["required"] = True
        if self.options:
            value["options"] = list(self.options)
        if self.fields:
            value["fields"] = [item.stored() for item in self.fields]
        if self.settings:
            value["settings"] = sorted(self.settings)
        if self.removed:
            value["removed"] = True
        return value

    def view(self) -> dict[str, Any]:
        kind = KINDS[self.kind]
        return {
            "key": self.key,
            "label": self.label,
            "kind": self.kind,
            "required": self.required,
            "options": list(self.options),
            "fields": [item.view() for item in self.fields],
            **{name: name in self.settings for name in SETTINGS},
            "form_kind": kind.form_kind,
            "widget": kind.widget,
            "filter_type": kind.filter if "filter" in self.settings else "",
            "column": kind.column,
        }


def _load_field(raw: Mapping[str, Any]) -> TypeField:
    return TypeField(
        key=raw["key"],
        label=raw["label"],
        kind=raw["kind"],
        required=bool(raw.get("required")),
        options=tuple(raw.get("options") or ()),
        fields=tuple(_load_field(item) for item in raw.get("fields") or ()),
        settings=frozenset(raw.get("settings") or ()),
        removed=bool(raw.get("removed")),
    )


@dataclass(frozen=True, slots=True)
class CardList:
    """What the list of a type shows. Fields are named ``f.<key>``."""

    columns: tuple[str, ...]
    filters: tuple[str, ...]
    sort: str = "title"

    def stored(self) -> dict[str, Any]:
        return {"columns": list(self.columns), "filters": list(self.filters), "sort": self.sort}


@dataclass(frozen=True, slots=True)
class CardType:
    name: str
    #: Every field ever used, in order, the removed ones included.
    all_fields: tuple[TypeField, ...] = ()
    #: ``None`` until an administrator has chosen columns and filters.
    chosen_list: CardList | None = None
    id: str = ""
    base_id: str = ""
    revision: int = 0
    card_count: int = 0
    #: Proposed with a draft (proposals.py); no published card can have it yet.
    proposed: bool = False

    @property
    def fields(self) -> tuple[TypeField, ...]:
        return tuple(item for item in self.all_fields if not item.removed)

    def field(self, key: str) -> TypeField | None:
        return next((item for item in self.fields if item.key == key), None)

    @property
    def card_list(self) -> CardList:
        if self.chosen_list is not None:
            return self.chosen_list
        named = [FIELD_PREFIX + item.key for item in self.fields if "filter" in item.settings]
        return CardList(tuple(named), ("category", "tag", *named))

    def searched(self) -> tuple[Any, ...]:
        """What the text for search is made from, so that no other change of the type writes
        that text again."""
        return (
            self.name,
            *(
                replace(item, required=False, options=(), settings=item.settings & _FOUND)
                for item in self.fields
                if item.settings & _FOUND
            ),
        )

    def definition(self) -> dict[str, Any]:
        value: dict[str, Any] = {"fields": [item.stored() for item in self.all_fields]}
        if self.chosen_list is not None:
            value["list"] = self.chosen_list.stored()
        return value

    def view(self, *, manager: bool = False) -> dict[str, Any]:
        view = {
            "id": self.id,
            "name": self.name,
            "revision": self.revision,
            "card_count": self.card_count,
            "fields": [item.view() for item in self.fields],
            "list": {**self.card_list.stored(), "chosen": self.chosen_list is not None},
        }
        if manager:
            view["removed_fields"] = [item.view() for item in self.all_fields if item.removed]
        return view


class TypeSet:
    """The types of one base, or of all bases a search covers."""

    def __init__(self, rows: Iterable[Row]) -> None:
        self._by_id = {str(row["id"]): load_type(row) for row in rows}

    def __iter__(self):
        return iter(self._by_id.values())

    def propose(self, types: Iterable[CardType]) -> None:
        """Let the cards of one draft have types that nobody confirmed yet."""
        self._by_id |= {item.id: item for item in types}

    def get(self, type_id: Any) -> CardType | None:
        return self._by_id.get(str(type_id)) if type_id else None

    def find(self, name: str) -> list[CardType]:
        """By ID, or by name whatever its case: people and assistants say the name."""
        exact = self._by_id.get(name)
        if exact is not None:
            return [exact]
        return [item for item in self if item.name.casefold() == name.casefold()]

    def names(self) -> str:
        return ", ".join(sorted({item.name for item in self})) or "none"

    def of_card(self, row: Row) -> dict[str, Any]:
        """What a reader sees of the card's type and of its fields."""
        card_type = self.get(row.get("type_id"))
        return {
            "type_id": card_type.id if card_type else "",
            "entity_type": card_type.name if card_type else "",
            "fields": visible_values(card_type, row.get("fields_jsonb")),
        }


def no_such_type(types: TypeSet) -> str:
    """What to do about a type the base does not have, for whoever named it."""
    return (
        f"This base has no such type. Types: {types.names()}. "
        "When none fits, propose a new one in proposals.types"
    )


def load_type(row: Row) -> CardType:
    raw = row.get("definition_jsonb") or {}
    shown = raw.get("list")
    return CardType(
        name=str(row["name"]),
        all_fields=tuple(_load_field(item) for item in raw.get("fields") or ()),
        chosen_list=CardList(
            tuple(shown.get("columns") or ()), tuple(shown.get("filters") or ()), shown["sort"]
        )
        if shown
        else None,
        id=str(row["id"]),
        base_id=str(row["base_id"]),
        revision=int(row["revision"]),
        card_count=int(row.get("card_count") or 0),
    )


# -- what an administrator sends ---------------------------------------------------------


def _text(value: Any) -> str:
    return " ".join(str("" if value is None else value).split())


def _new_key(label: str, taken: Iterable[str]) -> str:
    plain = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode().lower()
    stem = re.sub(r"[^a-z0-9]+", "_", plain).strip("_")[:50]
    if not _KEY.fullmatch(stem):
        # A name in another alphabet: the key is for assistants and files, not for people.
        stem = f"field_{stem}".rstrip("_")
    used, key, number = set(taken), stem, 1
    while key in used:
        number += 1
        key = f"{stem}_{number}"
    return key


class _FieldReader:
    def __init__(self, errors: list[FieldError]) -> None:
        self.errors = errors

    def _error(self, path: str, code: str, message: str) -> None:
        self.errors.append(FieldError(path, code, message))

    def read(
        self, raw: Any, known: Sequence[TypeField], path: str, *, nested: bool = False
    ) -> tuple[TypeField, ...]:
        limit = MAX_SUB_FIELDS if nested else MAX_FIELDS
        if not isinstance(raw, (list, tuple)) or len(raw) > limit:
            self._error(path, "invalid", f"A list of at most {limit} fields is expected")
            return ()
        by_key = {item.key: item for item in known}
        given = [str(item.get("key") or "") for item in raw if isinstance(item, Mapping)]
        result: list[TypeField] = []
        for index, item in enumerate(raw):
            field = self._field(item, by_key, f"{path}[{index}]", nested, {*by_key, *given})
            if field is None:
                continue
            if any(field.key == other.key for other in result):
                self._error(f"{path}[{index}].key", "duplicate", "The key is used twice")
            if any(field.label.casefold() == other.label.casefold() for other in result):
                self._error(f"{path}[{index}].label", "duplicate", "Two fields have this name")
            given.append(field.key)
            result.append(field)
        return tuple(result)

    def _field(
        self,
        raw: Any,
        known: Mapping[str, TypeField],
        path: str,
        nested: bool,
        taken: set[str],
    ) -> TypeField | None:
        if not isinstance(raw, Mapping):
            self._error(path, "invalid", "A field is expected")
            return None
        label, kind = _text(raw.get("label")), str(raw.get("kind") or "")
        key = str(raw.get("key") or "")
        if not 1 <= len(label) <= MAX_NAME:
            self._error(f"{path}.label", "required", f"1 to {MAX_NAME} characters")
        if kind not in KINDS or (nested and kind in _NESTED):
            kinds = [name for name in KINDS if not (nested and name in _NESTED)]
            self._error(f"{path}.kind", "invalid", f"One of {', '.join(kinds)} is expected")
            return None
        if key and not _KEY.fullmatch(key):
            self._error(f"{path}.key", "invalid", "Small letters, digits and _ are expected")
        options = tuple(dict.fromkeys(filter(None, map(_text, raw.get("options") or ()))))
        if kind in _WITH_OPTIONS and not 1 <= len(options) <= MAX_OPTIONS:
            self._error(f"{path}.options", "required", f"1 to {MAX_OPTIONS} choices are expected")
        if any(len(option) > MAX_NAME for option in options):
            self._error(f"{path}.options", "too_long", f"At most {MAX_NAME} characters")
        before = known.get(key)
        fields: tuple[TypeField, ...] = ()
        if kind in _NESTED:
            fields = self.read(
                raw.get("fields") or (),
                before.fields if before else (),
                f"{path}.fields",
                nested=True,
            )
            if not fields:
                self._error(f"{path}.fields", "required", "Add at least one field inside")
        rules = KINDS[kind]
        chosen = {name for name in SETTINGS if raw.get(name, name in rules.defaults)}
        possible = {"search", "meaning"}
        possible |= {"filter"} if rules.filter else set()
        possible |= {"sort"} if rules.sort else set()
        possible |= {"import_key"} if rules.column and kind != "choices" else set()
        return TypeField(
            key=key or _new_key(label, taken),
            label=label,
            kind=kind,
            required=bool(raw.get("required")),
            options=options if kind in _WITH_OPTIONS else (),
            fields=fields,
            settings=frozenset() if nested else frozenset(chosen & possible),
        )


def _read_list(
    raw: Any, fields: Sequence[TypeField], known: Iterable[str], errors: list[FieldError]
) -> CardList | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        errors.append(FieldError("list", "invalid", "Columns, filters and a sort are expected"))
        return None
    names = {FIELD_PREFIX + item.key: item for item in fields}
    # A field taken out of the type leaves its list too; any other unknown name is a mistake.
    gone = {FIELD_PREFIX + key for key in known} | set(names)

    def chosen(part: str, fixed: Sequence[str], fits: Any) -> tuple[str, ...]:
        kept: dict[str, None] = {}
        for index, value in enumerate(raw.get(part) or ()):
            name = str(value)
            if name in fixed or (name in names and fits(names[name])):
                kept.setdefault(name)
            elif name not in gone:
                errors.append(FieldError(f"list.{part}[{index}]", "invalid", "No such field"))
        return tuple(kept)

    columns = chosen("columns", LIST_COLUMNS, lambda item: KINDS[item.kind].column)
    filters = chosen("filters", LIST_FILTERS, lambda item: "filter" in item.settings)
    sort = str(raw.get("sort") or "title")
    name = sort.removeprefix("-")
    if name in names and "sort" in names[name].settings:
        pass
    elif name in gone:
        sort = "title"
    elif name not in LIST_SORTS:
        errors.append(FieldError("list.sort", "invalid", "This list cannot be sorted so"))
    return CardList(columns, filters, sort)


def parse_type(
    raw: Mapping[str, Any], current: CardType | None = None
) -> tuple[CardType, list[FieldError]]:
    """The type as sent. Fields of ``current`` that are missing are marked as removed; the
    caller asks about their values before it stores the result."""
    known = current or CardType(name="")
    errors = [
        FieldError(name, "unknown_field", "A type has no such setting")
        for name in sorted(set(raw) - {"name", "fields", "list", "revision", "confirmed"})
    ]
    name = _text(raw.get("name", known.name))
    if not 1 <= len(name) <= MAX_NAME:
        errors.append(FieldError("name", "required", f"1 to {MAX_NAME} characters"))
    fields = known.fields
    if "fields" in raw:
        fields = _FieldReader(errors).read(raw["fields"], known.all_fields, "fields")
    kept = {item.key for item in fields}
    gone = tuple(replace(item, removed=True) for item in known.all_fields if item.key not in kept)
    if "list" in raw:
        shown = _read_list(raw["list"], fields, (item.key for item in gone), errors)
    elif known.chosen_list is None:
        shown = None
    else:
        shown = _read_list(known.chosen_list.stored(), fields, (item.key for item in gone), errors)
    return replace(known, name=name, all_fields=(*fields, *gone), chosen_list=shown), errors


def field_changes(before: CardType, after: CardType) -> dict[str, list[TypeField]]:
    """What a change does to existing values: the fields it hides, and those whose kind it
    changes, which is refused once there are values."""
    old = {item.key: item for item in before.all_fields}
    now = {item.key: item for item in after.fields}
    changed = []
    for key, item in now.items():
        was = old.get(key)
        if was is None:
            continue
        inside = {sub.key: sub.kind for sub in item.fields}
        lost = [sub for sub in was.fields if inside.get(sub.key) != sub.kind]
        if was.kind != item.kind or lost:
            changed.append(item)
    return {
        "hidden": [item for item in before.fields if item.key not in now],
        "changed": changed,
    }


# -- values ------------------------------------------------------------------------------


def _web_link(text: str) -> bool:
    try:
        parts = urlsplit(text)
    except ValueError:
        return False
    return parts.scheme in {"http", "https"} and bool(parts.netloc)


def _number(raw: Any) -> int | float | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, str):
        try:
            raw = int(raw) if re.fullmatch(r"[+-]?\d+", raw.strip()) else float(raw)
        except ValueError:
            return None
    if isinstance(raw, (int, float)) and math.isfinite(raw) and abs(raw) < 1e18:
        return raw
    return None


def _scalar(field: TypeField, raw: Any) -> tuple[Any, str]:
    """(value, what is wrong with it)."""
    if field.kind == "number":
        value = _number(raw)
        return value, "" if value is not None else "A number is expected"
    if field.kind == "yes_no":
        answer = raw if isinstance(raw, bool) else _YES_NO.get(str(raw).strip().lower())
        return answer, "" if answer is not None else "Yes or no is expected"
    if not isinstance(raw, (str, int, float, date)) or isinstance(raw, bool):
        return None, "A text is expected"
    text = raw.isoformat() if isinstance(raw, date) else str(raw).strip()
    limit = MAX_LONG_TEXT if field.kind == "long_text" else MAX_TEXT
    if len(text) > limit:
        return None, f"At most {limit} characters"
    if field.kind == "date":
        try:
            # A database and a spreadsheet give a moment where people mean its day.
            return datetime.fromisoformat(text).date().isoformat(), ""
        except ValueError:
            return None, "A date is expected, for example 2027-01-31"
    if field.kind == "link" and not _web_link(text):
        return None, "An http or https link is expected"
    if field.kind == "email" and not _EMAIL.fullmatch(text):
        return None, "An email address is expected"
    return text, ""


def _option(field: TypeField, raw: Any) -> str | None:
    wanted = _text(raw).casefold()
    return next((option for option in field.options if option.casefold() == wanted), None)


def _is_empty(value: Any) -> bool:
    """Zero and ``false`` are values."""
    return (
        value is None or value in ("", [], {}, ()) or (isinstance(value, str) and not value.strip())
    )


def read_value(
    field: TypeField, raw: Any, path: str, errors: list[FieldError], *, stored: bool = False
) -> Any:
    """The value to keep, or ``None`` for an empty one. A ``stored`` value is only read:
    an option the type no longer offers is still what the card says."""
    if _is_empty(raw):
        return None
    if field.kind == "choice":
        value = _text(raw) if stored else _option(field, raw)
        if value is None:
            choices = ", ".join(field.options[:20])
            errors.append(FieldError(path, "invalid", f"One of these is expected: {choices}"))
        return value
    if field.kind == "choices":
        items = [raw] if isinstance(raw, str) else raw
        if not isinstance(items, (list, tuple)):
            errors.append(FieldError(path, "invalid", "A list is expected"))
            return None
        found = [_text(item) if stored else _option(field, item) for item in items]
        if None in found:
            choices = ", ".join(field.options[:20])
            errors.append(FieldError(path, "invalid", f"Any of these are expected: {choices}"))
        return list(dict.fromkeys(item for item in found if item)) or None
    if field.kind == "group":
        return _group(field, raw, path, errors, stored)
    if field.kind == "rows":
        if not isinstance(raw, (list, tuple)) or len(raw) > MAX_ROWS:
            errors.append(
                FieldError(path, "invalid", f"A list of at most {MAX_ROWS} rows is expected")
            )
            return None
        rows = [
            _group(field, item, f"{path}[{index}]", errors, stored)
            for index, item in enumerate(raw)
        ]
        return [row for row in rows if row] or None
    value, problem = _scalar(field, raw)
    if problem:
        errors.append(FieldError(path, "invalid", problem))
        return None
    return value


def _group(
    field: TypeField, raw: Any, path: str, errors: list[FieldError], stored: bool
) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        errors.append(FieldError(path, "invalid", "An object is expected"))
        return None
    inside = {item.key: item for item in field.fields}
    for name in sorted(set(map(str, raw)) - set(inside)):
        errors.append(FieldError(f"{path}.{name}", "unknown_field", "There is no such field"))
    values = {
        key: value
        for key, item in inside.items()
        if (value := read_value(item, raw.get(key), f"{path}.{key}", errors, stored=stored))
        is not None
    }
    return values or None


def visible_values(card_type: CardType | None, stored: Mapping[str, Any] | None) -> dict[str, Any]:
    """The values of the type's present fields, and nothing else that is stored."""
    if card_type is None or not stored:
        return {}
    values = {}
    for item in card_type.fields:
        errors: list[FieldError] = []
        value = read_value(item, stored.get(item.key), item.key, errors, stored=True)
        if value is not None:
            values[item.key] = value
    return values


def for_type(
    stored: Mapping[str, Any] | None, before: str | None, after: str | None
) -> dict[str, Any]:
    """The stored values once the card has the type ``after``. Those of the type it had are
    put aside, and come back when it has that type again."""
    values = dict(stored or {})
    if (before or None) == (after or None):
        return values
    hidden = dict(values.pop(HIDDEN, None) or {})
    if values:
        hidden[before or _UNTYPED] = values
    result = dict(hidden.pop(after, None) or {}) if after else {}
    return {**result, HIDDEN: hidden} if hidden else result


def change_values(
    card_type: CardType | None, stored: Mapping[str, Any], raw: Any
) -> tuple[dict[str, Any], list[FieldError]]:
    """``stored`` with the values that were sent. A field that is not sent keeps its value,
    also a hidden one, which the sender was not shown."""
    if not isinstance(raw, Mapping):
        return dict(stored), [FieldError("fields", "invalid", "An object is expected")]
    errors: list[FieldError] = []
    values = dict(stored)
    for name, value in raw.items():
        path = f"fields.{name}"
        item = card_type.field(str(name)) if card_type else None
        if item is None:
            message = (
                f"The type “{card_type.name}” has no such field"
                if card_type
                else "Name the card's type first: only a type has fields"
            )
            errors.append(FieldError(path, "unknown_field", message))
            continue
        read = read_value(item, value, path, errors)
        if read is None:
            values.pop(item.key, None)
        else:
            values[item.key] = read
    return values, errors


def _missing(fields: Sequence[TypeField], values: Mapping[str, Any], path: str) -> list[FieldError]:
    errors = []
    for item in fields:
        value, where = values.get(item.key), f"{path}.{item.key}"
        if value is None:
            if item.required:
                message = f"“{item.label}” is required to publish"
                errors.append(FieldError(where, "required", message))
        elif item.kind == "group":
            errors += _missing(item.fields, value, where)
        elif item.kind == "rows":
            for index, row in enumerate(value):
                errors += _missing(item.fields, row, f"{where}[{index}]")
    return errors


def publication_problems(
    card_type: CardType | None, stored: Mapping[str, Any] | None
) -> list[FieldError]:
    """What keeps the card's fields from being published."""
    if card_type is None:
        return []
    errors: list[FieldError] = []
    values = {
        item.key: read_value(item, (stored or {}).get(item.key), f"fields.{item.key}", errors)
        for item in card_type.fields
    }
    wrong = {error.path for error in errors}
    missing = _missing(card_type.fields, values, "fields")
    return errors + [error for error in missing if error.path not in wrong]


def value_text(field: TypeField, value: Any) -> str:
    """A value as words, for search and for files."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if field.kind == "choices":
        return ", ".join(value)
    if field.kind == "group":
        inside = {item.key: item for item in field.fields}
        return ", ".join(
            f"{inside[key].label}: {value_text(inside[key], item)}" for key, item in value.items()
        )
    if field.kind == "rows":
        group = replace(field, kind="group")
        return "; ".join(value_text(group, row) for row in value)
    return str(value)


def field_lines(card_type: CardType | None, stored: Mapping[str, Any] | None) -> list[str]:
    """The visible values as people read them: "City: Rome"."""
    values = visible_values(card_type, stored)
    return [
        f"{item.label}: {value_text(item, values[item.key])}"
        for item in (card_type.fields if card_type else ())
        if item.key in values
    ]


__all__ = [
    "FIELD_PREFIX",
    "HIDDEN",
    "KINDS",
    "LIST_COLUMNS",
    "LIST_FILTERS",
    "MAX_TYPES",
    "CardList",
    "CardType",
    "Kind",
    "TypeField",
    "TypeSet",
    "change_values",
    "field_changes",
    "field_lines",
    "for_type",
    "load_type",
    "parse_type",
    "publication_problems",
    "read_value",
    "value_text",
    "visible_values",
]
