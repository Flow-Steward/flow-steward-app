"""Drafts: continue, send for review, return and discard (ADR 0086 §6)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from core.application.knowledge_base.access import (
    DRAFT_PERMISSION,
    MANAGE_PERMISSION,
    PUBLISH_PERMISSION,
    READ_PERMISSION,
    Action,
    holds,
    readable_audiences,
    require_permission,
)
from core.application.knowledge_base.bases import actor_of, is_manager, open_base
from core.application.knowledge_base.file_sources import SourceFiles
from core.application.knowledge_base.models import (
    FieldError,
    card_from_row,
    conflict,
    is_uuid,
    same_card,
    validate_card,
    validation_failed,
)
from core.application.knowledge_base.proposals import (
    proposal_views,
    stored_proposals,
    unconfirmed,
    with_proposed,
)
from core.application.knowledge_base.read_log import record_read
from core.application.knowledge_base.relation_kinds import KindSet, open_kinds
from core.application.knowledge_base.run_access import RunScope
from core.application.knowledge_base.schema import TypeSet, publication_problems
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.system_cards import (
    named_keys,
    standard_problems,
    visible_standard,
)
from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext

MAX_COMMENT = 2000
OPEN_STATUSES = frozenset({"open", "submitted", "returned"})


def _draft_not_found() -> ServiceNotFoundError:
    message = "Draft not found"
    return ServiceNotFoundError(
        message, payload={"error": message, "code": "knowledge_draft_not_found"}
    )


def visible_draft(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    *,
    lock: bool = False,
) -> Row:
    """The draft, for its author and for administrators only."""
    draft = storage.draft(base_id, draft_id, lock=lock) if is_uuid(draft_id) else None
    if draft is None or not (is_manager(scope) or draft["author"] == actor_of(scope)[1]):
        raise _draft_not_found()
    return draft


def require_open(draft: Row, expected_revision: int | None) -> None:
    if draft["status"] not in OPEN_STATUSES:
        raise conflict(
            f"This draft was already {draft['status']}",
            "knowledge_draft_closed",
            status=draft["status"],
        )
    if expected_revision is not None and int(expected_revision) != draft["revision"]:
        raise conflict(
            "The draft has changed since you opened it. Review it again",
            "knowledge_draft_changed",
            revision=draft["revision"],
        )


def _change_draft(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    expected_revision: int | None,
    values: Mapping[str, Any],
    *,
    action: Action = Action.WRITE_DRAFT,
) -> dict[str, Any]:
    with session() as storage:
        open_base(storage, scope, base_id, action)
        draft = visible_draft(storage, scope, base_id, draft_id, lock=True)
        require_open(draft, expected_revision)
        storage.update_draft(draft_id, values)
        if values["status"] == "discarded":
            storage.delete_draft_cards(draft_id)
    return {"draft_id": draft_id, "revision": draft["revision"], "status": values["status"]}


def submit_draft(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    *,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Send for review. The administrator's earlier comment is answered by sending."""
    return _change_draft(
        session,
        scope,
        base_id,
        draft_id,
        expected_revision,
        {"status": "submitted", "comment": ""},
    )


def discard_draft(
    session: StorageSession, scope: ScopeContext, base_id: str, draft_id: str
) -> dict[str, Any]:
    return _change_draft(session, scope, base_id, draft_id, None, {"status": "discarded"})


