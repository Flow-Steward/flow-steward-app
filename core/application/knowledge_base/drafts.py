"""Drafts: continue, send for review, return and discard (ADR 0086 §6)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from functools import partial
from types import MappingProxyType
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
from core.application.knowledge_base.batches import batch_view, load_batch
from core.application.knowledge_base.cached_reads import cached_reads
from core.application.knowledge_base.file_sources import SourceFiles
from core.application.knowledge_base.labels import LabelRules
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
    used_proposals,
    with_proposed,
    with_proposed_types,
)
from core.application.knowledge_base.read_log import record_read
from core.application.knowledge_base.relation_kinds import KindSet, open_kinds
from core.application.knowledge_base.run_access import NamedBasesScope
from core.application.knowledge_base.schema import TypeSet, publication_problems
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.sync_records import emptied, gone_cards
from core.application.knowledge_base.system_cards import (
    named_keys,
    standard_problems,
    visible_standard,
)
from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext

MAX_COMMENT = 2000
#: Cards of a draft that are read at once.
DRAFT_PAGE = 100
MAX_DRAFT_PAGE = 200
OPEN_STATUSES = frozenset({"open", "submitted", "returned"})
#: What a card of a draft is written with.
DRAFTED_FIELDS = (
    "card_id",
    "card_key",
    "base_revision",
    "owner_user_id",
    "type_id",
    "fields_jsonb",
    "standard_jsonb",
    "content_jsonb",
    "content_hash",
)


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


def require_seen_revision(expected_revision: int | None) -> None:
    """Whoever writes into a draft says which version of it they looked at."""
    if expected_revision is None:
        message = "Say which version of the draft you looked at"
        raise validation_failed(
            [FieldError("expected_revision", "required", message)],
            code="knowledge_draft_revision_required",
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
            empty_draft(storage, draft_id, draft["sync_jsonb"])
    return {"draft_id": draft_id, "revision": draft["revision"], "status": values["status"]}


def empty_draft(storage: KnowledgeStorage, draft_id: str, sync: Mapping[str, Any] | None) -> None:
    """What a discarded draft no longer needs. Its records count as not read."""
    storage.delete_draft_cards(draft_id)
    storage.delete_batch(draft_id)
    storage.update_draft(draft_id, {"sync_jsonb": emptied(sync or {})})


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
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    *,
    expected_revision: int,
) -> dict[str, Any]:
    """Throw away the version the person looked at, and never one written since."""
    return _change_draft(
        session,
        scope,
        base_id,
        draft_id,
        expected_revision,
        {"status": "discarded"},
        action=Action.SEE_DRAFT,
    )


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


def with_links(row: Row, alive: Callable[[str], bool]) -> Row:
    """The drafted card with only the links to cards that are ``alive``."""
    links = row["content_jsonb"].get("relations") or []
    kept = [link for link in links if alive(str(link["card_id"]))]
    if len(kept) == len(links):
        return row
    row = {**row, "content_jsonb": {**row["content_jsonb"], "relations": kept}}
    return {**row, "content_hash": card_from_row(row).content_hash()}


def _imported_whole(draft: Row, rows: Sequence[Row]) -> bool:
    """The folder of a system description. One an assistant writes card by card is not."""
    return draft["arrived_via"] == "import" and any(
        (row["standard_jsonb"] or {}).get("manifest") for row in rows
    )


def published_whole(base: Row, draft: Row, rows: Sequence[Row]) -> bool:
    """Whether the cards of this draft belong together: the state of a source that a workflow
    read, or the imported folder of a system description."""
    return bool(base["workflow_only"] or draft["sync_jsonb"] or _imported_whole(draft, rows))


def remove_from_draft(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    card_ids: Collection[str],
    *,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Drop cards from the draft, and the links of its other cards to them. Published cards
    are not touched. A draft that says nothing any more is discarded with its last card."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.WRITE_DRAFT)
        draft = visible_draft(storage, scope, base_id, draft_id, lock=True)
        require_open(draft, expected_revision)
        rows = storage.draft_cards(draft_id)
        if len(rows) > 1 and _imported_whole(draft, rows):
            raise conflict(
                "The description of a system is published as a whole. Correct the card, or "
                "discard the draft",
                "knowledge_description_whole",
            )
        named = {card_id for card_id in card_ids if is_uuid(card_id)}
        removed = storage.delete_draft_cards(draft_id, named) if named else 0
        if not removed:
            raise _draft_not_found()
        revision = int(draft["revision"]) + 1
        status = draft["status"] if is_manager(scope) else "open"
        sync = draft["sync_jsonb"] or {}
        if not sync:
            # Publishing the records of a workflow drops such links by itself.
            published = storage.cards_by_id(str(scope.account_id), named)
            gone = {
                key for key in named if not (published.get(key) or {}).get("published_revision")
            }
            left = [row for row in rows if str(row["card_id"]) not in named]
            changed = [
                {field: kept[field] for field in DRAFTED_FIELDS}
                for row in left
                if (kept := with_links(row, lambda card_id: card_id not in gone)) is not row
            ]
            if changed:
                storage.upsert_draft_cards(draft_id, changed)
        batch = load_batch(storage, draft_id)
        if removed == len(rows) and not sync.get("gone") and not (batch and batch.problems):
            # An empty draft would keep its file as waiting, and nobody would read it again.
            status = "discarded"
            empty_draft(storage, draft_id, sync)
        storage.update_draft(draft_id, {"revision": revision, "status": status})
    return {"draft_id": draft_id, "revision": revision, "status": status}


def known_card_keys(storage: KnowledgeStorage, base_id: str, rows: Sequence[Row]) -> set[str]:
    """The cards of the draft, and the published ones that its described cards name."""
    named = storage.cards_by_key(base_id, named_keys(rows))
    published = {key for key, card in named.items() if card["published_revision"]}
    return published | {str(row["card_key"]) for row in rows}


def splits(row: Row) -> bool:
    """Whether the cards of this listed draft can be decided about one by one."""
    imported = row["arrived_via"] == "import" and row["has_manifest"]
    return not (row["workflow_only"] or row["sync_jsonb"] or imported)


def _open_questions(storage: KnowledgeStorage, row: Row) -> int:
    """What a person settles about the draft itself before its cards can be published."""
    proposals = stored_proposals(row)
    waiting = used_proposals(proposals, storage.draft_cards(row["id"])) if proposals else {}
    return (
        sum(len(items) for items in waiting.values())
        + int(row["problem_count"])
        + bool(row["has_older"])
    )


def draft_summary(row: Row) -> dict[str, Any]:
    keys = ("id", "base_id", "base_name", "status", "revision", "author", "arrived_via")
    return {
        **{key: row.get(key) for key in keys},
        "comment": row["comment"],
        "created_at": row.get("created_at"),
        "updated_at": row["updated_at"],
        "card_count": int(row["card_count"]),
        "first_title": row.get("first_title") or "",
        # Published cards the draft unpublishes, because their records are gone.
        "gone_count": len((row["sync_jsonb"] or {}).get("gone") or ()),
        # Its cards are published or thrown away only together.
        "whole": not splits(row),
        "questions": row["questions"],
    }


def _listed(
    session: StorageSession, scope: ScopeContext, statuses: frozenset[str], **filters: Any
) -> list[Row]:
    with session() as storage:
        rows = [
            {**row, "questions": _open_questions(storage, row)}
            for row in storage.drafts(str(scope.account_id), statuses=statuses, **filters)
        ]
    audiences = readable_audiences(scope)
    return [row for row in rows if row["audience"] in audiences]


def list_drafts(
    session: StorageSession, scope: ScopeContext, base_id: str | None = None
) -> list[dict[str, Any]]:
    """The caller's own unfinished drafts. In a base an administrator sees everybody's: whoever
    opens it has to learn that work waits there."""
    require_permission(scope, READ_PERMISSION)
    require_permission(scope, DRAFT_PERMISSION)
    if base_id is not None:
        with session() as storage:
            open_base(storage, scope, base_id, Action.SEE_DRAFT)
    author = None if base_id is not None and is_manager(scope) else actor_of(scope)[1]
    rows = _listed(session, scope, OPEN_STATUSES, base_id=base_id, author=author)
    return [draft_summary(row) for row in rows]


def review_queue(session: StorageSession, scope: ScopeContext) -> list[dict[str, Any]]:
    """Drafts waiting for a decision: everything sent for review, what a workflow left, and
    what this administrator's own assistant prepared, which only a person may publish."""
    require_permission(scope, MANAGE_PERMISSION)
    actor = actor_of(scope)[1]
    rows = _listed(session, scope, OPEN_STATUSES)
    return [
        draft_summary(row)
        for row in rows
        if row["status"] == "submitted"
        or (row["status"] == "open" and row["author"] == actor and row["arrived_via"] == "mcp")
        # Nobody else looks at what a workflow left unpublished.
        or (row["status"] == "open" and row["arrived_via"] == "workflow")
    ]


