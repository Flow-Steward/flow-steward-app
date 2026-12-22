"""Which card a line of a file is about (ADR 0086 §6).

A line names its card itself, or is found by its key: the values of one or more fields, such
as an article number. A key that is incomplete, or that fits more than one card, is an error
of the line and never a guess.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.application.knowledge_base.models import FieldError, valid_card_key
from core.application.knowledge_base.schema import (
    CardType,
    TypeField,
    TypeSet,
    no_such_type,
    read_value,
)
from core.application.knowledge_base.storage import KnowledgeStorage, Row

Key = tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class Match:
    card_key: str
    card_type: CardType | None


class LineError(Exception):
    def __init__(self, errors: Sequence[FieldError]) -> None:
        super().__init__(errors[0].message)
        self.errors = list(errors)

    @classmethod
    def of(cls, path: str, code: str, message: str) -> LineError:
        return cls([FieldError(path, code, message)])


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def key_of_values(values: Key) -> str:
    """The key a new card gets from the values it is found by: “00071”, “ACME-12”."""
    return re.sub(r"\s+", "-", "-".join(str(value) for value in values)).lstrip("/")


class Matcher:
    """Finds the cards of a base and of a draft that lines of a file are about."""

    def __init__(
        self,
        storage: KnowledgeStorage,
        base_id: str,
        types: TypeSet,
        rows: Iterable[Row],
        *,
        type_name: str = "",
        key: Collection[str] = (),
    ) -> None:
        self.storage, self.base_id, self.types = storage, base_id, types
        self.rows = {str(row["card_key"]): row for row in rows}
        self.type_name, self.key = type_name, tuple(key)
        self._known: dict[str, dict[Key, set[str]]] = {}
        self._values: dict[str, Key] = {}
        #: The published cards of every type the lines have, by ID.
        self.of_types: dict[str, set[str]] = {}

    def warm(self, lines: Sequence[Mapping[str, Any]]) -> None:
        """Read the cards that lines name, or would be named by their key, at once."""
        keys = {_text(raw.get("card_key")) for raw in lines}
        for raw in lines:
            card_type = self._type(raw)
            fields = self._fields(card_type)
            if card_type and fields:
                values = self._line_values(card_type, fields, raw)[0]
                keys.add(key_of_values(tuple(value for value in values if value is not None)))
        self.storage.cards_by_key(self.base_id, {key for key in keys if key})

    def match(self, raw: Mapping[str, Any]) -> Match:
        card_type = self._type(raw, strict=True)
        if card_type is not None:
            self._load(card_type)
        named = _text(raw.get("card_key"))
        if raw.get("card_id"):
            # The save itself checks the ID, and the key when both are named.
            return Match(named, card_type)
        fields = self._fields(card_type, strict=True)
        if not card_type or not fields:
            if named:
                return Match(named, card_type)
            message = (
                "Nothing says which card this is. Name its card_key, or the key fields of the "
                "type in the first line of the file"
            )
            raise LineError.of("card_key", "required", message)
        return Match(self._by_values(card_type, fields, raw, named), card_type)

    def _type(self, raw: Mapping[str, Any], *, strict: bool = False) -> CardType | None:
        name = _text(raw.get("entity_type", self.type_name))
        if not name:
            return None
        found = self.types.find(name)
        if not found and strict:
            message = no_such_type(self.types)
            raise LineError.of("entity_type", "not_found", message)
        return found[0] if found else None

    def _fields(self, card_type: CardType | None, *, strict: bool = False) -> list[TypeField]:
        """The fields a card of the type is found by: those the file names, or those the
        type marks for it."""
        if card_type is None:
            return []
        if not self.key:
            return [item for item in card_type.fields if "import_key" in item.settings]
        fields = [card_type.field(name) for name in self.key]
        for name, item in zip(self.key, fields, strict=True):
            if item is None and strict:
                message = f"The type “{card_type.name}” has no key field {name}"
                raise LineError.of(f"fields.{name}", "unknown_field", message)
        return [item for item in fields if item is not None]

    @staticmethod
    def _line_values(
        card_type: CardType, fields: Sequence[TypeField], raw: Mapping[str, Any]
    ) -> tuple[Key, list[FieldError]]:
        sent = raw.get("fields")
        sent = sent if isinstance(sent, Mapping) else {}
        errors: list[FieldError] = []
        values = tuple(
            read_value(item, sent.get(item.key), f"fields.{item.key}", errors) for item in fields
        )
        return values, errors

    def _load(self, card_type: CardType) -> None:
        """The cards of the type by the values of their key fields."""
        if card_type.id in self._known:
            return
        fields = self._fields(card_type)
        names = [item.key for item in fields]
        published = self.storage.key_values(self.base_id, card_type.id, names)
        self.of_types[card_type.id] = {str(row["card_id"]) for row in published}
        rows = {str(row["card_key"]): row for row in published}
        # What the draft says goes before what is published.
        rows |= {key: row for key, row in self.rows.items() if row["type_id"] == card_type.id}
        known: dict[Key, set[str]] = {}
        for card_key, row in rows.items():
            stored = row["fields_jsonb"] or {}
            values = tuple(
                read_value(item, stored.get(item.key), item.key, [], stored=True) for item in fields
            )
            self._values[card_key] = values
            if fields and None not in values:
                known.setdefault(values, set()).add(card_key)
        self._known[card_type.id] = known

    def _by_values(
        self, card_type: CardType, fields: Sequence[TypeField], raw: Mapping[str, Any], named: str
    ) -> str:
        values, errors = self._line_values(card_type, fields, raw)
        errors += [
            FieldError(
                f"fields.{item.key}",
                "incomplete_key",
                f"“{item.label}” is part of the key and is empty, so the card cannot be found",
            )
            for item, value in zip(fields, values, strict=True)
            if value is None and not any(error.path == f"fields.{item.key}" for error in errors)
        ]
        if errors:
            raise LineError(errors)
        shown = ", ".join(str(value) for value in values)
        found = self._known[card_type.id].get(values, set())
        if len(found) > 1:
            keys = ", ".join(sorted(found)[:5])
            message = f"Several cards have the key {shown}: {keys}. Name the card_key of one"
            if named in found:
                return named
            raise LineError.of("card_key", "ambiguous_key", message)
        if found:
            return next(iter(found))
        return self._new_key(values, shown, named)

    def _new_key(self, values: Key, shown: str, named: str) -> str:
        """The key of a card that no key value finds yet."""
        if named:
            before = self._values.get(named)
            if before is not None and None not in before:
                message = f"The card {named} has another key: {', '.join(map(str, before))}"
                raise LineError.of("card_key", "ambiguous_key", message)
            return named
        card_key = key_of_values(values)
        if not valid_card_key(card_key):
            message = f"The key {shown} is too long for a card. Give the line its own card_key"
            raise LineError.of("card_key", "invalid", message)
        holder = self.storage.cards_by_key(self.base_id, {card_key}).get(card_key)
        if card_key in self.rows or (holder and holder["published_revision"]):
            message = f"Another card already has the key {card_key}. Give the line its own card_key"
            raise LineError.of("card_key", "key_taken", message)
        return card_key


__all__ = ["LineError", "Match", "Matcher", "key_of_values"]
