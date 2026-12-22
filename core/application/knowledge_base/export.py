"""Export the published cards of a base to CSV or Markdown, and the description of a system
to its folder (ADR 0086 §5, §11)."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Mapping, Sequence
from typing import Any

from core.application.knowledge_base.access import Action, readable_audiences
from core.application.knowledge_base.bases import open_base
from core.application.knowledge_base.models import FieldError, validation_failed
from core.application.knowledge_base.read_log import record_read, record_reads
from core.application.knowledge_base.relations import linked_cards
from core.application.knowledge_base.schema import TypeField, TypeSet, field_lines, value_text
from core.application.knowledge_base.storage import Row, StorageSession
from core.application.knowledge_base.system_cards import standard_lines
from core.application.knowledge_base.system_import import folder_archive
from core.application.management.scope import ScopeContext

_COLUMNS = (
    "card_key",
    "title",
    "description",
    "categories",
    "tags",
    "entity_type",
    "sources",
    "review_by",
    "valid_from",
    "valid_to",
    "revision",
    "links",
)
#: A cell a spreadsheet would run as a formula (OWASP CSV injection).
_FORMULA = ("=", "+", "-", "@", "\t", "\r")
_NUMBER = re.compile(r"-?\d+(\.\d+)?")

_Links = Mapping[str, Sequence[Mapping[str, Any]]]


def _safe(text: str) -> str:
    # A negative number stays a number.
    return f"'{text}" if text.startswith(_FORMULA) and not _NUMBER.fullmatch(text) else text


def _source_text(source: Mapping[str, Any]) -> str:
    title, url = str(source.get("title") or ""), str(source.get("url") or "")
    if source.get("file_id"):
        places = (
            f"{name} {source[name]}"
            for name in ("version", "page", "sheet", "row")
            if source.get(name)
        )
        return ", ".join((title, *places))
    return f"{title} ({url})" if title and url else title or url


def _field_columns(types: TypeSet) -> list[tuple[str, TypeField]]:
    """Every field of every type; two types may each have their own Price."""
    return [(item.id, field) for item in types for field in item.fields]


def _own_links(links: Sequence[Mapping[str, Any]]) -> list[str]:
    """Links written on the card itself; those that lead to it are on the other card."""
    return [f"{link['kind_name']}: {link['title']}" for link in links if link["direction"] == "out"]


def _cells(row: Row, types: TypeSet, links: Sequence[Mapping[str, Any]]) -> list[str]:
    content = row["content_jsonb"]
    values: dict[str, Any] = {
        **content,
        "entity_type": types.of_card(row)["entity_type"],
        "card_key": row["card_key"],
        "revision": row["revision"],
        "categories": "; ".join(content.get("categories") or ()),
        "tags": "; ".join(content.get("tags") or ()),
        "sources": "; ".join(_source_text(item) for item in content.get("sources") or ()),
        "links": "; ".join(_own_links(links)),
    }
    texts = [str(values.get(name) or "") for name in _COLUMNS]
    fields = types.of_card(row)["fields"]
    texts += [
        value_text(field, fields[field.key])
        if row["type_id"] == type_id and field.key in fields
        else ""
        for type_id, field in _field_columns(types)
    ]
    return [_safe(text) for text in texts]


def _csv(rows: Sequence[Row], types: TypeSet, links: _Links) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    names = [f"{item.name}: {field.label}" for item in types for field in item.fields]
    writer.writerow([*_COLUMNS, *(_safe(name) for name in names)])
    writer.writerows(_cells(row, types, links[row["card_id"]]) for row in rows)
    # Excel reads UTF-8 only when the file says so.
    return "\ufeff" + out.getvalue()


def _markdown(name: str, rows: Sequence[Row], types: TypeSet, links: _Links) -> str:
    parts = [f"# {name}"]
    for row in rows:
        content = row["content_jsonb"]
        parts.append(f"## {content['title']}")
        facts = [f"Key: `{row['card_key']}`"]
        facts += [
            f"{label}: {value}"
            for label, value in (
                ("Categories", ", ".join(content.get("categories") or ())),
                ("Tags", ", ".join(content.get("tags") or ())),
                ("Type", types.of_card(row)["entity_type"]),
                ("Review by", content.get("review_by")),
            )
            if value
        ]
        facts += field_lines(types.get(row["type_id"]), row["fields_jsonb"])
        facts += standard_lines(row["standard_jsonb"])
        facts += _own_links(links[row["card_id"]])
        parts.append("\n".join(f"- {fact}" for fact in facts))
        parts.append(str(content.get("description") or ""))
        if content.get("sources"):
            parts.append("\n".join(f"- {_source_text(item)}" for item in content["sources"]))
    return "\n\n".join(part for part in parts if part) + "\n"


def export_base(
    session: StorageSession, scope: ScopeContext, base_id: str, fmt: str
) -> tuple[str, str, str | bytes]:
    """(file name, media type, content) of everything published in the base."""
    if fmt not in {"csv", "markdown", "folder"}:
        raise validation_failed(
            [FieldError("format", "invalid", "csv, markdown or folder")],
            code="knowledge_export_invalid",
        )
    with session() as storage:
        base, allowed = open_base(storage, scope, base_id, Action.READ)
        rows = storage.published(base_id)
        types = TypeSet(storage.types(base_id))
        rows.sort(key=lambda row: (row["content_jsonb"]["title"].lower(), row["card_key"]))
        exported = [row["card_id"] for row in rows]
        record_read(storage, scope, allowed, exported, "export")
        links = linked_cards(storage, str(scope.account_id), readable_audiences(scope), exported)
        named = {
            link["card_id"]: (link["base_id"], link["audience"])
            for card_links in links.values()
            for link in card_links
            if link["direction"] == "out" and link["base_id"] != base_id
        }
        record_reads(storage, scope, named, "export")
    if fmt == "folder":
        name, content = folder_archive(rows)
        return name, "application/zip", content
    if fmt == "csv":
        return "knowledge-base.csv", "text/csv; charset=utf-8", _csv(rows, types, links)
    return (
        "knowledge-base.md",
        "text/markdown; charset=utf-8",
        _markdown(base["name"], rows, types, links),
    )


__all__ = ["export_base"]
