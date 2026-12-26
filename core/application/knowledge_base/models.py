"""The knowledge base and its card: what they hold and when that is valid (ADR 0086 §1, §5).

A draft may be incomplete, a published card may not, so :func:`validate_card` takes the
moment into account. Nothing here reads the database: whether a relation's target exists
is checked where the draft is saved and published.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from core.application.canonical_json import canonical_json_hash
from core.application.knowledge_base.access import Audience
from core.application.management.errors import ServiceConflictError, ServiceValidationError

DEFAULT_PASSAGE_CHARS = 1500
DEFAULT_CONTEXT_CHARS = 2500
MAX_BASE_NAME = 200
MAX_BASE_DESCRIPTION = 2000
MAX_TITLE = 300
MAX_DESCRIPTION = 100_000
MAX_SOURCES = 50
MAX_LABELS = 50
MAX_LABEL = 200
MAX_RELATIONS = 200
MAX_WORKFLOWS = 20
MAX_KEY = 200
MAX_STRUCTURED_FIELDS = 200
#: The largest page or row number of a source.
MAX_PLACE = 10_000_000
CATEGORY_SEPARATOR = "/"

#: The base's language and the PostgreSQL dictionary that knows its word forms.
LANGUAGES: dict[str, str] = {
    "da": "danish",
    "de": "german",
    "en": "english",
    "es": "spanish",
    "fi": "finnish",
    "fr": "french",
    "hu": "hungarian",
    "it": "italian",
    "lt": "lithuanian",
    "nl": "dutch",
    "no": "norwegian",
    "pt": "portuguese",
    "ro": "romanian",
    "ru": "russian",
    "sv": "swedish",
    "tr": "turkish",
    # No dictionary ships with PostgreSQL: exact words and search by meaning still work.
    "cs": "simple",
    "et": "simple",
    "lv": "simple",
    "pl": "simple",
    "uk": "simple",
}

_KEY = re.compile(r"[^\s/][^\s]*")


class BaseKind(StrEnum):
    """What a base holds. It tells the agent that designs workflows how to use it."""

    GENERAL = "general"
    SYSTEM = "system"
    CATALOGUE = "catalogue"


class BelongsTo(StrEnum):
    COMPANY = "company"
    WORKSPACE = "workspace"
    PROJECT = "project"


@dataclass(frozen=True, slots=True)
class FieldError:
    """One thing wrong with one field; ``path`` is what the form highlights."""

    path: str
    code: str
    message: str

    def view(self) -> dict[str, str]:
        return {"path": self.path, "code": self.code, "message": self.message}

    def under(self, prefix: str) -> FieldError:
        return FieldError(f"{prefix}.{self.path}", self.code, self.message)


@dataclass(frozen=True, slots=True)
class BaseSpec:
    """What an administrator chooses about a base."""

    name: str
    description: str = ""
    language: str = "en"
    audience: Audience = Audience.ADMINISTRATORS
    owner_user_id: str | None = None
    #: These two guide an agent and never change who may read the base.
    kind: BaseKind = BaseKind.GENERAL
    belongs_to: BelongsTo = BelongsTo.COMPANY
    #: The workspace or project; empty once it was deleted.
    place_id: str | None = None
    passage_chars: int = DEFAULT_PASSAGE_CHARS
    context_chars: int = DEFAULT_CONTEXT_CHARS


@dataclass(frozen=True, slots=True)
class Relation:
    """A typed link. ``card`` is the other card's ID, or its key inside the same base.
    ``kind`` is the code or ID of a kind (relation_kinds.py), or its name as sent."""

    kind: str
    card: str


@dataclass(frozen=True, slots=True)
class Card:
    """The content of a card, as an author writes it."""

    title: str = ""
    description: str = ""
    #: A title and an address, or a file of the base with its version and the place in it.
    sources: tuple[dict[str, Any], ...] = ()
    categories: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    entity_type: str = ""
    review_by: str = ""
    valid_from: str = ""
    valid_to: str = ""
    relations: tuple[Relation, ...] = ()
    #: The workflows this card is about, by ID.
    workflows: tuple[str, ...] = ()
    #: The type whose fields the card has. ``entity_type`` is what the author called it.
    type_id: str = ""
    #: The values of the type's fields, and the system description standard's own, which are kept apart so
    #: that an equal key, such as ``status``, does not conflict.
    fields: dict[str, Any] = field(default_factory=dict)
    standard: dict[str, Any] = field(default_factory=dict)
    #: When the publisher of an extension checked the card, and what it holds for. Only a
    #: base that comes with an extension has them (package_format.py).
    verified_on: str = ""
    applies_to: str = ""

    def content(self) -> dict[str, Any]:
        """The stored content without the type and the structured parts, which have own
        columns."""
        content: dict[str, Any] = {
            "title": self.title,
            "description": self.description,
            "sources": [dict(source) for source in self.sources],
            "categories": list(self.categories),
            "tags": list(self.tags),
            "entity_type": self.entity_type,
            "review_by": self.review_by,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "relations": [{"kind": item.kind, "card_id": item.card} for item in self.relations],
        }
        if self.workflows:
            # Only when there are some, so that older cards keep their hash.
            content["workflows"] = list(self.workflows)
        if self.verified_on:
            content |= {"verified_on": self.verified_on, "applies_to": self.applies_to}
        return content

    def content_hash(self) -> str:
        """Decides whether a card changed. The order of labels and links does not. Neither
        does another version of the same original or another place in it: a row that a new
        price list left as it was needs no new revision."""
        content = self.content()
        content["sources"] = [
            {"file_id": source["file_id"]} if source.get("file_id") else source
            for source in content["sources"]
        ]
        for key in ("categories", "tags"):
            content[key] = sorted(content[key])
        content["relations"] = sorted(
            content["relations"], key=lambda item: (item["kind"], item["card_id"])
        )
        return canonical_json_hash(
            {"content": content, "fields": self.fields, "standard": self.standard}
        )


_CARD_FIELDS = frozenset(Card.__dataclass_fields__) - {"type_id", "verified_on", "applies_to"}
#: The names of a card's own identity, accepted beside its content by the save command.
IDENTITY_FIELDS = frozenset({"card_id", "card_key", "owner_user_id", "base_revision"})


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _labels(value: Any, path: str, errors: list[FieldError], *, tree: bool) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if not isinstance(value, (list, tuple)):
        errors.append(FieldError(path, "invalid", "A list is expected"))
        return ()
    seen: dict[str, str] = {}
    for index, raw in enumerate(value):
        label = _text(raw)
        if tree:
            parts = [part.strip() for part in label.split(CATEGORY_SEPARATOR)]
            label = f" {CATEGORY_SEPARATOR} ".join(part for part in parts if part)
        if len(label) > MAX_LABEL:
            errors.append(
                FieldError(f"{path}[{index}]", "too_long", f"At most {MAX_LABEL} characters")
            )
        elif label:
            seen.setdefault(label.casefold(), label)
    if len(seen) > MAX_LABELS:
        errors.append(FieldError(path, "too_many", f"At most {MAX_LABELS} entries"))
    return tuple(seen.values())


def _number(value: Any) -> int | None:
    if isinstance(value, bool) or not str(value).strip().isdigit():
        return None
    return int(str(value).strip())


def _file_source(item: Mapping[str, Any], path: str, errors: list[FieldError]) -> dict[str, Any]:
    """A file of the base. Its name is filled in where the card is saved."""
    source: dict[str, Any] = {
        "title": _text(item.get("title"))[:MAX_TITLE],
        "url": "",
        "file_id": _text(item["file_id"]),
    }
    for name in ("version", "page", "row"):
        if item.get(name) in (None, ""):
            continue
        number = _number(item[name])
        if number is None or not 1 <= number <= MAX_PLACE:
            errors.append(FieldError(f"{path}.{name}", "invalid", "A number from 1 is expected"))
        else:
            source[name] = number
    if sheet := _text(item.get("sheet")):
        source["sheet"] = sheet[:MAX_LABEL]
    return source


def file_references(sources: Iterable[Mapping[str, Any]]) -> list[tuple[str, int]]:
    """The versions of files that sources name."""
    return [
        (str(source["file_id"]), int(source["version"]))
        for source in sources
        if source.get("file_id") and source.get("version")
    ]


def _sources(value: Any, errors: list[FieldError]) -> tuple[dict[str, Any], ...]:
    if value in (None, ""):
        return ()
    if not isinstance(value, (list, tuple)):
        errors.append(FieldError("sources", "invalid", "A list is expected"))
        return ()
    if len(value) > MAX_SOURCES:
        errors.append(FieldError("sources", "too_many", f"At most {MAX_SOURCES} entries"))
    sources = []
    for index, raw in enumerate(value):
        path = f"sources[{index}]"
        item = raw if isinstance(raw, Mapping) else {"title": raw}
        if _text(item.get("file_id")):
            sources.append(_file_source(item, path, errors))
            continue
        title, url = _text(item.get("title")), _text(item.get("url"))
        if not title and not url:
            continue
        if set(item) - {"title", "url"}:
            errors.append(FieldError(path, "invalid", "A source has a title and a URL"))
        if len(title) > MAX_TITLE or len(url) > 2000:
            errors.append(FieldError(path, "too_long", "The source is too long"))
        # The link is shown to readers, so it opens a page and never runs a script.
        if url and (urlsplit(url).scheme not in {"http", "https"} or not urlsplit(url).netloc):
            errors.append(FieldError(f"{path}.url", "invalid", "An http or https link is expected"))
        sources.append({"title": title, "url": url})
    return tuple(sources)


def _relations(value: Any, errors: list[FieldError]) -> tuple[Relation, ...]:
    if value in (None, ""):
        return ()
    if not isinstance(value, (list, tuple)):
        errors.append(FieldError("relations", "invalid", "A list is expected"))
        return ()
    relations: dict[Relation, None] = {}
    for index, raw in enumerate(value):
        path = f"relations[{index}]"
        item = raw if isinstance(raw, Mapping) else {}
        kind = _text(item.get("kind"))
        card = _text(item.get("card_id")) or _text(item.get("card_key"))
        # Which kinds there are is known where the card is saved: a company has its own.
        if not kind:
            errors.append(FieldError(f"{path}.kind", "required", "Name the kind of link"))
        elif not card:
            errors.append(FieldError(f"{path}.card_id", "required", "Choose a card"))
        else:
            relations.setdefault(Relation(kind, card))
    if len(relations) > MAX_RELATIONS:
        errors.append(FieldError("relations", "too_many", f"At most {MAX_RELATIONS} entries"))
    return tuple(relations)


def _workflows(value: Any, errors: list[FieldError]) -> tuple[str, ...]:
    """IDs, or the objects a card is shown with."""
    if value in (None, ""):
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > MAX_WORKFLOWS:
        message = f"A list of at most {MAX_WORKFLOWS} workflow IDs is expected"
        errors.append(FieldError("workflows", "invalid", message))
        return ()
    ids = [_text(item.get("workflow_id") if isinstance(item, Mapping) else item) for item in value]
    return tuple(dict.fromkeys(item for item in ids if item))


def _date(value: Any, path: str, errors: list[FieldError]) -> str:
    text = value.isoformat() if isinstance(value, date) else _text(value)
    if not text:
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        errors.append(FieldError(path, "invalid", "A date is expected, for example 2027-01-31"))
        return ""


def _structured(value: Any, path: str, errors: list[FieldError]) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, Mapping) or len(value) > MAX_STRUCTURED_FIELDS:
        errors.append(FieldError(path, "invalid", "An object is expected"))
        return {}
    return {str(key): item for key, item in value.items()}


NOT_STORABLE = "There is a character that cannot be stored"


def has_nul(value: Any) -> bool:
    """Text cut from a damaged file may hold a character the database cannot store."""
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, Mapping):
        return any(has_nul(key) or has_nul(item) for key, item in value.items())
    return isinstance(value, (list, tuple)) and any(has_nul(item) for item in value)


def without_nul(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, Mapping):
        return {without_nul(key): without_nul(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [without_nul(item) for item in value]
    return value


def parse_card(raw: Mapping[str, Any]) -> tuple[Card, list[FieldError]]:
    """Read what a client sent. The errors here stop even a draft from being saved."""
    errors = [
        FieldError(without_nul(str(name)), "invalid", NOT_STORABLE)
        for name, value in raw.items()
        if has_nul(name) or has_nul(value)
    ]
    if errors:
        raw = without_nul(raw)
    for name in sorted(set(raw) - _CARD_FIELDS - IDENTITY_FIELDS):
        message = (
            "A status in a card never publishes it. An administrator publishes the draft"
            if name == "status"
            else "The card has no such field"
        )
        errors.append(FieldError(name, "unknown_field", message))
    title, entity_type = _text(raw.get("title")), _text(raw.get("entity_type"))
    description = "" if raw.get("description") is None else str(raw.get("description")).strip()
    for path, text, limit in (
        ("title", title, MAX_TITLE),
        ("entity_type", entity_type, MAX_LABEL),
        ("description", description, MAX_DESCRIPTION),
    ):
        if len(text) > limit:
            errors.append(FieldError(path, "too_long", f"At most {limit} characters"))
    card = Card(
        title=title,
        description=description,
        sources=_sources(raw.get("sources"), errors),
        categories=_labels(raw.get("categories"), "categories", errors, tree=True),
        tags=_labels(raw.get("tags"), "tags", errors, tree=False),
        entity_type=entity_type,
        review_by=_date(raw.get("review_by"), "review_by", errors),
        valid_from=_date(raw.get("valid_from"), "valid_from", errors),
        valid_to=_date(raw.get("valid_to"), "valid_to", errors),
        relations=_relations(raw.get("relations"), errors),
        workflows=_workflows(raw.get("workflows"), errors),
        fields=_structured(raw.get("fields"), "fields", errors),
        standard=_structured(raw.get("standard"), "standard", errors),
    )
    return card, errors


def validate_card(card: Card, *, publishing: bool) -> list[FieldError]:
    """What keeps the card from being saved, or, when ``publishing``, from being published."""
    errors: list[FieldError] = []
    if card.valid_from and card.valid_to and card.valid_to < card.valid_from:
        errors.append(FieldError("valid_to", "invalid", "The end is before the start"))
    if publishing:
        if not card.title:
            errors.append(FieldError("title", "required", "A title is required to publish"))
        if not card.description:
            errors.append(
                FieldError("description", "required", "A description is required to publish")
            )
    return errors


def card_from_row(row: Mapping[str, Any]) -> Card:
    """The card stored in a draft or revision row."""
    card, _ = parse_card(
        {
            **(row.get("content_jsonb") or {}),
            "fields": row.get("fields_jsonb") or {},
            "standard": row.get("standard_jsonb") or {},
        }
    )
    content = row.get("content_jsonb") or {}
    return replace(
        card,
        type_id=str(row.get("type_id") or ""),
        verified_on=str(content.get("verified_on") or ""),
        applies_to=str(content.get("applies_to") or ""),
    )


def same_card(one: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    """Whether two stored rows hold the same text, type and values."""
    return one["content_hash"] == other["content_hash"] and (one.get("type_id") or None) == (
        other.get("type_id") or None
    )


def card_notices(content: Mapping[str, Any], today: date) -> list[str]:
    """Marks on a card that stays available: overdue for a check, or outside its validity."""
    now = today.isoformat()
    notices = []
    if content.get("review_by") and str(content["review_by"]) < now:
        notices.append("review_overdue")
    if content.get("valid_from") and str(content["valid_from"]) > now:
        notices.append("not_yet_valid")
    if content.get("valid_to") and str(content["valid_to"]) < now:
        notices.append("no_longer_valid")
    return notices


def valid_card_key(value: str) -> bool:
    return len(value) <= MAX_KEY and bool(_KEY.fullmatch(value))


def is_uuid(value: Any) -> bool:
    try:
        UUID(str(value))
    except ValueError:
        return False
    return True


def conflict(message: str, code: str, **details: Any) -> ServiceConflictError:
    return ServiceConflictError(message, payload={"error": message, "code": code, **details})


def validation_failed(errors: Iterable[FieldError], *, code: str) -> ServiceValidationError:
    views = [error.view() for error in errors]
    message = "; ".join(f"{view['path']}: {view['message']}" for view in views[:5])
    return ServiceValidationError(
        message, payload={"error": message, "code": code, "errors": views}
    )


def _place(raw: Mapping[str, Any], known: BaseSpec, errors: list[FieldError]) -> BaseSpec:
    """What the base belongs to. Not sent, it stays, also when the place was deleted."""
    if not {"belongs_to", "workspace_id", "project_id"} & set(raw):
        return known
    belongs_to = _text(raw.get("belongs_to", known.belongs_to))
    if belongs_to not in set(BelongsTo):
        errors.append(FieldError("belongs_to", "invalid", f"One of {', '.join(BelongsTo)}"))
        return known
    if belongs_to == BelongsTo.COMPANY:
        return replace(known, belongs_to=BelongsTo.COMPANY, place_id=None)
    name = f"{belongs_to}_id"
    place = _text(raw.get(name)) or (known.place_id if belongs_to == known.belongs_to else "")
    if not is_uuid(place):
        errors.append(FieldError(name, "required", f"Choose a {belongs_to}"))
    return replace(known, belongs_to=BelongsTo(belongs_to), place_id=place or None)


def parse_base(raw: Mapping[str, Any], *, current: BaseSpec | None = None) -> BaseSpec:
    """A new base, or ``current`` with the named settings changed."""
    known = current or BaseSpec(name="")
    errors: list[FieldError] = []
    name = _text(raw.get("name", known.name))
    description = _text(raw.get("description", known.description))
    language = _text(raw.get("language", known.language)).lower()
    audience = _text(raw.get("audience", known.audience))
    owner = _text(raw.get("owner_user_id", known.owner_user_id)) or None
    kind = _text(raw.get("kind", known.kind))
    if not 1 <= len(name) <= MAX_BASE_NAME:
        errors.append(FieldError("name", "required", f"1 to {MAX_BASE_NAME} characters"))
    if len(description) > MAX_BASE_DESCRIPTION:
        errors.append(
            FieldError("description", "too_long", f"At most {MAX_BASE_DESCRIPTION} characters")
        )
    if language not in LANGUAGES:
        errors.append(FieldError("language", "invalid", "This language is not supported"))
    if audience not in set(Audience):
        errors.append(FieldError("audience", "invalid", f"One of {', '.join(Audience)}"))
    if owner is not None and not is_uuid(owner):
        errors.append(FieldError("owner_user_id", "invalid", "Choose a person"))
    if kind not in set(BaseKind):
        errors.append(FieldError("kind", "invalid", f"One of {', '.join(BaseKind)}"))
    place = _place(raw, known, errors)
    passage = raw.get("passage_chars", known.passage_chars)
    context = raw.get("context_chars", known.context_chars)
    if type(passage) is not int or not 300 <= passage <= 3000:
        errors.append(FieldError("passage_chars", "invalid", "Choose 300 to 3000 characters"))
    elif type(context) is not int or not passage <= context <= 12000:
        errors.append(
            FieldError(
                "context_chars", "invalid", "Use at least one passage and at most 12000 characters"
            )
        )
    if errors:
        raise validation_failed(errors, code="knowledge_base_invalid")
    return BaseSpec(
        name,
        description,
        language,
        Audience(audience),
        owner,
        BaseKind(kind),
        place.belongs_to,
        place.place_id,
        passage,
        context,
    )


__all__ = [
    "IDENTITY_FIELDS",
    "LANGUAGES",
    "NOT_STORABLE",
    "BaseKind",
    "BaseSpec",
    "BelongsTo",
    "Card",
    "FieldError",
    "Relation",
    "card_from_row",
    "card_notices",
    "conflict",
    "file_references",
    "has_nul",
    "is_uuid",
    "parse_base",
    "parse_card",
    "same_card",
    "valid_card_key",
    "validate_card",
    "validation_failed",
    "without_nul",
]
