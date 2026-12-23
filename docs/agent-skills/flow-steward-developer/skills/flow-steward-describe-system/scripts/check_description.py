"""Read, check and write the description of a system (ADR 0086 §5).

A description is a folder: ``system-knowledge.yaml`` says what was studied, and every file
in ``cards/`` is one card. The standard itself is data, one file per version in
``standards/`` beside this module.

The skill that writes descriptions ships an exact copy of this file, which runs anywhere:

    python3 check_description.py <folder>          the errors, by file and field
    python3 check_description.py <folder> --json   the cards, as knowledge_save_draft takes them

So this module imports nothing outside the standard library, and it reads the small part of
YAML it needs itself. Every value is text: ``no``, ``010`` and ``1.10`` stay what they are.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

STANDARDS_FOLDER = Path(__file__).resolve().parent / "standards"
MANIFEST_FILE = "system-knowledge.yaml"
CARDS_FOLDER = "cards"

MAX_CARDS = 1000
MAX_FILE = 200_000
MAX_KEY = 120
MAX_TITLE = 300
MAX_BODY = 100_000
MAX_TEXT = 2000
MAX_LONG_TEXT = 20_000
MAX_ROWS = 200

ERROR = "error"
WARNING = "warning"

_CARD_KEY = re.compile(r"[a-z]+(\.[a-z0-9][a-z0-9_-]*)+")
_VERSION = re.compile(r"system-knowledge/v(\d{1,4})")
_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")


@dataclass(frozen=True)
class Problem:
    """One thing wrong: which file, which field and why."""

    file: str
    field: str
    code: str
    message: str
    level: str = ERROR

    def view(self) -> dict[str, str]:
        return {
            "file": self.file,
            "field": self.field,
            "code": self.code,
            "message": self.message,
            "level": self.level,
        }


# -- the part of YAML in use -------------------------------------------------------------


class YamlError(ValueError):
    def __init__(self, line: int, message: str) -> None:
        super().__init__(message)
        self.line = line


@dataclass(frozen=True)
class _Line:
    number: int
    indent: int
    text: str


_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/", "0": "\0", "r": "\r"}
#: What real YAML gives a meaning of its own at the start of a value.
_RESERVED = "&*!%@`"


def _without_comment(text: str) -> str:
    """The line up to a `` #`` outside quotes."""
    quote = ""
    for index, char in enumerate(text):
        if quote:
            if char == quote and not (quote == '"' and text[index - 1] == "\\"):
                quote = ""
        elif char in "\"'" and (index == 0 or text[index - 1] in " [{,:"):
            quote = char
        elif char == "#" and (index == 0 or text[index - 1] in " \t"):
            return text[:index].rstrip()
    return text.rstrip()


def _split_key(text: str) -> tuple[str, str] | None:
    """``key: value`` or ``key:``; anything else is not an entry of a map."""
    if text[:1] in "\"'":
        end = text.find(text[0], 1)
        if end > 0 and text[end + 1 : end + 2] == ":" and text[end + 2 : end + 3] in ("", " "):
            return text[1:end], text[end + 2 :].strip()
        return None
    found = re.match(r"([^\s:\[\]{},#][^:\[\]{},#]*?)\s*:(?:\s+(.*)|)$", text, re.DOTALL)
    return (found.group(1), (found.group(2) or "").strip()) if found else None


