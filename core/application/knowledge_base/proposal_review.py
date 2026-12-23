"""An administrator decides about what a draft proposes (ADR 0086 §5)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from core.application.knowledge_base.access import MANAGE_PERMISSION, Action, require_permission
from core.application.knowledge_base.bases import open_base
from core.application.knowledge_base.batches import load_batch
from core.application.knowledge_base.drafts import require_open, visible_draft
from core.application.knowledge_base.models import (
    FieldError,
    Relation,
    card_from_row,
    validation_failed,
)
from core.application.knowledge_base.proposals import (
    RELATION_KINDS,
    TYPES,
    Proposals,
    proposed_type,
    stored_proposals,
    used_proposals,
)
from core.application.knowledge_base.relation_kinds import (
    NewLink,
    add_kind,
    open_kinds,
    wrong_ends,
)
from core.application.knowledge_base.schema import (
    HIDDEN,
    CardType,
    TypeSet,
    change_values,
    for_type,
)
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.types import add_type
from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext


def _decide(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    section: str,
    proposed_id: str,
    expected_revision: int | None,
    action: Action,
    settle: Callable[[KnowledgeStorage, list[Row], dict[str, Any]], bool],
) -> dict[str, Any]:
    """``settle`` says whether it changed the cards of the draft."""
    with session() as storage:
        open_base(storage, scope, base_id, action, lock=action is Action.CHANGE_CONTENT)
        draft = visible_draft(storage, scope, base_id, draft_id, lock=True)
        require_open(draft, expected_revision)
        rows = storage.draft_cards(draft_id)
        batch = load_batch(storage, draft_id)
        waiting = batch.problems if batch else ()
        proposals = used_proposals(stored_proposals(draft), [*rows, *waiting])
        proposed = next(
            (item for item in proposals.get(section, ()) if item["id"] == proposed_id), None
        )
        if proposed is None:
            message = "This draft has no such proposal"
            raise ServiceNotFoundError(
                message, payload={"error": message, "code": "knowledge_proposal_not_found"}
            )
        values: dict[str, Any] = {"proposals_jsonb": _without(proposals, section, proposed_id)}
        if settle(storage, rows, proposed):
            # The cards are not those that were reviewed any more.
            values["revision"] = int(draft["revision"]) + 1
        storage.update_draft(draft_id, values)
    return {
        "draft_id": draft_id,
        "revision": values.get("revision", draft["revision"]),
        "status": draft["status"],
    }


def decide_kind(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    kind_id: str,
    *,
    replace_with: str = "",
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Add the proposed kind to the company's own, or give its links an existing kind."""
    require_permission(scope, MANAGE_PERMISSION)

    def settle(storage: KnowledgeStorage, rows: list[Row], proposed: dict[str, Any]) -> bool:
        if replace_with:
            _give_kind(storage, scope, draft_id, rows, kind_id, replace_with)
            return True
        raw = {name: text for name, text in proposed.items() if name != "id"}
        add_kind(storage, scope, raw, kind_id=kind_id)
        return False

    return _decide(
        session,
        scope,
        base_id,
        draft_id,
        RELATION_KINDS,
        kind_id,
        expected_revision,
        Action.WRITE_DRAFT,
        settle,
    )


def decide_type(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    type_id: str,
    *,
    replace_with: str = "",
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Add the proposed type to the base, or give its cards an existing type. The values
    move to the fields of the same key or name; the others are left out."""

    def settle(storage: KnowledgeStorage, rows: list[Row], proposed: dict[str, Any]) -> bool:
        types = TypeSet(storage.types(base_id))
        wanted = proposed_type(proposed)
        if replace_with:
            _give_type(storage, draft_id, rows, wanted, _existing(types, replace_with))
            return True
        add_type(storage, scope, base_id, wanted)
        return False

    return _decide(
        session,
        scope,
        base_id,
        draft_id,
        TYPES,
        type_id,
        expected_revision,
        Action.CHANGE_CONTENT,
        settle,
    )


def _existing(types: TypeSet, name: str) -> CardType:
    found = types.find(name)
    if not found:
        raise validation_failed(
            [FieldError("replace_with", "not_found", "There is no such type")],
            code="knowledge_type_invalid",
        )
    return found[0]


def _give_type(
    storage: KnowledgeStorage, draft_id: str, rows: list[Row], proposed: CardType, wanted: CardType
) -> None:
    by_label = {field.label.casefold(): field.key for field in wanted.fields}
    moved = {}
    for field in proposed.fields:
        same = field.key if wanted.field(field.key) else by_label.get(field.label.casefold())
        if same:
            moved[field.key] = same
    changed, errors = [], []
    for row in rows:
        if row["type_id"] != proposed.id:
            continue
        stored = row["fields_jsonb"] or {}
        fields = for_type(stored, proposed.id, wanted.id)
        put_aside = dict(fields.pop(HIDDEN, None) or {})
        put_aside.pop(proposed.id, None)
        values = {key: stored[name] for name, key in moved.items() if name in stored}
        fields, wrong = change_values(wanted, fields, values)
        errors += [error.under(f"cards[{row['card_key']}]") for error in wrong]
        if put_aside:
            fields[HIDDEN] = put_aside
        card = replace(
            card_from_row(row), type_id=wanted.id, entity_type=wanted.name, fields=fields
        )
        changed.append(
            {
                **row,
                "type_id": wanted.id,
                "fields_jsonb": fields,
                "content_jsonb": card.content(),
                "content_hash": card.content_hash(),
            }
        )
    if errors:
        raise validation_failed(errors, code="knowledge_type_does_not_fit")
    if changed:
        storage.upsert_draft_cards(draft_id, changed)
    batch = load_batch(storage, draft_id)
    if batch and batch.problems:
        problems = tuple(
            {**item, "type_id": wanted.id} if item["type_id"] == proposed.id else item
            for item in batch.problems
        )
        storage.put_batch(draft_id, replace(batch, problems=problems).stored())


def _without(proposals: Proposals, section: str, proposed_id: str) -> Proposals:
    left = [item for item in proposals.get(section, ()) if item["id"] != proposed_id]
    return {**proposals, section: left}


def _give_kind(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    draft_id: str,
    rows: list[Row],
    proposed: str,
    wanted: str,
) -> None:
    kinds = open_kinds(storage, scope, lock="share")
    kind = kinds.find(wanted)
    if kind is None or kind.hidden:
        raise validation_failed(
            [FieldError("replace_with", "not_found", "There is no such kind of link")],
            code="knowledge_relation_kind_invalid",
        )
    links, moved = [], []
    for row in rows:
        card = card_from_row(row)
        changed = [item.card for item in card.relations if item.kind == proposed]
        if not changed:
            continue
        links += [NewLink(row["card_id"], target, kind, "replace_with") for target in changed]
        relations = dict.fromkeys(
            Relation(kind.id, item.card) if item.kind == proposed else item
            for item in card.relations
        )
        card = replace(card, relations=tuple(relations))
        content = {"content_jsonb": card.content(), "content_hash": card.content_hash()}
        moved.append({**row, **content})
    if moved:
        storage.upsert_draft_cards(draft_id, moved)
    errors = wrong_ends(
        storage, scope, kinds, links, {row["card_id"]: row["type_id"] for row in rows}
    )
    if errors:
        raise validation_failed(errors[:1], code="knowledge_relation_kind_invalid")


__all__ = ["decide_kind", "decide_type"]
