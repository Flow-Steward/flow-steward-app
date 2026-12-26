"""Cut a card's text into passages for search (ADR 0086 §10).

A passage follows the text's own structure: a heading starts a new one, and long text
is divided between paragraphs, then lines, then sentences. Each carries its nearest
headings, so a hit makes sense on its own.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from core.application.canonical_json import canonical_json_hash
from core.application.knowledge_base.models import DEFAULT_PASSAGE_CHARS
from core.application.knowledge_base.schema import CardType, value_text, visible_values
from core.application.settings.embedding_repository import (
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL,
)

#: Part of ``embedding_input_hash``: a new way of cutting text needs new vectors.
PASSAGES_VERSION = 1
#: Long enough for one rule with its conditions, short enough to be about one thing.
MAX_PASSAGE = DEFAULT_PASSAGE_CHARS
#: A longer "heading" is text: it would go with every passage below it, uncut.
MAX_HEADING = 200

_HEADING = re.compile(r"(#{1,6})\s+(.*\S)\s*")
_FENCE = re.compile(r"\s*(```|~~~)")
_BOUNDARIES = (re.compile(r"\n\s*\n"), re.compile(r"\n"), re.compile(r"(?<=[.!?…])\s+"))


def _sections(text: str) -> Iterator[tuple[str, str]]:
    """(headings, body) in document order; a heading inside a code block is code."""
    path: list[tuple[int, str]] = []
    lines: list[str] = []
    fenced = False
    for line in text.splitlines():
        if _FENCE.match(line):
            fenced = not fenced
        match = None if fenced else _HEADING.fullmatch(line)
        if match is None or len(match[2]) > MAX_HEADING:
            lines.append(line)
            continue
        yield " > ".join(title for _level, title in path), "\n".join(lines).strip()
        level, lines = len(match[1]), []
        path = [entry for entry in path if entry[0] < level] + [(level, match[2])]
    yield " > ".join(title for _level, title in path), "\n".join(lines).strip()


def _split(text: str, boundary: int = 0, *, limit: int = MAX_PASSAGE) -> Iterator[str]:
    if len(text) <= limit:
        if text.strip():
            yield text.strip()
        return
    if boundary == len(_BOUNDARIES):
        for start in range(0, len(text), limit):
            yield text[start : start + limit].strip()
        return
    joiner = ("\n\n", "\n", " ")[boundary]
    held = ""
    for part in _BOUNDARIES[boundary].split(text):
        joined = f"{held}{joiner}{part}" if held else part
        if len(joined) <= limit:
            held = joined
            continue
        if held:
            yield held.strip()
        held = ""
        if len(part) > limit:
            yield from _split(part, boundary + 1, limit=limit)
        else:
            held = part
    if held.strip():
        yield held.strip()


def embedding_input(title: str, heading: str, body: str) -> str:
    """The text a vector is computed from."""
    return "\n".join(part for part in (title, heading, body) if part)


def embedding_input_hash(text: str) -> str:
    return canonical_json_hash(
        {
            "text": text,
            "model": EMBEDDING_MODEL,
            "dimensions": EMBEDDING_DIMENSIONS,
            "version": PASSAGES_VERSION,
        }
    )


def _field_lines(
    card_type: CardType | None, stored: Mapping[str, Any] | None
) -> dict[tuple[bool, bool], list[str]]:
    """The values as "City: Rome", by (searched by words, searched by meaning)."""
    lines: dict[tuple[bool, bool], list[str]] = {}
    for key, value in visible_values(card_type, stored).items():
        field = card_type.field(key) if card_type else None
        if field is not None:
            use = ("search" in field.settings, "meaning" in field.settings)
            lines.setdefault(use, []).append(f"{field.label}: {value_text(field, value)}")
    return lines


def card_passages(
    content: Mapping[str, Any],
    card_key: str,
    card_type: CardType | None = None,
    stored: Mapping[str, Any] | None = None,
    described: Sequence[str] = (),
    *,
    passage_chars: int = MAX_PASSAGE,
) -> list[dict[str, Any]]:
    """The passages of one card. Its labels are searched by words with the first one, and
    the fields of its type that are searched by meaning are passages of their own, as are
    the ``described`` lines of a system description."""
    title = str(content.get("title") or "")
    labels = [*(content.get("categories") or ()), *(content.get("tags") or ())]
    lines = _field_lines(card_type, stored)
    if described:
        lines[True, True] = [*lines.get((True, True), ()), *described]
    labels += [card_type.name if card_type else "", card_key, *lines.get((True, False), ())]
    pieces = [
        (heading, piece)
        for heading, body in _sections(str(content.get("description") or ""))
        for piece in _split(body, limit=passage_chars)
    ] or [("", title)]
    passages = []
    for index, (heading, body) in enumerate(pieces):
        text = embedding_input(title, heading, body)
        passages.append(
            {
                "heading": heading,
                "body": body,
                "search_text": "\n".join([text, *(labels if index == 0 else ())]),
                "embedding_input_hash": embedding_input_hash(text),
            }
        )
    for by_words in (True, False):
        for body in _split("\n".join(lines.get((by_words, True), ())), limit=passage_chars):
            text = embedding_input(title, "", body)
            passages.append(
                {
                    "heading": "",
                    "body": body,
                    "search_text": text if by_words else "",
                    "embedding_input_hash": embedding_input_hash(text),
                }
            )
    return passages


__all__ = [
    "MAX_PASSAGE",
    "card_passages",
    "embedding_input",
    "embedding_input_hash",
]