class _Yaml:
    """Maps, lists, quoted and plain text, ``|`` and ``>`` blocks, and ``[short, lists]``."""

    def __init__(self, text: str, first_line: int = 1) -> None:
        self.raw = text.split("\n")
        self.first = first_line
        self.at = 0

    def read(self) -> Any:
        line = self._peek()
        if line is None:
            return {}
        value = self._node(line.indent)
        left = self._peek()
        if left is not None:
            raise YamlError(left.number, "This line does not fit the indentation above it")
        return value

    def _peek(self) -> _Line | None:
        while self.at < len(self.raw):
            text = self.raw[self.at]
            stripped = text.strip()
            if not stripped or stripped.startswith("#") or (self.at == 0 and stripped == "---"):
                self.at += 1
                continue
            indent = len(text) - len(text.lstrip(" "))
            if text[indent] == "\t":
                raise YamlError(self.first + self.at, "Indent with spaces, not with tabs")
            return _Line(self.first + self.at, indent, _without_comment(text[indent:]))
        return None

    def _node(self, indent: int) -> Any:
        line = self._peek()
        if line is not None and (line.text == "-" or line.text.startswith("- ")):
            return self._list(indent)
        return self._map(indent)

    def _list(self, indent: int) -> list[Any]:
        items: list[Any] = []
        while (line := self._peek()) is not None and line.indent == indent:
            if line.text != "-" and not line.text.startswith("- "):
                break
            inside = line.text[1:].lstrip(" ")
            if not inside:
                self.at += 1
                following = self._peek()
                nested = following is not None and following.indent > indent
                items.append(self._node(following.indent) if nested and following else "")
                continue
            column = indent + len(line.text) - len(inside)
            if _split_key(inside) is not None or inside.startswith("- "):
                # "- key: value" starts a map whose other lines are under "key".
                raw = self.raw[self.at]
                self.raw[self.at] = " " * column + raw[column:]
                items.append(self._node(column))
                continue
            self.at += 1
            items.append(self._value(inside, indent, line.number))
        return items

    def _map(self, indent: int) -> dict[str, Any]:
        result: dict[str, Any] = {}
        while (line := self._peek()) is not None and line.indent == indent:
            entry = _split_key(line.text)
            if entry is None:
                raise YamlError(
                    line.number,
                    'A line "name: value" is expected. A text of several lines is indented '
                    'under "name: |"',
                )
            key, value = entry
            if key in result:
                raise YamlError(line.number, f"“{key}” is written twice")
            self.at += 1
            if value:
                result[key] = self._value(value, indent, line.number)
                continue
            following = self._peek()
            if following is not None and (
                following.indent > indent
                or (following.indent == indent and re.match(r"-( |$)", following.text))
            ):
                result[key] = self._node(following.indent)
            else:
                result[key] = ""
        return result

    def _value(self, text: str, indent: int, number: int) -> Any:
        if re.fullmatch(r"[|>][+-]?", text):
            return self._block(indent, folded=text[0] == ">")
        if text[0] in _RESERVED or (text[0] in "|>"):
            raise YamlError(number, f"Put a text that starts with “{text[0]}” in quotes")
        while text[0] in "\"'[{" and not _closed(text):
            text = f"{text} {self._continued(indent, number)}"
        if text[0] in "\"'[{":
            value, rest = _flow(text, 0, number)
            if text[rest:].strip():
                raise YamlError(number, "There is text after the closing quote or bracket")
            return value
        # A plain text may go on in deeper lines.
        while (line := self._peek()) is not None and line.indent > indent:
            text = f"{text} {line.text}"
            self.at += 1
        if ": " in text or text.endswith(":"):
            raise YamlError(number, "Put a text with a colon in quotes")
        return "" if text in ("~", "null") else text

    def _continued(self, indent: int, number: int) -> str:
        line = self._peek()
        if line is None or line.indent < indent:
            raise YamlError(number, "A quote or a bracket is not closed")
        self.at += 1
        return line.text

    def _block(self, indent: int, *, folded: bool) -> str:
        lines: list[str] = []
        inner: int | None = None
        while self.at < len(self.raw):
            text = self.raw[self.at]
            if text.strip():
                here = len(text) - len(text.lstrip(" "))
                inner = here if inner is None else inner
                if here <= indent or here < inner:
                    break
            lines.append(text[inner or 0 :].rstrip())
            self.at += 1
        body = "\n".join(lines).strip("\n")
        return re.sub(r"(?<!\n)\n(?!\n)", " ", body).replace("\n\n", "\n") if folded else body


def _closed(text: str) -> bool:
    """Whether every quote and bracket opened in ``text`` is closed."""
    quote, depth, index = "", 0, 0
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\" and quote == '"':
                index += 1
            elif char == quote:
                quote = ""
                if not depth:
                    # What follows a closed quote is judged by the reader of the value.
                    return True
        elif char in "\"'" and (index == 0 or text[index - 1] in " [{,:"):
            quote = char
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
        index += 1
    return not quote and depth <= 0


def _flow(text: str, at: int, number: int) -> tuple[Any, int]:
    """A quoted text, ``[a, b]`` or ``{a: b}`` starting at ``at``, and where it ends."""
    while text[at : at + 1] == " ":
        at += 1
    char = text[at : at + 1]
    if char and char in "\"'":
        return _quoted(text, at, number)
    if char and char in "[{":
        close = "]" if char == "[" else "}"
        items: list[Any] = []
        pairs: dict[str, Any] = {}
        at += 1
        while True:
            while text[at : at + 1] in (" ", ","):
                at += 1
            if at >= len(text):
                raise YamlError(number, "A bracket is not closed")
            if text[at] == close:
                return (items if char == "[" else pairs), at + 1
            if char == "[":
                value, at = _flow(text, at, number)
                items.append(value)
                continue
            found = re.compile(r"[\"']?([^:,\"'{}\[\]]+)[\"']?\s*:(?=[\s,}])").match(text, at)
            if found is None:
                raise YamlError(number, 'An entry "name: value" is expected inside { }')
            value, at = _flow(text, found.end(), number)
            pairs[found.group(1).strip()] = value
    end = at
    while end < len(text) and text[end] not in ",]}":
        end += 1
    return text[at:end].strip(), end


