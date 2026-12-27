"""Category trees shared by selected types, and one flat tag list per base."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any, Never

from core.application.knowledge_base.access import Action, authorize
from core.application.knowledge_base.bases import actor_of, base_access, open_base
from core.application.knowledge_base.models import (
    MAX_LABEL,
    FieldError,
    conflict,
    validation_failed,
)
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.scope import ScopeContext

SEPARATOR = " / "
LIMIT = 2000


def _invalid(message: str) -> Never:
    raise validation_failed(
        [FieldError("taxonomy", "invalid", message)], code="knowledge_taxonomy_invalid"
    )


def _name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name or len(name) > MAX_LABEL or "\x00" in name:
        _invalid(f"Use a name of 1 to {MAX_LABEL} characters")
    return name


def initial(base: Row, categories: Sequence[Row], tags: Sequence[Row]) -> dict[str, Any]:
    """Offer existing labels until an administrator explicitly assigns them."""
    configured = base.get("taxonomy_jsonb") or {}
    terms = [*base.get("starting_categories", []), *sorted(item["name"] for item in categories)]
    unique = list({name.casefold(): name for name in terms}.values())
    defaults = {
        "revision": 0,
        "groups": [{"id": "default", "name": "", "type_ids": [], "terms": unique}],
        "tags": sorted({item["name"] for item in tags}),
    }
    result = {**defaults, **configured}
    if not configured.get("tags_managed"):
        result["tags"] = defaults["tags"]
    if not configured.get("categories_managed"):
        result["groups"] = defaults["groups"]
    return result


def label_problems(base: Row, type_id: str | None, content: Mapping[str, Any]) -> list[FieldError]:
    data = base.get("taxonomy_jsonb") or {}
    errors = []
    if data.get("categories_managed"):
        allowed = {
            term
            for group in data["groups"]
            if not group["type_ids"] or type_id in group["type_ids"]
            for term in group["terms"]
        }
        if any(value not in allowed for value in content.get("categories") or ()):
            errors.append(
                FieldError("categories", "unknown_category", "Choose categories of this type")
            )
    if data.get("tags_managed") and not set(content.get("tags") or ()).issubset(data["tags"]):
        errors.append(FieldError("tags", "unknown_tag", "Choose tags of this knowledge base"))
    return errors


def _group(data: dict[str, Any], group_id: str) -> dict[str, Any]:
    for group in data["groups"]:
        if group["id"] == group_id:
            return group
    _invalid("Choose a taxonomy")


def _settings(
    data: dict[str, Any], group_id: str, name: str, type_ids: list[str], known: set[str]
) -> None:
    if set(type_ids) - known:
        _invalid("Choose types of this knowledge base")
    if any(g["id"] != group_id and g["name"].casefold() == name.casefold() for g in data["groups"]):
        _invalid("A taxonomy with this name already exists")
    if group_id:
        group = _group(data, group_id)
    else:
        if len(data["groups"]) >= 100:
            _invalid("At most 100 taxonomies per base")
        group = {"id": str(uuid.uuid4()), "terms": []}
        data["groups"].append(group)
    group.update(name=name, type_ids=list(dict.fromkeys(type_ids)))


def renamed(value: str, old: str, new: str, tree: bool) -> str:
    if value.casefold() == old.casefold():
        return new
    if tree:
        parts = value.split(SEPARATOR)
        depth = len(old.split(SEPARATOR))
        if SEPARATOR.join(parts[:depth]).casefold() == old.casefold():
            return SEPARATOR.join([new, *parts[depth:]])
    return value


def _term(data: dict[str, Any], group_id: str, old: str, name: str, tree: bool) -> str:
    terms = _group(data, group_id)["terms"] if tree else data["tags"]
    if tree:
        name = SEPARATOR.join(_name(part) for part in name.split("/"))
    if tree and SEPARATOR in name and name.rsplit(SEPARATOR, 1)[0] not in terms:
        _invalid("Choose a parent in this taxonomy")
    if old:
        if tree and name.startswith(old + SEPARATOR):
            _invalid("A category cannot be its own parent")
        if old not in terms:
            _invalid("This term is no longer available")
        terms[:] = [renamed(value, old, name, tree) for value in terms]
    else:
        terms.append(name)
    all_terms = [term for g in data["groups"] for term in g["terms"]] if tree else terms
    if len(all_terms) > LIMIT or any(len(term) > MAX_LABEL for term in all_terms):
        _invalid(f"Use at most {LIMIT} terms of at most {MAX_LABEL} characters")
    if len({s.casefold() for s in all_terms}) != len(all_terms):
        _invalid("This name already exists")
    return name


def _branch(terms: list[str], name: str) -> set[str]:
    if name not in terms:
        _invalid("This category is no longer available")
    return {term for term in terms if term == name or term.startswith(name + SEPARATOR)}


def _move(data: Row, source: str, target: str, old: str) -> None:
    origin = _group(data, source)["terms"]
    destination = _group(data, target)["terms"]
    branch = _branch(origin, old)
    destination.extend(term for term in origin if term in branch)
    origin[:] = [term for term in origin if term not in branch]


def _remove(data: Row, kind: str, group_id: str, name: str) -> set[str]:
    if kind == "tag":
        if name not in data["tags"]:
            _invalid("This tag is no longer available")
        data["tags"].remove(name)
        return {name}
    group = _group(data, group_id)
    if kind == "category":
        removed = _branch(group["terms"], name)
        group["terms"] = [term for term in group["terms"] if term not in removed]
        return removed
    if kind != "group":
        _invalid("Choose a taxonomy, category or tag")
    data["groups"].remove(group)
    if not data["groups"]:
        data["groups"].append({"id": "default", "name": "", "type_ids": [], "terms": []})
    return set(group["terms"])


def _editable_taxonomy(
    storage: KnowledgeStorage, base: Row, revision: int, kind: str
) -> dict[str, Any]:
    data = base.get("taxonomy_jsonb") or {}
    if revision != data.get("revision", 0):
        raise conflict("Reload the taxonomy before saving", "knowledge_taxonomy_changed")
    if not data.get("tags_managed") or not data.get("categories_managed"):
        categories, total = storage.categories(str(base["id"]), limit=LIMIT)
        tags, tag_count = storage.tags(str(base["id"]), "", limit=LIMIT)
        if (tag_count if kind == "tag" else total) > LIMIT:
            _invalid("The existing list exceeds the taxonomy limit")
        data = initial(base, categories, tags)
    return deepcopy(data)


def assign_type_taxonomies(
    storage: KnowledgeStorage, scope: ScopeContext, base: Row, type_id: str, selection: Any
) -> None:
    """Edit only this type's membership, under the same base lock as the type write."""
    authorize(scope, base_access(base), Action.READ)
    if not isinstance(selection, dict) or set(selection) - {"revision", "ids", "restrict_ids"}:
        _invalid("Provide the taxonomy revision and selected IDs")
    revision, ids = selection.get("revision"), selection.get("ids")
    restrict = selection.get("restrict_ids", [])
    if (
        type(revision) is not int
        or not isinstance(ids, list)
        or not isinstance(restrict, list)
        or not all(isinstance(i, str) for i in (*ids, *restrict))
    ):
        _invalid("Provide a revision number and a list of taxonomy IDs")
    data = _editable_taxonomy(storage, base, revision, "group")
    groups = {
        g["id"]: g["type_ids"] for g in data["groups"] if g["name"] or g["terms"] or g["type_ids"]
    }
    wanted = set(ids)
    if wanted - groups.keys():
        _invalid("Choose taxonomies of this knowledge base")
    # Shared trees already apply implicitly. Narrow them only when the caller
    # explicitly confirms the exact list that will stop applying to other types.
    if {key for key in wanted if not groups[key]} != set(restrict):
        _invalid("Confirm which shared taxonomies to limit to this type")
    current = {key for key, members in groups.items() if type_id in members}
    if wanted == current:
        return
    for key in current - wanted:
        if len(groups[key]) == 1:
            _invalid("Assign another type or change the scope in Taxonomies first")
        groups[key].remove(type_id)
    for key in wanted - current:
        groups[key].append(type_id)
    data["categories_managed"] = True
    data["revision"] = revision + 1
    actor = actor_of(scope)
    storage.update_base(str(base["id"]), {"taxonomy_jsonb": data, "updated_by": actor[1]})
    storage.audit(
        account_id=str(scope.account_id),
        command="taxonomy.update",
        actor=actor,
        target={"base_id": str(base["id"]), "type_id": type_id},
        payload={
            "kind": "group",
            "revision": revision + 1,
            "added": sorted(wanted - current),
            "restricted": sorted(set(restrict)),
            "removed": sorted(current - wanted),
        },
    )