def card_problems(
    row: Row,
    published: Row | None,
    *,
    types: TypeSet,
    kinds: KindSet,
    labels: LabelRules,
    known: Collection[str],
) -> list[FieldError]:
    """What keeps one drafted card from being published. ``known`` are the cards that a
    described card may name."""
    return [
        *validate_card(card_from_row(row), publishing=True),
        *publication_problems(types.get(row["type_id"]), row["fields_jsonb"]),
        *labels.problems(row["type_id"], row["content_jsonb"], published),
        *unconfirmed(row, kinds, types),
        *standard_problems(row, known),
    ]


def _change_of(row: Row, before: Row | None) -> str:
    if before is None:
        return "new"
    return "unchanged" if same_card(before, row) else "changed"


def _warm(
    storage: KnowledgeStorage, scope: ScopeContext, contents: Sequence[Mapping[str, Any]]
) -> None:
    """Read what the shown cards name at once."""
    links = {
        str(item["card_id"]) for content in contents for item in content.get("relations") or ()
    }
    storage.cards_by_id(str(scope.account_id), links)
    named = {item for content in contents for item in content.get("workflows") or ()}
    storage.workflows(str(scope.account_id), named)


def get_draft(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    *,
    after: int = 0,
    limit: int = DRAFT_PAGE,
    card_id: str = "",
) -> dict[str, Any]:
    """A draft with its cards, each beside the revision it would replace. A large one is
    read in parts, and the cards somebody has to look at come first. With ``card_id`` only
    that card of it."""
    first, limit = max(0, after), max(1, min(limit, MAX_DRAFT_PAGE))
    with session() as opened:
        storage = cached_reads(opened)
        base, allowed = open_base(storage, scope, base_id, Action.SEE_DRAFT)
        draft = visible_draft(storage, scope, base_id, draft_id)
        rows = storage.draft_cards(draft_id)
        proposals = stored_proposals(draft)
        types = with_proposed_types(TypeSet(storage.types(base_id)), proposals)
        kinds = with_proposed(open_kinds(storage, scope), proposals)
        published = storage.cards_by_id(str(scope.account_id), {row["card_id"] for row in rows})
        known = known_card_keys(storage, base_id, rows)
        now = storage.revisions_of(
            {
                card_id: int(card["published_revision"])
                for card_id, card in published.items()
                if card["published_revision"]
            }
        )
        labels = LabelRules(base)
        cards = []
        # Cards whose record is gone from the source: publishing the draft unpublishes them.
        gone = [
            {"card_id": str(card["id"]), "title": card["title"] or card["card_key"]}
            for card in gone_cards(storage, draft)
        ]
        for row in rows:
            card = published.get(row["card_id"]) or {}
            current = int(card.get("published_revision") or 0)
            problems = card_problems(
                row,
                now.get(row["card_id"]),
                types=types,
                kinds=kinds,
                labels=labels,
                known=known,
            )
            view = {
                "card_id": row["card_id"],
                "card_key": row["card_key"],
                # A draft that names nobody leaves the card with whom it has.
                "owner_user_id": row["owner_user_id"] or card.get("owner_user_id"),
                "base_revision": row["base_revision"],
                "published_revision": current,
                "conflict": current != row["base_revision"],
                "change": _change_of(row, now.get(row["card_id"])),
                "errors": [problem.view() for problem in problems],
            }
            cards.append((view, row))
        attention = sum(bool(view["conflict"] or view["errors"]) for view, _row in cards)
        if len(cards) > limit:
            cards.sort(key=lambda item: not (item[0]["conflict"] or item[0]["errors"]))
        page = cards[first : first + limit]
        if card_id:
            page = [item for item in cards if str(item[0]["card_id"]) == card_id]
        # The published text beside a draft is a read like any other.
        shown = [view["card_id"] for view, _row in page if view["card_id"] in now]
        record_read(storage, scope, allowed, shown, "draft")
        contents = [row["content_jsonb"] for _view, row in page]
        contents += [now[card_id]["content_jsonb"] for card_id in shown]
        _warm(storage, scope, contents)
        files = SourceFiles(storage, scope, base_id, contents)
        drafted = {str(row["card_id"]): row for row in rows}
        for view, row in page:
            before = now.get(view["card_id"])
            see = partial(visible_content, storage, scope, types, kinds, files, drafted=drafted)
            view["content"] = see(row)
            view["published"] = see(before) if before else None
        batch = batch_view(storage, str(scope.account_id), load_batch(storage, draft_id), rows)
        publishes = holds(scope, PUBLISH_PERMISSION)
        whole = published_whole(base, draft, rows)
        counts = Counter(view["change"] for view, _row in cards)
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
        "can_publish": publishes,
        "whole": whole,
        # Some of its cards, while the others stay in the draft.
        "can_publish_part": publishes and not whole,
        "can_remove_cards": not (base["workflow_only"] or _imported_whole(draft, rows)),
        "card_count": len(cards),
        "counts": {name: counts[name] for name in ("new", "changed", "unchanged")},
        # Cards that cannot be published as they are.
        "attention": attention,
        "cards": [view for view, _row in page],
        "next_after": first + limit if not card_id and first + limit < len(cards) else None,
        # The file the draft was filled from, when there was one.
        "batch": batch,
        # New kinds of link and types that an administrator has to decide about before publication.
        "proposals": proposal_views(proposals, rows),
        "gone": gone,
        "held": bool((draft["sync_jsonb"] or {}).get("held")),
    }