def _quoted(text: str, at: int, number: int) -> tuple[str, int]:
    quote, result = text[at], []
    at += 1
    while at < len(text):
        char = text[at]
        if char == "\\" and quote == '"':
            following = text[at + 1 : at + 2]
            if following == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", text[at + 2 : at + 6]):
                result.append(chr(int(text[at + 2 : at + 6], 16)))
                at += 6
                continue
            if following not in _ESCAPES or not following:
                raise YamlError(number, "Use single quotes for a text with backslashes")
            result.append(_ESCAPES[following])
            at += 2
            continue
        if char == quote:
            if quote == "'" and text[at + 1 : at + 2] == "'":
                result.append("'")
                at += 2
                continue
            return "".join(result), at + 1
        result.append(char)
        at += 1
    raise YamlError(number, "A quote is not closed")


def read_yaml(text: str, first_line: int = 1) -> Any:
    return _Yaml(text.replace("\r\n", "\n").replace("\r", "\n"), first_line).read()


_PLAIN = re.compile(r"[A-Za-z/_(][^\n\t:#\"'\[\]{},]*")
#: Words another YAML reader would not take as text.
_NOT_TEXT = frozenset({"yes", "no", "on", "off", "true", "false", "null", "y", "n"})


def _scalar(text: str) -> str:
    if _PLAIN.fullmatch(text) and text == text.strip() and text.lower() not in _NOT_TEXT:
        return text
    return json.dumps(text, ensure_ascii=False)


def _written(value: Any, indent: int) -> list[str]:
    """The lines under a key. Any YAML reader takes them as the same texts."""
    space = " " * indent
    if isinstance(value, Mapping):
        lines: list[str] = []
        for key, item in value.items():
            lines += _entry(str(key), item, indent)
        return lines
    lines = []
    for item in value:
        if isinstance(item, Mapping):
            inside = _written(item, indent + 2)
            lines += [f"{space}- {inside[0].lstrip()}", *inside[1:]] if inside else []
        else:
            lines.append(f"{space}- {_scalar(str(item))}")
    return lines


def _entry(key: str, value: Any, indent: int) -> list[str]:
    space = " " * indent
    if isinstance(value, (Mapping, list, tuple)):
        return [f"{space}{key}:", *_written(value, indent + 2)] if value else []
    text = str(value)
    plain_lines = text.split("\n")
    # A block keeps a text readable, but it cannot hold spaces at the edges of its lines.
    if (
        len(plain_lines) > 1
        and "\t" not in text
        and text.strip() == text
        and all(line == line.rstrip() for line in plain_lines)
    ):
        inside = [f"{space}  {line}" if line else "" for line in plain_lines]
        return [f"{space}{key}: |-", *inside]
    return [f"{space}{key}: {_scalar(text)}"]


def write_yaml(value: Mapping[str, Any]) -> str:
    return "\n".join(_written(value, 0)) + "\n"


# -- the standard ------------------------------------------------------------------------


@dataclass(frozen=True)
class StandardField:
    key: str
    label: str
    #: text, long_text, date, choice, choices, list, group or rows.
    kind: str
    required: bool = False
    hint: str = ""
    #: The values of a choice, each with the words people read.
    options: tuple[tuple[str, str], ...] = ()
    fields: tuple[StandardField, ...] = ()
    #: The type of the card this value names, and how the two cards are then linked.
    links: str = ""
    linked_as: str = ""
    #: The type of a card in another base. Nobody asks whether it is there.
    names: str = ""


@dataclass(frozen=True)
class StandardType:
    key: str
    label: str
    #: The text of the card: it is a field too, so that a source can confirm it.
    text: StandardField
    #: The fields of the type first, then those of every card.
    fields: tuple[StandardField, ...]

    def field(self, key: str) -> StandardField | None:
        return next((item for item in self.fields if item.key == key), None)


@dataclass(frozen=True)
class Standard:
    id: str
    number: int
    manifest: tuple[StandardField, ...]
    types: tuple[StandardType, ...]
    #: The fields that say how well the others are known.
    evidence: frozenset[str]

    def type(self, key: str) -> StandardType | None:
        return next((item for item in self.types if item.key == key), None)

    def type_of(self, card_key: str) -> StandardType | None:
        return self.type(card_key.partition(".")[0])


def _load_field(raw: Mapping[str, Any], names: tuple[tuple[str, str], ...] = ()) -> StandardField:
    options = raw.get("options") or ()
    return StandardField(
        key=raw["key"],
        label=raw["label"],
        kind=raw.get("kind", "long_text"),
        required=raw.get("required") == "true",
        hint=raw.get("hint", ""),
        options=names if options == "fields" else tuple((item, item) for item in options),
        fields=tuple(_load_field(item, names) for item in raw.get("fields") or ()),
        links=raw.get("links", ""),
        linked_as=raw.get("as", ""),
        names=raw.get("names", ""),
    )