def change_taxonomy(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    *,
    revision: int,
    kind: str,
    name: str,
    group_id: str = "",
    old: str = "",
    type_ids: Sequence[str] = (),
    all_types: bool = False,
    operation: str = "save",
    target_group_id: str = "",
) -> dict[str, Any]:
    """Merge a single edit under the same lock as publication and type changes."""
    from core.application.knowledge_base.publication import rename_labels

    with session() as storage:
        base, _ = open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
        authorize(scope, base_access(base), Action.READ)
        data = _editable_taxonomy(storage, base, revision, kind)
        name = _name(name)
        removed: set[str] = set()
        if target_group_id and (kind != "category" or not old or operation != "save"):
            _invalid("Only existing categories can be moved")
        if operation == "delete":
            removed = _remove(data, kind, group_id, name)
            key = "tags" if kind == "tag" else "categories"
            if removed and storage.uses_labels(base_id, key, removed):
                raise conflict(
                    "Remove these labels from cards and drafts first", "knowledge_taxonomy_in_use"
                )
        elif operation != "save":
            _invalid("Choose save or delete")
        elif kind == "group":
            if all_types == bool(type_ids):
                _invalid("Select all types or at least one specific type")
            _settings(
                data, group_id, name, list(type_ids), {str(t["id"]) for t in storage.types(base_id)}
            )
        elif kind in ("category", "tag"):
            if target_group_id and target_group_id != group_id:
                _move(data, group_id, target_group_id, old)
            name = _term(data, target_group_id or group_id, old, name, kind == "category")
            if old and old != name:
                authorize(scope, base_access(base), Action.PUBLISH)
                rename_labels(storage, scope, base, kind, old, name)
        else:
            _invalid("Choose a taxonomy, category or tag")
        data["tags_managed" if kind == "tag" else "categories_managed"] = True
        data["revision"] = revision + 1
        actor = actor_of(scope)
        values = {"taxonomy_jsonb": data, "updated_by": actor[1]}
        if kind != "tag" and removed and base.get("starting_categories"):
            values["starting_categories"] = [
                term for term in base["starting_categories"] if term not in removed
            ]
        elif operation == "save" and kind == "category" and old and base.get("starting_categories"):
            values["starting_categories"] = [
                renamed(term, old, name, True) for term in base["starting_categories"]
            ]
        storage.update_base(base_id, values)
        storage.audit(
            account_id=str(scope.account_id),
            command="taxonomy.update",
            actor=actor,
            target={"base_id": base_id},
            payload={
                "kind": kind,
                "revision": revision + 1,
                "group_id": group_id,
                "operation": operation,
                "target_group_id": target_group_id,
            },
        )
        return data
