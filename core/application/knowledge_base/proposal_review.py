"""An administrator decides about what a draft proposes (ADR 0086 §5)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from core.application.knowledge_base.access import MANAGE_PERMISSION, Action, require_permission
from core.application.knowledge_base.bases import open_base
from core.application.knowledge_base.drafts import require_open, visible_draft
from core.application.knowledge_base.models import (
    FieldError,
    Relation,
    card_from_row,
    validation_failed,
)
from core.application.knowledge_base.proposals import (
    RELATION_KINDS,
    Proposals,
    stored_proposals,
    used_proposals,
)
from core.application.knowledge_base.relation_kinds import (
    NewLink,
    add_kind,
    open_kinds,
    wrong_ends,
)
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext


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
    with session() as storage:
        open_base(storage, scope, base_id, Action.WRITE_DRAFT)
        draft = visible_draft(storage, scope, base_id, draft_id, lock=True)
        require_open(draft, expected_revision)
        rows = storage.draft_cards(draft_id)
        proposals = used_proposals(stored_proposals(draft), rows)
        proposed = next(
            (item for item in proposals.get(RELATION_KINDS, ()) if item["id"] == kind_id), None
        )
        if proposed is None:
            message = "This draft proposes no such kind of link"
            raise ServiceNotFoundError(
                message, payload={"error": message, "code": "knowledge_proposal_not_found"}
            )
        values: dict[str, Any] = {"proposals_jsonb": _without(proposals, kind_id)}
        if replace_with:
            _give_kind(storage, scope, draft_id, rows, kind_id, replace_with)
            # The cards are not those that were reviewed any more.
            values["revision"] = int(draft["revision"]) + 1
        else:
            raw = {name: text for name, text in proposed.items() if name != "id"}
            add_kind(storage, scope, raw, kind_id=kind_id)
        storage.update_draft(draft_id, values)
    return {
        "draft_id": draft_id,
        "revision": values.get("revision", draft["revision"]),
        "status": draft["status"],
    }


def _without(proposals: Proposals, kind_id: str) -> Proposals:
    left = [item for item in proposals.get(RELATION_KINDS, ()) if item["id"] != kind_id]
    return {**proposals, RELATION_KINDS: left}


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
    links = []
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
        storage.upsert_draft_card(draft_id, {**row, **content})
    errors = wrong_ends(
        storage, scope, kinds, links, {row["card_id"]: row["type_id"] for row in rows}
    )
    if errors:
        raise validation_failed(errors[:1], code="knowledge_relation_kind_invalid")


__all__ = ["decide_kind"]
