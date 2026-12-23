"""The folder of a knowledge base that comes with an extension, and the structure of one a
company starts from (ADR 0086 §13).

A base that describes a system is the folder of the system description standard, exactly as
the describe-system skill writes it. Any other base is the same kind of folder:

    knowledge-base.yaml       what the base is, and the types of its cards
    cards/first-setup.md      one file per card, named by its key

Everything is checked when the package is built and again when it is uploaded, so that an
installation never publishes half of a base. Nothing here reads a database or a disk.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

import yaml

from core.application.knowledge_base.models import (
    LANGUAGES,
    MAX_BASE_DESCRIPTION,
    MAX_BASE_NAME,
    MAX_LABEL,
    MAX_LABELS,
    BaseKind,
    Card,
    FieldError,
    Relation,
    parse_card,
    valid_card_key,
    validate_card,
)
from core.application.knowledge_base.relation_kinds import BUILT_IN
from core.application.knowledge_base.schema import (
    MAX_TYPES,
    CardType,
    change_values,
    parse_type,
    publication_problems,
)
from core.application.knowledge_base.system_cards import change_standard, linked_keys
from core.application.knowledge_base.system_standard import (
    CARDS_FOLDER,
    ERROR,
    MAX_CARDS,
    MAX_FILE,
    Description,
    Problem,
    card_standard,
    forbidden_content,
    read_description,
)
from core.application.knowledge_base.system_standard import MANIFEST_FILE as SYSTEM_FILE

BASE_FILE = "knowledge-base.yaml"
BASE_FORMAT = "knowledge-base/v1"
#: The text of one base, all its files together.
MAX_TEXT = 5_000_000
#: Its cards and the file about the base.
MAX_FILES = MAX_CARDS + 1
MAX_APPLIES_TO = 500

_BASE_KEYS = frozenset(
    {
        "applies_to",
        "description",
        "format",
        "kind",
        "language",
        "name",
        "types",
        "verified_on",
    }
)
_CARD_KEYS = frozenset(
    {
        "applies_to",
        "categories",
        "fields",
        "relations",
        "review_by",
        "sources",
        "tags",
        "title",
        "type",
        "valid_from",
        "valid_to",
        "verified_on",
    }
)
_TEMPLATE_KEYS = frozenset(
    {"categories", "description", "id", "kind", "knowledge_template_id", "name", "types"}
)
_CARD_FILE = re.compile(re.escape(CARDS_FOLDER) + r"/([^/]+)\.md")
#: Kinds a package may name; the description of a system has its own folder.
_BASE_KINDS = (BaseKind.GENERAL.value, BaseKind.CATALOGUE.value)


@dataclass(frozen=True, slots=True)
class PackagedBase:
    """What a package says a base holds. The cards name their type and each other by key."""

    name: str
    description: str
    language: str
    kind: str
    types: tuple[CardType, ...]
    cards: Mapping[str, Card]
    problems: tuple[Problem, ...] = ()

    @property
    def errors(self) -> list[Problem]:
        return [item for item in self.problems if item.level == ERROR]


@dataclass(frozen=True, slots=True)
class BaseTemplate:
    """An empty structure: types with their fields, and categories to choose from."""

    name: str
    description: str
    kind: str
    types: tuple[CardType, ...]
    categories: tuple[str, ...]


class _PlainLoader(yaml.SafeLoader):
    """YAML without references: a short file could otherwise grow without end."""

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("References between values are not supported here")
        return super().compose_node(parent, index)


def content_hash(files: Mapping[str, str]) -> str:
    """The same files give the same hash, whatever order they are in."""
    digest = hashlib.sha256()
    for path in sorted(files):
        for text in (path, files[path]):
            content = text.encode()
            digest.update(f"{len(content)}:".encode() + content)
    return digest.hexdigest()


def problem_text(problems: Iterable[Problem], limit: int = 5) -> str:
    """The first problems in one line, for a package that is refused."""
    found = list(problems)
    named = "; ".join(
        f"{' '.join(filter(None, (item.file, item.field)))}: {item.message}"
        for item in found[:limit]
    )
    return f"{named}; and {len(found) - limit} more" if len(found) > limit else named


def _text(value: Any) -> str:
    return " ".join(str("" if value is None else value).split())


def _map(text: str, file: str, problems: list[Problem]) -> dict[str, Any]:
    try:
        # The loader makes plain values only, like yaml.safe_load.
        value = yaml.load(text, Loader=_PlainLoader)  # nosec B506
    except (yaml.YAMLError, ValueError) as error:
        mark = getattr(error, "problem_mark", None)
        where = f", line {mark.line + 1}" if mark else ""
        reason = getattr(error, "problem", None) or str(error)
        problems.append(
            Problem(file, "", "unreadable", f"This is not readable YAML{where}: {reason}")
        )
        return {}
    if not isinstance(value, dict):
        problems.append(Problem(file, "", "invalid", "Lines “name: value” are expected"))
        return {}
    return {str(key): item for key, item in value.items()}


def _unknown(raw: Mapping[str, Any], known: Iterable[str], file: str) -> list[Problem]:
    return [
        Problem(file, name, "unknown_field", "There is no such field")
        for name in sorted(set(raw) - set(known))
    ]


def _as_problems(errors: Iterable[FieldError], file: str) -> list[Problem]:
    return [Problem(file, error.path, error.code, error.message) for error in errors]


def _day(value: Any, file: str, field: str, problems: list[Problem]) -> str:
    text = value.isoformat() if isinstance(value, date) else _text(value)
    if not text:
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        message = "A date is expected, for example 2027-01-31"
        problems.append(Problem(file, field, "invalid", message))
        return ""


def _area(value: Any, file: str, problems: list[Problem]) -> str:
    text = _text(value)
    if len(text) > MAX_APPLIES_TO:
        message = f"At most {MAX_APPLIES_TO} characters"
        problems.append(Problem(file, "applies_to", "too_long", message))
    return text


def _types(raw: Any, file: str, problems: list[Problem]) -> tuple[CardType, ...]:
    if raw in (None, ""):
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_TYPES:
        message = f"A list of at most {MAX_TYPES} types is expected"
        problems.append(Problem(file, "types", "invalid", message))
        return ()
    types: dict[str, CardType] = {}
    for index, item in enumerate(raw):
        path = f"types[{index}]"
        if not isinstance(item, Mapping):
            problems.append(Problem(file, path, "invalid", "A type is expected"))
            continue
        card_type, errors = parse_type(item)
        problems += _as_problems([error.under(path) for error in errors], file)
        if card_type.name.casefold() in types:
            problems.append(Problem(file, f"{path}.name", "duplicate", "Two types have this name"))
        types.setdefault(card_type.name.casefold(), card_type)
    return tuple(types.values())


def _about(
    raw: Mapping[str, Any], file: str, problems: list[Problem], kinds: Iterable[str] = _BASE_KINDS
) -> tuple[str, str, str]:
    """Name, description and kind, as an administrator would write them."""
    name, description = _text(raw.get("name")), _text(raw.get("description"))
    kind = _text(raw.get("kind")) or BaseKind.GENERAL.value
    if not 1 <= len(name) <= MAX_BASE_NAME:
        problems.append(Problem(file, "name", "required", f"1 to {MAX_BASE_NAME} characters"))
    if len(description) > MAX_BASE_DESCRIPTION:
        message = f"At most {MAX_BASE_DESCRIPTION} characters"
        problems.append(Problem(file, "description", "too_long", message))
    if kind not in kinds:
        message = f"One of {', '.join(kinds)}. A system is described in the folder of {SYSTEM_FILE}"
        problems.append(Problem(file, "kind", "invalid", message))
    return name, description, kind


def _language(value: Any, file: str, problems: list[Problem]) -> str:
    language = _text(value).lower() or "en"
    if language not in LANGUAGES:
        problems.append(Problem(file, "language", "invalid", "This language is not supported"))
        return "en"
    return language


# -- a card ------------------------------------------------------------------------------


def _front_matter(text: str) -> tuple[str, str] | None:
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").split("\n")
    if lines[0].rstrip() != "---":
        return None
    for index, line in enumerate(lines[1:], 1):
        if line.rstrip() == "---":
            return "\n".join(lines[1:index]), "\n".join(lines[index + 1 :]).strip()
    return None


def _card_type(
    raw: Mapping[str, Any], types: Iterable[CardType], file: str, problems: list[Problem]
) -> CardType | None:
    name = _text(raw.get("type"))
    if not name:
        return None
    found = next((item for item in types if item.name.casefold() == name.casefold()), None)
    if found is None:
        message = f"{BASE_FILE} has no such type"
        problems.append(Problem(file, "type", "not_found", message))
    return found


def _sources(card: Card, file: str) -> list[Problem]:
    if not card.sources:
        message = "Say where this is from: a title, and an address when there is one"
        return [Problem(file, "sources", "required", message)]
    return [
        Problem(
            file, f"sources[{index}]", "invalid", "A package has no stored files. Name the address"
        )
        for index, source in enumerate(card.sources)
        if source.get("file_id")
    ]


def _read_card(
    key: str, text: str, manifest: Mapping[str, Any], types: tuple[CardType, ...]
) -> tuple[Card | None, list[Problem]]:
    file, problems = f"{CARDS_FOLDER}/{key}.md", []
    if len(text) > MAX_FILE:
        return None, [Problem(file, "", "too_long", f"At most {MAX_FILE} characters")]
    if not valid_card_key(key):
        return None, [Problem(file, "", "invalid", "A file name without spaces is expected")]
    parts = _front_matter(text)
    if parts is None:
        message = "The card starts with its fields between two lines of ---"
        return None, [Problem(file, "", "invalid", message)]
    raw = _map(parts[0], file, problems)
    if problems:
        return None, problems
    problems += _unknown(raw, _CARD_KEYS, file)
    card_type = _card_type(raw, types, file, problems)
    values, errors = change_values(card_type, {}, raw.get("fields") or {})
    if card_type is not None and not errors:
        errors += publication_problems(card_type, values)
    content = {
        name: raw.get(name)
        for name in ("title", "categories", "tags", "sources", "relations", "review_by")
    }
    dates = {name: raw.get(name) for name in ("valid_from", "valid_to")}
    card, more = parse_card({**content, **dates, "description": parts[1]})
    errors += [*more, *validate_card(card, publishing=True)]
    problems += _as_problems(errors, file)
    card = replace(
        card,
        entity_type=card_type.name if card_type else "",
        fields=values,
        verified_on=_day(raw.get("verified_on"), file, "verified_on", problems)
        or str(manifest["verified_on"]),
        applies_to=_area(raw.get("applies_to"), file, problems) or str(manifest["applies_to"]),
    )
    problems += _sources(card, file)
    if not card.verified_on:
        message = f"Say when this was checked, here or for all cards in {BASE_FILE}"
        problems.append(Problem(file, "verified_on", "required", message))
    if not card.applies_to:
        message = f"Say what this holds for, such as the version, here or in {BASE_FILE}"
        problems.append(Problem(file, "applies_to", "required", message))
    problems += forbidden_content({"text": card.description, "fields": values}, file)
    return card, problems


def _links(cards: Mapping[str, Card]) -> list[Problem]:
    """A package links only its own cards, by the kinds every installation has."""
    problems = []
    for key, card in cards.items():
        file = f"{CARDS_FOLDER}/{key}.md"
        for index, link in enumerate(card.relations):
            path = f"relations[{index}]"
            if link.kind not in BUILT_IN:
                message = f"One of {', '.join(BUILT_IN)}"
                problems.append(Problem(file, f"{path}.kind", "invalid", message))
            if link.card not in cards:
                message = "This package has no such card"
                problems.append(Problem(file, f"{path}.card_key", "not_found", message))
            elif link.card == key:
                message = "A card cannot link to itself"
                problems.append(Problem(file, f"{path}.card_key", "invalid", message))
    return problems


def _general(files: Mapping[str, str]) -> PackagedBase:
    problems: list[Problem] = []
    raw = _map(files[BASE_FILE], BASE_FILE, problems)
    if problems:
        return PackagedBase("", "", "en", BaseKind.GENERAL, (), {}, tuple(problems))
    problems += _unknown(raw, _BASE_KEYS, BASE_FILE)
    if _text(raw.get("format")) != BASE_FORMAT:
        problems.append(Problem(BASE_FILE, "format", "invalid", f"“{BASE_FORMAT}” is expected"))
    name, description, kind = _about(raw, BASE_FILE, problems)
    types = _types(raw.get("types"), BASE_FILE, problems)
    manifest = {
        "verified_on": _day(raw.get("verified_on"), BASE_FILE, "verified_on", problems),
        "applies_to": _area(raw.get("applies_to"), BASE_FILE, problems),
    }
    cards: dict[str, Card] = {}
    for path, text in sorted(files.items()):
        named = _CARD_FILE.fullmatch(path)
        if named is None:
            continue
        card, wrong = _read_card(named.group(1), text, manifest, types)
        problems += wrong
        if card is not None:
            cards[named.group(1)] = card
    problems += _links(cards)
    language = _language(raw.get("language"), BASE_FILE, problems)
    return PackagedBase(name, description, language, kind, types, cards, tuple(problems))


def _described_card(
    description: Description, key: str, area: str, problems: list[Problem]
) -> Card | None:
    assert description.standard is not None
    described = next(item for item in description.cards if item.key == key)
    kept = card_standard(description.standard, described, description.manifest)
    standard, errors = change_standard({}, kept, key)
    problems += _as_problems(errors, described.file)
    known = {item.key for item in description.cards}
    links = (Relation(kind, other) for kind, other in linked_keys(standard) if other in known)
    return Card(
        title=described.title,
        description=described.text,
        relations=tuple(link for link in links if link.card != key),
        standard=standard,
        # The standard asks for both once, for the whole description.
        verified_on=str(description.manifest.get("studied_on") or ""),
        applies_to=area,
    )


def _system(files: Mapping[str, str], entry: Mapping[str, Any]) -> PackagedBase:
    description = read_description(files)
    problems = list(description.problems)
    language = _language(entry.get("language"), SYSTEM_FILE, problems)
    system = next(
        (item for item in description.cards if item.key == description.manifest.get("system")), None
    )
    environment = _text(description.manifest.get("environment"))
    title = system.title if system else ""
    about = {
        "name": entry.get("name") or title,
        "description": entry.get("description") or "",
        "kind": BaseKind.SYSTEM.value,
    }
    cards: dict[str, Card] = {}
    if not any(item.level == ERROR for item in problems):
        area = _text(f"{title}, {environment}" if environment else title)[:MAX_APPLIES_TO]
        for item in description.cards:
            card = _described_card(description, item.key, area, problems)
            if card is not None:
                cards[item.key] = card
        # Said only when the description itself is right, so that it is not hidden.
        name, text, _kind = _about(about, SYSTEM_FILE, problems, (BaseKind.SYSTEM.value,))
    else:
        name, text = _text(about["name"]), _text(about["description"])
    return PackagedBase(name, text, language, BaseKind.SYSTEM, (), cards, tuple(problems))


def read_package(files: Mapping[str, str], entry: Mapping[str, Any] | None = None) -> PackagedBase:
    """The base a folder holds, with everything that is wrong with it at once. ``entry`` may
    name a base that describes a system, whose folder has no place for a name."""
    if sum(map(len, files.values())) > MAX_TEXT:
        problem = Problem(
            "", "", "too_long", f"At most {MAX_TEXT // 1_000_000} MB of text in a base"
        )
        return PackagedBase("", "", "en", BaseKind.GENERAL, (), {}, (problem,))
    if len(files) > MAX_FILES:
        problem = Problem(CARDS_FOLDER, "", "too_many", f"At most {MAX_CARDS} cards")
        return PackagedBase("", "", "en", BaseKind.GENERAL, (), {}, (problem,))
    if any("\x00" in text for text in files.values()):
        problem = Problem("", "", "unreadable", "A file of the base is not text")
        return PackagedBase("", "", "en", BaseKind.GENERAL, (), {}, (problem,))
    found = _general(files) if BASE_FILE in files else _system(files, entry or {})
    if not found.cards and not found.errors:
        problem = Problem(CARDS_FOLDER, "", "required", "The base has no cards")
        found = replace(found, problems=(*found.problems, problem))
    return found


def base_snapshot(
    base_id: str, files: Mapping[str, str], entry: Mapping[str, Any]
) -> tuple[dict[str, Any], list[Problem]]:
    """What an installation keeps of a base: its files, and in short what they hold. Only
    the files are ever published; the rest is for lists and previews."""
    found = read_package(files, entry)
    said = {"name": found.name, "description": found.description, "language": found.language}
    snapshot = {
        "knowledge_base_id": base_id,
        "display_name": found.name,
        **said,
        "kind": str(found.kind),
        "card_count": len(found.cards),
        "sha256": content_hash({**files, "": "\n".join(said.values())}),
        "files": dict(files),
    }
    return snapshot, found.errors


# -- a structure to start from -----------------------------------------------------------


def read_template(raw: Mapping[str, Any], file: str = "") -> tuple[BaseTemplate, list[Problem]]:
    problems = _unknown(raw, _TEMPLATE_KEYS, file)
    name, description, kind = _about(raw, file, problems)
    types = _types(raw.get("types"), file, problems)
    listed = raw.get("categories") or []
    categories: dict[str, str] = {}
    if not isinstance(listed, list) or len(listed) > MAX_LABELS:
        message = f"A list of at most {MAX_LABELS} categories is expected"
        problems.append(Problem(file, "categories", "invalid", message))
    else:
        card, errors = parse_card({"categories": listed})
        problems += _as_problems(errors, file)
        categories = {label.casefold(): label for label in card.categories}
    if any(len(label) > MAX_LABEL for label in categories.values()):
        message = f"At most {MAX_LABEL} characters"
        problems.append(Problem(file, "categories", "too_long", message))
    if not types and not categories:
        problems.append(Problem(file, "types", "required", "Add at least one type or category"))
    template = BaseTemplate(name, description, kind, types, tuple(categories.values()))
    return template, problems


__all__ = [
    "BASE_FILE",
    "BASE_FORMAT",
    "MAX_FILES",
    "MAX_TEXT",
    "SYSTEM_FILE",
    "BaseTemplate",
    "PackagedBase",
    "base_snapshot",
    "content_hash",
    "problem_text",
    "read_package",
    "read_template",
]