def _load_standard(path: Path) -> Standard:
    raw = read_yaml(path.read_text(encoding="utf-8"))
    version = _VERSION.fullmatch(raw["standard"])
    if version is None:
        raise ValueError(f"{path.name} names no version of the standard")
    types = []
    for item in raw["types"]:
        own = [item["text"], *item["fields"]]
        names = tuple((entry["key"], entry["label"]) for entry in own)
        types.append(
            StandardType(
                key=item["key"],
                label=item["label"],
                text=replace(_load_field(item["text"]), required=True),
                fields=tuple(_load_field(entry, names) for entry in item["fields"])
                + tuple(_load_field(entry, names) for entry in raw["common"]),
            )
        )
    return Standard(
        id=raw["standard"],
        number=int(version.group(1)),
        manifest=tuple(_load_field(item) for item in raw["manifest"]),
        types=tuple(types),
        evidence=frozenset(item["key"] for item in raw["common"]),
    )


@lru_cache(maxsize=8)
def load_standards(folder: Path = STANDARDS_FOLDER) -> dict[str, Standard]:
    """Every version this copy knows, the oldest first."""
    loaded = sorted(
        (_load_standard(path) for path in folder.glob("v*.yaml")), key=lambda item: item.number
    )
    return {item.id: item for item in loaded}


def latest_standard(folder: Path = STANDARDS_FOLDER) -> Standard:
    return list(load_standards(folder).values())[-1]


# -- values ------------------------------------------------------------------------------


def _is_empty(value: Any) -> bool:
    return (
        value is None or value in ("", [], {}, ()) or (isinstance(value, str) and not value.strip())
    )


def _rows_wanted(item: StandardField) -> str:
    """How a list of rows is written, in words and as an example."""
    first = next((entry for entry in item.fields if entry.required), item.fields[0])
    fields = ", ".join(
        f"{entry.key} (required)" if entry.required else entry.key for entry in item.fields
    )
    return (
        f"“{item.key}” is a list of rows. Begin every row with “- {first.key}: …” on its own "
        f"line below “{item.key}:”. The fields of a row are: {fields}. When there is nothing "
        f"to list, leave “{item.key}” out"
    )


class _Values:
    """Reads the values of one card or of the manifest, and says what is wrong."""

    def __init__(self, file: str) -> None:
        self.file = file
        self.problems: list[Problem] = []

    def wrong(self, path: str, message: str, code: str = "invalid") -> None:
        self.problems.append(Problem(self.file, path, code, message))

    def read_all(
        self, fields: Sequence[StandardField], raw: Mapping[str, Any], prefix: str = ""
    ) -> dict[str, Any]:
        known = {item.key: item for item in fields}
        for name in sorted(set(map(str, raw)) - set(known)):
            self.wrong(
                f"{prefix}{name}",
                f"There is no such field. The fields here are: {', '.join(known)}",
                "unknown_field",
            )
        values = {}
        for key, item in known.items():
            value = self._read(item, raw.get(key), f"{prefix}{key}")
            if value is not None:
                values[key] = value
        return values

    def _read(self, item: StandardField, raw: Any, path: str) -> Any:
        if _is_empty(raw):
            return None
        if item.kind == "group":
            if not isinstance(raw, Mapping):
                names = ", ".join(entry.key for entry in item.fields)
                self.wrong(path, f"These fields are expected inside: {names}")
                return None
            return self.read_all(item.fields, raw, f"{path}.") or None
        if item.kind == "rows":
            return self._rows(item, raw, path)
        if item.kind in ("choices", "list"):
            entries = [raw] if isinstance(raw, str) else raw
            if not isinstance(entries, (list, tuple)) or len(entries) > MAX_ROWS:
                self.wrong(path, f"A list of at most {MAX_ROWS} entries is expected")
                return None
            simple = replace(item, kind="choice" if item.kind == "choices" else "text")
            read = [
                self._read(simple, entry, f"{path}[{index}]") for index, entry in enumerate(entries)
            ]
            return list(dict.fromkeys(entry for entry in read if entry is not None)) or None
        return self._one(item, raw, path)

    def _rows(self, item: StandardField, raw: Any, path: str) -> list[dict[str, Any]] | None:
        if isinstance(raw, str) and len(item.fields) > 1:
            self.wrong(path, f"One text is written here. {_rows_wanted(item)}")
            return None
        rows = [raw] if isinstance(raw, (str, Mapping)) else raw
        if not isinstance(rows, (list, tuple)) or len(rows) > MAX_ROWS:
            self.wrong(path, f"A list of at most {MAX_ROWS} rows is expected")
            return None
        read = []
        for index, row in enumerate(rows):
            where = f"{path}[{index}]"
            if isinstance(row, str) and len(item.fields) == 1:
                row = {item.fields[0].key: row}
            if not isinstance(row, Mapping):
                self.wrong(where, f"One text is written here. {_rows_wanted(item)}")
                continue
            values = self.read_all(item.fields, row, f"{where}.")
            if values:
                read.append(values)
        return read or None

    def _one(self, item: StandardField, raw: Any, path: str) -> str | None:
        if not isinstance(raw, (str, int, float, date)) or isinstance(raw, bool):
            self.wrong(path, "A text is expected")
            return None
        text = str(raw).strip()
        if item.kind == "choice":
            wanted = " ".join(text.split()).casefold()
            for value, label in item.options:
                if wanted in (value.casefold(), label.casefold()):
                    return value
            choices = ", ".join(value for value, _label in item.options)
            self.wrong(path, f"One of these is expected: {choices}")
            return None
        limit = MAX_LONG_TEXT if item.kind == "long_text" else MAX_TEXT
        if len(text) > limit:
            self.wrong(path, f"At most {limit} characters", "too_long")
            return None
        if item.kind == "date":
            try:
                return date.fromisoformat(text).isoformat()
            except ValueError:
                self.wrong(path, "A date is expected, for example 2027-01-31")
                return None
        if item.names and not (text.startswith(f"{item.names}.") and _CARD_KEY.fullmatch(text)):
            self.wrong(path, f"The key of a card is expected, for example {item.names}.support")
            return None
        return text


