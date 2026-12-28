"""Create, change and delete a card type (ADR 0086 §5)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import actor_of, open_base
from core.application.knowledge_base.chunking import MAX_PASSAGE
from core.application.knowledge_base.indexing import reindex_base
from core.application.knowledge_base.models import FieldError, conflict, validation_failed
from core.application.knowledge_base.schema import (
    MAX_TYPES,
    CardType,
    TypeSet,
    field_changes,
    parse_type,
)
from core.application.knowledge_base.storage import KnowledgeStorage, StorageSession
from core.application.knowledge_base.taxonomy import assign_type_taxonomies, lock_taxonomies
from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext

_INVALID = "knowledge_type_invalid"


def _find(types: TypeSet, type_id: str) -> CardType:
    found = types.get(type_id)
    if found is None:
        message = "Type not found"
        raise ServiceNotFoundError(
            message, payload={"error": message, "code": "knowledge_type_not_found"}
        )
    return found


def _check(types: TypeSet, wanted: CardType, errors: list[FieldError]) -> None:
    if any(other.id != wanted.id for other in types.find(wanted.name)):
        errors.append(FieldError("name", "duplicate", "This base already has a type of this name"))
    if errors:
        raise validation_failed(errors, code=_INVALID)


def _audit(
    storage: KnowledgeStorage, scope: ScopeContext, command: str, base_id: str, type_id: str
) -> None:
    storage.audit(
        account_id=str(scope.account_id),
        command=command,
        actor=actor_of(scope),
        target={"base_id": base_id, "type_id": type_id},
        payload={},
    )


def _saved(storage: KnowledgeStorage, base_id: str, type_id: str) -> dict[str, Any]:
    return _find(TypeSet(storage.types(base_id)), type_id).view(manager=True)


def add_type(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base_id: str,
    wanted: CardType,
    errors: Sequence[FieldError] = (),
) -> str:
    """Add a type to a base the caller has locked. A proposed one keeps its ID."""
    types, found = TypeSet(storage.types(base_id)), list(errors)
    if len(list(types)) >= MAX_TYPES:
        found.append(FieldError("name", "too_many", f"At most {MAX_TYPES} types in a base"))
    _check(types, wanted, found)
    type_id = storage.insert_type(
        base_id,
        {
            "id": wanted.id or str(uuid.uuid4()),
            "name": wanted.name,
            "definition": wanted.definition(),
            "actor": actor_of(scope)[1],
        },
    )
    _audit(storage, scope, "type.create", base_id, type_id)
    return type_id


def _definition(raw: Mapping[str, Any]) -> dict[str, Any]:
    # Taxonomy membership belongs to the base, never to the type definition.
    return {key: value for key, value in raw.items() if key != "taxonomies"}


def create_type(
    session: StorageSession, scope: ScopeContext, base_id: str, raw: Mapping[str, Any]
) -> dict[str, Any]:
    with session() as storage:
        lock_taxonomies(storage, scope, base_id, raw.get("taxonomies"))
        base, _ = open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
        wanted, errors = parse_type(_definition(raw))
        type_id = add_type(storage, scope, base_id, wanted, errors)
        if "taxonomies" in raw:
            assign_type_taxonomies(storage, scope, base, type_id, raw["taxonomies"])
        return _saved(storage, base_id, type_id)


def update_type(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    type_id: str,
    raw: Mapping[str, Any],
) -> dict[str, Any]:
    """Change a type. When this hides values, the first request is answered with what it
    would hide, and only a confirmed one does it. Nothing is deleted from a card."""
    with session() as storage:
        lock_taxonomies(storage, scope, base_id, raw.get("taxonomies"))
        base, _allowed = open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
        types = TypeSet(storage.types(base_id))
        before = _find(types, type_id)
        if raw.get("revision") != before.revision:
            raise conflict(
                "Someone changed this type since you opened it. Open it again",
                "knowledge_type_changed",
                revision=before.revision,
            )
        wanted, errors = parse_type(_definition(raw), before)
        _check(types, wanted, errors)
        changes = field_changes(before, wanted)
        gone = {item.key for item in wanted.all_fields if item.removed}
        asked = gone | {item.key for item in changes["changed"]}
        used, _all_cards = storage.field_usage(base_id, type_id, asked) if asked else ({}, 0)
        for item in changes["changed"]:
            if item.key in used:
                index = wanted.fields.index(item)
                message = (
                    f"“{item.label}” already has values, so its kind and the fields inside it "
                    "stay. Add a new field instead"
                )
                errors.append(FieldError(f"fields[{index}].kind", "in_use", message))
        if errors:
            raise validation_failed(errors, code=_INVALID)
        hidden = [item for item in changes["hidden"] if used.get(item.key)]
        if hidden and raw.get("confirmed") is not True:
            _counts, cards = storage.field_usage(base_id, type_id, {item.key for item in hidden})
            raise conflict(
                "Cards have values in the fields you removed. They will be hidden",
                "knowledge_type_hides_values",
                fields=[
                    {"key": item.key, "label": item.label, "cards": used[item.key]}
                    for item in hidden
                ],
                cards=cards,
            )
        # A field that never had a value leaves nothing behind, and its key is free again.
        kept = tuple(i for i in wanted.all_fields if not i.removed or i.key in used)
        wanted = replace(wanted, all_fields=kept)
        storage.update_type(
            type_id,
            {
                "name": wanted.name,
                "definition": wanted.definition(),
                "actor": actor_of(scope)[1],
            },
        )
        if wanted.searched() != before.searched():
            reindex_base(
                storage,
                base_id,
                str(base["language"]),
                type_id=type_id,
                passage_chars=base.get("passage_chars", MAX_PASSAGE),
            )
        _audit(storage, scope, "type.update", base_id, type_id)
        if "taxonomies" in raw:
            assign_type_taxonomies(storage, scope, base, type_id, raw["taxonomies"])
        return _saved(storage, base_id, type_id)


def delete_type(
    session: StorageSession, scope: ScopeContext, base_id: str, type_id: str
) -> dict[str, Any]:
    """Only a type no card has: the values of the others would have nowhere to return to."""
    with session() as storage:
        _base, _ = open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
        _find(TypeSet(storage.types(base_id)), type_id)
        if storage.type_in_taxonomy(str(scope.account_id), type_id):
            raise conflict(
                "Remove this type from its taxonomies first", "knowledge_type_in_use", cards=0
            )
        cards = storage.type_usage(type_id)
        if cards:
            raise conflict(
                "Cards still have this type. Give them another one first",
                "knowledge_type_in_use",
                cards=cards,
            )
        storage.delete_type(type_id)
        _audit(storage, scope, "type.delete", base_id, type_id)
    return {"id": type_id, "status": "deleted"}


__all__ = ["add_type", "create_type", "delete_type", "update_type"]
