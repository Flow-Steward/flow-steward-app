"""The rules of category trees and tags, without storage or access."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from core.application.knowledge_base.models import FieldError
from core.application.knowledge_base.storage import Row

SEPARATOR = " / "
#: The most terms of one vocabulary: all category trees together, or the tags.
LIMIT = 2000

#: The list of the card, whether the vocabulary is managed, and what is said about a term
#: that is not in it.
_KINDS = (
    ("categories", "categories_managed", "unknown_category", "Choose categories of this type"),
    ("tags", "tags_managed", "unknown_tag", "Choose tags of this knowledge base"),
)


def _one_spelling(names: Sequence[str]) -> list[str]:
    """ "Sale" and "sale" are one term. The first spelling stays."""
    found: dict[str, str] = {}
    for name in names:
        found.setdefault(name.casefold(), name)
    return list(found.values())


def initial(base: Row, categories: Sequence[Row], tags: Sequence[Row]) -> dict[str, Any]:
    """Offer existing labels until an administrator explicitly assigns them."""
    configured = base.get("taxonomy_jsonb") or {}
    terms = [*base.get("starting_categories", []), *sorted(item["name"] for item in categories)]
    defaults = {
        "revision": 0,
        "groups": [{"id": "default", "name": "", "type_ids": [], "terms": _one_spelling(terms)}],
        "tags": _one_spelling(sorted({item["name"] for item in tags})),
    }
    result = {**defaults, **configured}
    if not configured.get("tags_managed"):
        result["tags"] = defaults["tags"]
    if not configured.get("categories_managed"):
        result["groups"] = defaults["groups"]
    return result


def whole_base(group: Mapping[str, Any]) -> bool:
    """Every card of the base that keeps the taxonomy, now and later. Types of other bases
    can be named beside it, and then the group says so itself."""
    return bool(group.get("all_types", not group["type_ids"]))


def covers(group: Mapping[str, Any], type_id: str, *, home: bool) -> bool:
    """Whether a card may be filed under the taxonomy. ``home`` is a card of the base that
    keeps it: a taxonomy can also serve types of other bases, or all bases at once."""
    if group.get("all_bases") or (type_id and type_id in group["type_ids"]):
        return True
    return home and whole_base(group)


def seen_from(base: Row, vocabulary: dict[str, Any], own_types: Collection[str]) -> dict[str, Any]:
    """The taxonomies as this base uses them: its own and those other bases share with its
    types. Empty type_ids mean every card here, and types of other bases are not named."""
    groups = []
    for group, home in (
        *((group, True) for group in vocabulary["groups"]),
        *((group, False) for group in base.get("shared_groups") or ()),
    ):
        everyone = bool(group.get("all_bases")) or (home and whole_base(group))
        type_ids = [] if everyone else [i for i in group["type_ids"] if i in own_types]
        if not everyone and not type_ids:
            continue
        seen = {
            "id": group["id"],
            "name": group["name"],
            "type_ids": type_ids,
            "terms": group["terms"],
        }
        if not home:
            seen |= {
                "id": f"{group['base_id']}:{group['id']}",
                "name": group["name"] or group["base_name"],
                "shared": True,
            }
        groups.append(seen)
    return {**vocabulary, "groups": groups}


def renamed(value: str, old: str, new: str, tree: bool) -> str:
    if value.casefold() == old.casefold():
        return new
    if tree:
        parts = value.split(SEPARATOR)
        depth = len(old.split(SEPARATOR))
        if SEPARATOR.join(parts[:depth]).casefold() == old.casefold():
            return SEPARATOR.join([new, *parts[depth:]])
    return value


class LabelRules:
    """What the cards of one base may be filed under. Built once for many cards."""

    def __init__(self, base: Row):
        self._data = base.get("taxonomy_jsonb") or {}
        self._shared: Sequence[Row] = base.get("shared_groups") or ()
        self._allowed: dict[tuple[str, str], frozenset[str]] = {}

    def _terms(self, key: str, type_id: str) -> frozenset[str]:
        if (key, type_id) not in self._allowed:
            terms: Collection[str] = (
                self._data["tags"]
                if key == "tags"
                else [
                    term
                    for groups, home in ((self._data["groups"], True), (self._shared, False))
                    for group in groups
                    if covers(group, type_id, home=home)
                    for term in group["terms"]
                ]
            )
            self._allowed[key, type_id] = frozenset(terms)
        return self._allowed[key, type_id]

    def problems(
        self, type_id: str | None, content: Mapping[str, Any], published: Row | None = None
    ) -> list[FieldError]:
        """Terms that cannot be chosen. A card keeps those its published revision has, as it
        keeps its links: a correction of the price does not fail over a tree that was given
        to other types meanwhile. With another type the card is filed anew."""
        errors = []
        kept: Mapping[str, Any] = {}
        if published and str(published["type_id"] or "") == str(type_id or ""):
            kept = published["content_jsonb"]
        for key, managed, code, message in _KINDS:
            if self._data.get(managed):
                known = self._terms(key, str(type_id or "")) | set(kept.get(key) or ())
                if not set(content.get(key) or ()) <= known:
                    errors.append(FieldError(key, code, message))
        return errors

    def chosen(
        self, type_id: str | None, content: Mapping[str, Any], before: Row | None
    ) -> tuple[dict[str, tuple[str, ...]], tuple[str, ...]]:
        """The labels of a record from another system, and those the base does not have. While
        the source names such a one, the card also keeps the labels it had: the source still
        says the name a category had before it was renamed here."""
        result = self.available(type_id, content)
        kept = self.available(type_id, (before or {}).get("content_jsonb") or {})
        unknown: list[str] = []
        for key, labels in result.items():
            known = {label.casefold() for label in labels}
            missing = [label for label in content.get(key) or () if label.casefold() not in known]
            if missing:
                unknown += missing
                result[key] = tuple(dict.fromkeys((*labels, *kept[key])))
        return result, tuple(unknown)

    def spelled(
        self, type_id: str | None, content: Mapping[str, Any]
    ) -> dict[str, tuple[str, ...]]:
        """The same labels, each as the vocabulary writes it."""
        result = {}
        for key, managed, _code, _message in _KINDS:
            labels = tuple(content.get(key) or ())
            if labels and self._data.get(managed):
                terms = {name.casefold(): name for name in self._terms(key, str(type_id or ""))}
                labels = tuple(terms.get(label.casefold(), label) for label in labels)
            result[key] = labels
        return result

    def available(
        self, type_id: str | None, content: Mapping[str, Any]
    ) -> dict[str, tuple[str, ...]]:
        """The labels of an earlier text that can be chosen today, in today's spelling. The
        others were renamed or deleted since."""
        result = {}
        for key, managed, _code, _message in _KINDS:
            labels = tuple(content.get(key) or ())
            if self._data.get(managed):
                terms = {name.casefold(): name for name in self._terms(key, str(type_id or ""))}
                found = (terms.get(label.casefold()) for label in labels)
                labels = tuple(dict.fromkeys(name for name in found if name))
            result[key] = labels
        return result


__all__ = [
    "LIMIT",
    "SEPARATOR",
    "LabelRules",
    "covers",
    "initial",
    "renamed",
    "seen_from",
    "whole_base",
]