def read_values(
    card_type: StandardType, raw: Mapping[str, Any], file: str = ""
) -> tuple[dict[str, Any], list[Problem]]:
    """The values to keep, and what cannot be kept at all."""
    reader = _Values(file)
    return reader.read_all(card_type.fields, raw), reader.problems


def read_manifest(
    standard: Standard, raw: Mapping[str, Any], file: str = MANIFEST_FILE
) -> tuple[dict[str, Any], list[Problem]]:
    reader = _Values(file)
    return reader.read_all(standard.manifest, raw), reader.problems


def _missing_inside(item: StandardField, value: Any, path: str) -> Iterable[tuple[str, str]]:
    rows = [(path, value)] if item.kind == "group" else []
    if item.kind == "rows":
        rows = [(f"{path}[{index}]", row) for index, row in enumerate(value)]
    for where, row in rows:
        for entry in item.fields:
            if entry.required and _is_empty(row.get(entry.key)):
                yield f"{where}.{entry.key}", entry.label


def missing_in_manifest(
    standard: Standard, manifest: Mapping[str, Any]
) -> Iterable[tuple[str, str]]:
    """The required parts of its rows, such as the address of a source."""
    for item in standard.manifest:
        if not _is_empty(manifest.get(item.key)):
            yield from _missing_inside(item, manifest[item.key], item.key)


def missing_values(
    standard: Standard,
    card_type: StandardType,
    values: Mapping[str, Any],
    text: str,
    file: str = "",
) -> list[Problem]:
    """What a complete card still needs: every required field is filled, or it is written
    down as not known or not applicable, and every filled field has a source."""
    problems: list[Problem] = []

    def add(path: str, code: str, message: str) -> None:
        problems.append(Problem(file, path, code, message))

    asked = {row.get("field") for row in values.get("unknown") or ()}
    not_applicable = set(values.get("not_applicable") or ())
    confirmed = {name for row in values.get("sources") or () for name in row.get("about") or ()}
    if _is_empty(text):
        add(
            card_type.text.key,
            "required",
            f"“{card_type.text.label}” is missing: write it as the text of the card",
        )
    for item in card_type.fields:
        value = values.get(item.key)
        if _is_empty(value):
            if item.required and item.key in standard.evidence:
                add(item.key, "required", f"“{item.label}” is missing: name what it is from")
            elif item.required and item.key not in asked | not_applicable:
                add(
                    item.key,
                    "required",
                    f"“{item.label}” is missing. Fill it, or write a question about it under "
                    "“unknown”, or list it under “not_applicable”",
                )
            continue
        for path, label in _missing_inside(item, value, item.key):
            add(path, "required", f"“{label}” is missing in this row")
        if item.key in not_applicable:
            add("not_applicable", "contradiction", f"“{item.key}” does not apply, but it is filled")
    if "sources" in values:
        filled = [card_type.text, *card_type.fields]
        for item in filled:
            empty = _is_empty(text if item is card_type.text else values.get(item.key))
            if empty or item.key in standard.evidence or item.key in confirmed | asked:
                continue
            add(
                item.key,
                "no_source",
                f"No source confirms “{item.label}”. Name it under “about” of a source, or "
                "write a question about it under “unknown”",
            )
    return problems


def links_of(card_type: StandardType, values: Mapping[str, Any]) -> list[tuple[str, str, str, str]]:
    """The cards a card names: (field, link kind, expected type, key)."""
    found = []

    def collect(fields: Sequence[StandardField], row: Mapping[str, Any], prefix: str) -> None:
        for item in fields:
            value = row.get(item.key)
            if _is_empty(value):
                continue
            if item.links:
                found.append((f"{prefix}{item.key}", item.linked_as, item.links, str(value)))
            elif item.kind == "group":
                collect(item.fields, value, f"{prefix}{item.key}.")
            elif item.kind == "rows":
                for index, entry in enumerate(value):
                    collect(item.fields, entry, f"{prefix}{item.key}[{index}].")

    collect(card_type.fields, values, "")
    return found


# -- what must not be in a description ---------------------------------------------------