def return_draft(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    *,
    comment: str,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Give a draft back to its author with the reason."""
    text = str(comment or "").strip()
    if not 1 <= len(text) <= MAX_COMMENT:
        raise validation_failed(
            [FieldError("comment", "required", "Say what the author should change")],
            code="knowledge_comment_required",
        )
    return _change_draft(
        session,
        scope,
        base_id,
        draft_id,
        expected_revision,
        {"status": "returned", "comment": text},
        action=Action.PUBLISH,
    )


def remove_from_draft(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    card_id: str,
    *,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Drop one card from the draft. The published card, if any, is not touched."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.WRITE_DRAFT)
        draft = visible_draft(storage, scope, base_id, draft_id, lock=True)
        require_open(draft, expected_revision)
        rows = storage.draft_cards(draft_id)
        if len(rows) > 1 and any((row["standard_jsonb"] or {}).get("manifest") for row in rows):
            raise conflict(
                "The description of a system is published as a whole. Correct the card, or "
                "discard the draft",
                "knowledge_description_whole",
            )
        removed = storage.delete_draft_cards(draft_id, {card_id}) if is_uuid(card_id) else 0
        if not removed:
            raise _draft_not_found()
        revision = int(draft["revision"]) + 1
        status = draft["status"] if is_manager(scope) else "open"
        storage.update_draft(draft_id, {"revision": revision, "status": status})
    return {"draft_id": draft_id, "revision": revision, "status": status}


def known_card_keys(storage: KnowledgeStorage, base_id: str, rows: Sequence[Row]) -> set[str]:
    """The cards of the draft, and the published ones that its described cards name."""
    named = storage.cards_by_key(base_id, named_keys(rows))
    published = {key for key, card in named.items() if card["published_revision"]}
    return published | {str(row["card_key"]) for row in rows}


def draft_summary(row: Row) -> dict[str, Any]:
    keys = ("id", "base_id", "base_name", "status", "revision", "author", "arrived_via")
    return {
        **{key: row.get(key) for key in keys},
        "comment": row["comment"],
        "updated_at": row["updated_at"],
        "card_count": int(row["card_count"]),
        "first_title": row.get("first_title") or "",
    }


def _listed(
    session: StorageSession, scope: ScopeContext, statuses: frozenset[str], **filters: Any
) -> list[Row]:
    with session() as storage:
        rows = storage.drafts(str(scope.account_id), statuses=statuses, **filters)
    audiences = readable_audiences(scope)
    return [row for row in rows if row["audience"] in audiences]


def list_drafts(
    session: StorageSession, scope: ScopeContext, base_id: str | None = None
) -> list[dict[str, Any]]:
    """The caller's own unfinished drafts."""
    require_permission(scope, READ_PERMISSION)
    require_permission(scope, DRAFT_PERMISSION)
    if base_id is not None:
        with session() as storage:
            open_base(storage, scope, base_id, Action.WRITE_DRAFT)
    rows = _listed(session, scope, OPEN_STATUSES, base_id=base_id, author=actor_of(scope)[1])
    return [draft_summary(row) for row in rows]


def review_queue(session: StorageSession, scope: ScopeContext) -> list[dict[str, Any]]:
    """Drafts waiting for a decision: everything sent for review, and what this
    administrator's own assistant prepared, which only a person may publish."""
    require_permission(scope, MANAGE_PERMISSION)
    actor = actor_of(scope)[1]
    rows = _listed(session, scope, OPEN_STATUSES)
    return [
        draft_summary(row)
        for row in rows
        if row["status"] == "submitted"
        or (row["status"] == "open" and row["author"] == actor and row["arrived_via"] == "mcp")
    ]


def get_draft(
    session: StorageSession, scope: ScopeContext, base_id: str, draft_id: str
) -> dict[str, Any]:
    """A draft with its cards, each beside the revision it would replace."""
    with session() as storage:
        base, allowed = open_base(storage, scope, base_id, Action.WRITE_DRAFT)
        draft = visible_draft(storage, scope, base_id, draft_id)
        rows = storage.draft_cards(draft_id)
        types = TypeSet(storage.types(base_id))
        proposals = stored_proposals(draft)
        kinds = with_proposed(open_kinds(storage, scope), proposals)
        published = storage.cards_by_id(str(scope.account_id), {row["card_id"] for row in rows})
        # The published text beside a draft is a read like any other.
        shown = [card_id for card_id, card in published.items() if card["published_revision"]]
        record_read(storage, scope, allowed, shown, "draft")
        known = known_card_keys(storage, base_id, rows)
        cards = []
        now = {
            card_id: storage.revision(card_id, int(card["published_revision"]))
            for card_id, card in published.items()
            if card["published_revision"]
        }
        contents = [row["content_jsonb"] for row in (*rows, *now.values())]
        files = SourceFiles(storage, scope, base_id, contents)
        for row in rows:
            card = published.get(row["card_id"])
            current = int((card or {}).get("published_revision") or 0)
            before = now.get(row["card_id"])
            problems = validate_card(card_from_row(row), publishing=True)
            problems += publication_problems(types.get(row["type_id"]), row["fields_jsonb"])
            problems += unconfirmed(row, kinds)
            problems += standard_problems(row, known)
            cards.append(
                {
                    "card_id": row["card_id"],
                    "card_key": row["card_key"],
                    # A draft that names nobody leaves the card with whom it has.
                    "owner_user_id": row["owner_user_id"] or (card or {}).get("owner_user_id"),
                    "base_revision": row["base_revision"],
                    "published_revision": current,
                    "conflict": current != row["base_revision"],
                    "change": "new"
                    if before is None
                    else "unchanged"
                    if same_card(before, row)
                    else "changed",
                    "content": visible_content(storage, scope, types, kinds, files, row, rows),
                    "published": visible_content(storage, scope, types, kinds, files, before, rows)
                    if before
                    else None,
                    "errors": [problem.view() for problem in problems],
                }
            )
    return {
        "id": draft["id"],
        "base_id": base["id"],
        "base_name": base["name"],
        "status": draft["status"],
        "revision": draft["revision"],
        "author": draft["author"],
        "arrived_via": draft["arrived_via"],
        "comment": draft["comment"],
        "updated_at": draft["updated_at"],
        "can_publish": holds(scope, PUBLISH_PERMISSION),
        "cards": cards,
        # New kinds of link that an administrator has to decide about before publication.
        "proposals": proposal_views(proposals, rows),
    }


def can_see_card(scope: ScopeContext, card: Row) -> bool:
    """Whether the title of this card may be shown. What was withdrawn or archived is left
    to administrators, who may bring it back. A workflow sees the bases of its step."""
    if isinstance(scope, RunScope) and str(card["base_id"]) not in scope.base_ids:
        return False
    return card["audience"] in readable_audiences(scope) and (
        is_manager(scope) or (card["published_revision"] and card["base_status"] == "active")
    )


def visible_content(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    types: TypeSet,
    kinds: KindSet,
    files: SourceFiles,
    row: Row,
    draft_rows: Sequence[Row] = (),
) -> dict[str, Any]:
    """Card content for its editor: links to cards the reader cannot see are left out,
    the others carry the title to show. So are the values of fields the type has no more."""
    content: Mapping[str, Any] = row["content_jsonb"]
    relations = content.get("relations") or []
    targets = storage.cards_by_id(
        str(scope.account_id), {str(item["card_id"]) for item in relations}
    )
    drafted = {str(row["card_id"]): row for row in draft_rows}
    visible = []
    for item in relations:
        card_id = str(item["card_id"])
        target = targets.get(card_id)
        if card_id in drafted:
            title = drafted[card_id]["content_jsonb"].get("title") or drafted[card_id]["card_key"]
        elif target is not None and can_see_card(scope, target):
            title = target.get("title") or target["card_key"]
        else:
            continue
        relation = kinds.get(item["kind"]).reads(reverse=False)
        visible.append(
            {"kind": item["kind"], "relation": relation, "card_id": card_id, "title": title}
        )
    return {
        **content,
        **types.of_card(row),
        "sources": files.view(content),
        **visible_standard(row.get("standard_jsonb")),
        "relations": visible,
        "workflows": linked_workflows(storage, scope, content),
    }


def linked_workflows(
    storage: KnowledgeStorage, scope: ScopeContext, content: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """The workflows a card is about. One deleted since is marked and has no name."""
    ids = content.get("workflows") or []
    names = storage.workflows(str(scope.account_id), ids) if ids else {}
    return [
        {"workflow_id": item, "name": names.get(item, ""), "missing": item not in names}
        for item in ids
    ]


__all__ = [
    "OPEN_STATUSES",
    "can_see_card",
    "discard_draft",
    "get_draft",
    "known_card_keys",
    "linked_workflows",
    "list_drafts",
    "remove_from_draft",
    "require_open",
    "return_draft",
    "review_queue",
    "submit_draft",
    "visible_content",
    "visible_draft",
]