def can_see_card(scope: ScopeContext, card: Row) -> bool:
    """Whether the title of this card may be shown. What was withdrawn or archived is left
    to administrators, who may bring it back. A workflow sees the bases of its step."""
    if isinstance(scope, NamedBasesScope) and str(card["base_id"]) not in scope.base_ids:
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
    *,
    drafted: Mapping[str, Row] = MappingProxyType({}),
) -> dict[str, Any]:
    """Card content for its editor: links to cards the reader cannot see are left out,
    the others carry the title to show. So are the values of fields the type has no more."""
    content: Mapping[str, Any] = row["content_jsonb"]
    relations = content.get("relations") or []
    targets = storage.cards_by_id(
        str(scope.account_id), {str(item["card_id"]) for item in relations}
    )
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
    "DRAFTED_FIELDS",
    "DRAFT_PAGE",
    "OPEN_STATUSES",
    "can_see_card",
    "card_problems",
    "discard_draft",
    "empty_draft",
    "get_draft",
    "known_card_keys",
    "linked_workflows",
    "list_drafts",
    "published_whole",
    "remove_from_draft",
    "require_open",
    "require_seen_revision",
    "return_draft",
    "review_queue",
    "splits",
    "submit_draft",
    "visible_content",
    "visible_draft",
    "with_links",
]