_SECRETS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    # user:password@host in an address
    re.compile(r"[a-z][a-z0-9+.-]*://[^/\s:@<>{}$]+:[^/\s@<>{}$]+@", re.IGNORECASE),
    re.compile(
        r"(?:password|passwd|pwd|secret|api[ _-]?key|token)[\"']?\s*[=:]\s*[\"']?"
        r"(?=[^\s\"'<>{}$]*\d)[^\s\"'<>{}$]{6,}",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:sk|pk|rk)[-_](?:live|test|proj|ant)?[-_]?[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}|\bglpat-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b|\bxox[abpr]-[A-Za-z0-9-]{10,}"),
    # a signature or a key among the parameters of an address
    re.compile(r"[?&](?:key|sig|signature|auth|x-amz-signature)=[^\s&<>{}$]{8,}", re.IGNORECASE),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."),
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_MAX_CODE_LINES = 15


def _texts(value: Any, path: str) -> Iterable[tuple[str, str]]:
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield from _texts(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from _texts(item, f"{path}[{index}]")
    elif isinstance(value, str):
        yield path, value


def forbidden_content(values: Mapping[str, Any], file: str = "") -> list[Problem]:
    """Passwords and keys stop the check. A person's address and copied code are pointed
    at: only the author can tell whether they belong there. The text is never repeated."""
    problems = []
    for path, text in _texts(values, ""):
        if any(pattern.search(text) for pattern in _SECRETS):
            message = (
                "This looks like a password or a key. Take it out and replace it at its source"
            )
            problems.append(Problem(file, path, "secret", message))
        elif _EMAIL.search(text):
            message = "There is an email address. A description holds no data about people"
            problems.append(Problem(file, path, "personal_data", message, WARNING))
        blocks = re.findall(r"```.*?\n(.*?)```", text, re.DOTALL)
        if any(block.count("\n") > _MAX_CODE_LINES for block in blocks):
            message = "Say what the code does and name its file instead of copying it"
            problems.append(Problem(file, path, "source_code", message, WARNING))
    return problems


# -- the folder --------------------------------------------------------------------------


@dataclass(frozen=True)
class DescribedCard:
    key: str
    title: str
    #: The text of the card: the meaning, the purpose or the definition.
    text: str
    values: dict[str, Any] = field(default_factory=dict)

    @property
    def file(self) -> str:
        return card_file(self.key)


@dataclass(frozen=True)
class Description:
    standard: Standard | None
    manifest: dict[str, Any]
    cards: tuple[DescribedCard, ...]
    problems: tuple[Problem, ...]
    #: What to add to follow the latest version of the standard, when this is an older one.
    upgrade: tuple[Problem, ...] = ()

    @property
    def ok(self) -> bool:
        return not any(problem.level == ERROR for problem in self.problems)


def card_file(key: str) -> str:
    return f"{CARDS_FOLDER}/{key}.md"


def valid_key(standard: Standard, key: str) -> bool:
    return (
        len(key) <= MAX_KEY and bool(_CARD_KEY.fullmatch(key)) and standard.type_of(key) is not None
    )


def _own_files(files: Mapping[str, str]) -> dict[str, str]:
    """The files of the description by their path in its folder, which may lie deeper."""
    paths = {path.replace("\\", "/").lstrip("/"): text for path, text in files.items()}
    named = [path for path in paths if path.rpartition("/")[2] == MANIFEST_FILE]
    root = min(named, key=lambda path: (path.count("/"), path)).removesuffix(MANIFEST_FILE)
    cards = re.compile(re.escape(f"{root}{CARDS_FOLDER}/") + r"[^/]+\.md")
    return {
        path[len(root) :]: text
        for path, text in sorted(paths.items())
        if path == f"{root}{MANIFEST_FILE}" or cards.fullmatch(path)
    }


def _front_matter(text: str) -> tuple[str, str] | None:
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").split("\n")
    if lines[0].rstrip() != "---":
        return None
    for index, line in enumerate(lines[1:], 1):
        if line.rstrip() == "---":
            return "\n".join(lines[1:index]), "\n".join(lines[index + 1 :]).strip()
    return None


def _yaml_map(text: str, file: str, first_line: int, problems: list[Problem]) -> dict[str, Any]:
    try:
        value = read_yaml(text, first_line)
    except YamlError as error:
        problems.append(Problem(file, "", "unreadable", f"Line {error.line}: {error}"))
        return {}
    if not isinstance(value, dict):
        problems.append(Problem(file, "", "unreadable", 'Lines "name: value" are expected'))
        return {}
    return value


def _read_card(standard: Standard, file: str, content: str, problems: list[Problem]) -> Any:
    if len(content) > MAX_FILE:
        problems.append(Problem(file, "", "too_long", f"At most {MAX_FILE} characters"))
        return None
    parts = _front_matter(content)
    if parts is None:
        message = "The file starts with “---”, the fields of the card and a second “---”"
        problems.append(Problem(file, "", "unreadable", message))
        return None
    before = len(problems)
    raw = _yaml_map(parts[0], file, 2, problems)
    if len(problems) > before:
        return None
    key, title = str(raw.pop("key", "") or ""), str(raw.pop("title", "") or "").strip()
    if not valid_key(standard, key):
        types = ", ".join(f"{item.key}.name" for item in standard.types)
        message = f"A key in small letters is expected, one of: {types}"
        problems.append(Problem(file, "key", "invalid", message))
        return None
    if file != card_file(key):
        problems.append(
            Problem(file, "key", "invalid", f"The file of this card is {card_file(key)}")
        )
        return None
    if not 1 <= len(title) <= MAX_TITLE:
        problems.append(Problem(file, "title", "required", f"1 to {MAX_TITLE} characters"))
    card_type = standard.type_of(key)
    if len(parts[1]) > MAX_BODY:
        problems.append(
            Problem(file, card_type.text.key, "too_long", f"At most {MAX_BODY} characters")
        )
    values, wrong = read_values(card_type, raw, file)
    problems += wrong
    return DescribedCard(key, title, parts[1], values)


def _named_cards(
    standard: Standard, manifest: Mapping[str, Any], cards: Sequence[DescribedCard]
) -> Iterable[Problem]:
    """Every card that is named is in the folder, and there is one system."""
    keys = {card.key for card in cards}
    systems = sorted(key for key in keys if key.startswith("system."))
    named = str(manifest.get("system") or "")
    if named and named not in systems:
        message = f"The card {named} is not in the folder"
        yield Problem(MANIFEST_FILE, "system", "not_found", message)
    for key in systems:
        if named and key != named:
            message = "A description is about one system. Describe the other one in its own folder"
            yield Problem(card_file(key), "key", "second_system", message)
    for card in cards:
        for path, _kind, wanted, key in links_of(standard.type_of(card.key), card.values):
            if not key.startswith(f"{wanted}."):
                message = f"The key of a card is expected, for example {wanted}.name"
                yield Problem(card.file, path, "invalid", message)
            elif key not in keys:
                message = f"The card {key} is not in the folder"
                yield Problem(card.file, path, "not_found", message)
            elif key == card.key:
                yield Problem(card.file, path, "invalid", "A card cannot name itself")


def _check(
    standard: Standard, manifest: Mapping[str, Any], cards: Sequence[DescribedCard]
) -> list[Problem]:
    problems = [
        Problem(MANIFEST_FILE, item.key, "required", f"“{item.label}” is missing")
        for item in standard.manifest
        if item.required and _is_empty(manifest.get(item.key))
    ]
    problems += [
        Problem(MANIFEST_FILE, path, "required", f"“{label}” is missing in this row")
        for path, label in missing_in_manifest(standard, manifest)
    ]
    problems += _named_cards(standard, manifest, cards)
    problems += forbidden_content(manifest, MANIFEST_FILE)
    for card in cards:
        card_type = standard.type_of(card.key)
        problems += missing_values(standard, card_type, card.values, card.text, card.file)
        named = {"title": card.title, card_type.text.key: card.text, **card.values}
        problems += forbidden_content(named, card.file)
    return problems


def _upgrade(
    latest: Standard, manifest: Mapping[str, Any], cards: Sequence[DescribedCard]
) -> list[Problem]:
    """The same description, looked at with the latest version."""
    message = f"Write {latest.id} once the rest of this list is done"
    problems = [Problem(MANIFEST_FILE, "standard", "newer_standard", message)]
    read, wrong = read_manifest(latest, manifest)
    problems += wrong
    moved = []
    for card in cards:
        card_type = latest.type_of(card.key)
        if card_type is None:
            message = f"{latest.id} has no cards of this type"
            problems.append(Problem(card.file, "key", "unknown_field", message))
            continue
        values, wrong = read_values(card_type, card.values, card.file)
        problems += wrong
        moved.append(replace(card, values=values))
    return problems + [item for item in _check(latest, read, moved) if item.level == ERROR]


def read_description(files: Mapping[str, str], folder: Path = STANDARDS_FOLDER) -> Description:
    """Everything the folder says, and everything that is wrong with it at once."""
    if not any(path.replace("\\", "/").rpartition("/")[2] == MANIFEST_FILE for path in files):
        message = "This file is missing, so this is not the folder of a description"
        return Description(None, {}, (), (Problem(MANIFEST_FILE, "", "not_found", message),))
    own = _own_files(files)
    problems: list[Problem] = []
    raw = _yaml_map(own.pop(MANIFEST_FILE), MANIFEST_FILE, 1, problems)
    if problems:
        return Description(None, {}, (), tuple(problems))
    standards = load_standards(folder)
    standard = standards.get(str(raw.get("standard") or ""))
    if standard is None:
        message = f"This version is not known here. Known: {', '.join(standards)}"
        problem = Problem(MANIFEST_FILE, "standard", "unknown_standard", message)
        return Description(None, {}, (), (problem,))
    manifest, wrong = read_manifest(standard, raw)
    problems += wrong
    if len(own) > MAX_CARDS:
        message = f"At most {MAX_CARDS} cards"
        problems.append(Problem(CARDS_FOLDER, "", "too_many", message))
        return Description(standard, manifest, (), tuple(problems))
    cards = []
    for file, content in own.items():
        card = _read_card(standard, file, content, problems)
        if card is not None:
            cards.append(card)
    order = [item.key for item in standard.types]
    cards.sort(key=lambda card: (order.index(card.key.partition(".")[0]), card.key))
    # A value that could not be read is already named; it is not missing as well.
    named = {(problem.file, re.split(r"[.\[]", problem.field)[0]) for problem in problems}
    broken = {problem.file for problem in problems if not problem.field or problem.field == "key"}
    for problem in _check(standard, manifest, cards):
        unread = problem.code == "not_found" and any(
            f" {file.removeprefix(CARDS_FOLDER + '/').removesuffix('.md')} " in problem.message
            for file in broken
        )
        first = re.split(r"[.\[]", problem.field)[0]
        if not unread and (problem.code != "required" or (problem.file, first) not in named):
            problems.append(problem)
    newest = latest_standard(folder)
    upgrade = _upgrade(newest, manifest, cards) if newest.number > standard.number else []
    return Description(standard, manifest, tuple(cards), tuple(problems), tuple(upgrade))


def _ordered(fields: Sequence[StandardField], values: Mapping[str, Any]) -> dict[str, Any]:
    """The values in the order of the standard, so that the same card is the same file."""
    ordered: dict[str, Any] = {}
    for item in fields:
        value = values.get(item.key)
        if _is_empty(value):
            continue
        if item.kind == "group":
            value = _ordered(item.fields, value)
        elif item.kind == "rows":
            value = [_ordered(item.fields, row) for row in value]
        ordered[item.key] = value
    return ordered


def write_description(
    standard: Standard, manifest: Mapping[str, Any], cards: Iterable[DescribedCard]
) -> dict[str, str]:
    """The files of the folder. Reading them gives the same description."""
    files = {
        MANIFEST_FILE: write_yaml(
            {**_ordered(standard.manifest, manifest), "standard": standard.id}
        )
    }
    for card in sorted(cards, key=lambda item: item.key):
        head = {
            "key": card.key,
            "title": card.title,
            **_ordered(standard.type_of(card.key).fields, card.values),
        }
        files[card.file] = f"---\n{write_yaml(head)}---\n\n{card.text.strip()}\n"
    return files


def card_standard(
    standard: Standard, card: DescribedCard, manifest: Mapping[str, Any]
) -> dict[str, Any]:
    """What a card of the knowledge base keeps beside its text. The card of the system
    also carries the manifest, so both are published together."""
    kept: dict[str, Any] = {
        "version": standard.id,
        "type": card.key.partition(".")[0],
        "fields": card.values,
    }
    if card.key == manifest.get("system"):
        kept["manifest"] = dict(manifest)
    return kept


# -- the command -------------------------------------------------------------------------


def read_folder(folder: Path) -> dict[str, str]:
    """Only the files of a description. Nothing else in the folder is opened."""
    paths = [folder / MANIFEST_FILE, *sorted((folder / CARDS_FOLDER).glob("*.md"))]
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
        for path in paths
        if path.is_file()
    }


def _report(description: Description) -> str:
    lines = []
    for title, problems in (
        ("ERRORS", [item for item in description.problems if item.level == ERROR]),
        ("CHECK THESE", [item for item in description.problems if item.level == WARNING]),
        ("TO FOLLOW THE LATEST VERSION OF THE STANDARD", description.upgrade),
    ):
        if problems:
            lines.append(f"{title} ({len(problems)})")
            lines += [
                f"  {item.file}{f' · {item.field}' if item.field else ''}: {item.message}"
                for item in problems
            ]
    questions = [
        f"  {card.file} · {row.get('field')}: {row.get('question')}"
        for card in description.cards
        for row in card.values.get("unknown") or ()
    ]
    if questions:
        lines += [f"NOT KNOWN, FOR THE OWNER OF THE SYSTEM ({len(questions)})", *questions]
    lines.append(f"{len(description.cards)} cards. {'Ready' if description.ok else 'Not ready'}")
    return "\n".join(lines)


def main(arguments: Sequence[str]) -> int:
    names = [item for item in arguments if not item.startswith("--")]
    if len(names) != 1 or not Path(names[0]).is_dir():
        print("usage: check_description.py <folder of the description> [--json]", file=sys.stderr)
        return 2
    description = read_description(read_folder(Path(names[0])))
    if "--json" not in arguments:
        print(_report(description))
        return 0 if description.ok else 1
    if not description.ok:
        print(_report(description), file=sys.stderr)
        return 1
    cards = [
        {
            "card_key": card.key,
            "title": card.title,
            "description": card.text,
            "standard": card_standard(description.standard, card, description.manifest),
        }
        for card in description.cards
    ]
    print(json.dumps(cards, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
