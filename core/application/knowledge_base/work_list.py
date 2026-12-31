"""The cards of a base together with those that wait in drafts (ADR 0086 §6).

A person who opens a base sees one list: what is published, what changed since and what is
new. A draft is only how the cards arrived. The exact list for assistants, workflows and
sites (queries.py) knows nothing of drafts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from core.application.knowledge_base.access import DRAFT_PERMISSION, Action, holds
from core.application.knowledge_base.bases import actor_of, is_manager, open_base
from core.application.knowledge_base.computed_relations import link_facts
from core.application.knowledge_base.draft_saving import MAX_CARDS_PER_DRAFT
from core.application.knowledge_base.drafts import OPEN_STATUSES, card_problems, splits
from core.application.knowledge_base.file_sources import SourceFiles
from core.application.knowledge_base.following import linked_view, narrow_to_linked
from core.application.knowledge_base.labels import LabelRules
from core.application.knowledge_base.models import FieldError, validation_failed
from core.application.knowledge_base.narrowing import (
    LIST_FILTER_NAMES,
    parse_filter,
    parse_sort,
)
from core.application.knowledge_base.proposals import (
    stored_proposals,
    with_proposed,
    with_proposed_types,
)
from core.application.knowledge_base.queries import DEFAULT_PAGE, MAX_PAGE, list_item, today
from core.application.knowledge_base.read_log import record_read, record_reads
from core.application.knowledge_base.relation_kinds import open_kinds
from core.application.knowledge_base.schema import TypeSet
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.system_cards import named_keys
from core.application.management.scope import ScopeContext

#: What each choice of the reader stands for.
STATES: Mapping[str, tuple[str, ...]] = {
    "all": ("draft", "changed", "published"),
    "draft": ("draft",),
    "changed": ("changed",),
    "published": ("published",),
}
_WAITING = ("draft", "changed")


def _open_drafts(
    storage: KnowledgeStorage, scope: ScopeContext, base_id: str, upload: str
) -> dict[str, Row]:
    """The drafts whose cards this person may decide about one by one. The others are shown
    as what they are: one import, or the state of one source."""
    if not holds(scope, DRAFT_PERMISSION):
        return {}
    author = None if is_manager(scope) else actor_of(scope)[1]
    rows = storage.drafts(
        str(scope.account_id), statuses=OPEN_STATUSES, base_id=base_id, author=author
    )
    return {row["id"]: row for row in rows if splits(row) and upload in ("", row["id"])}


def _incomplete(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base: Row,
    types: TypeSet,
    drafts: Mapping[str, Row],
    rows: Sequence[Row],
) -> set[tuple[str, str]]:
    """The drafted cards of the page that cannot be published as they are."""
    kinds = open_kinds(storage, scope)
    for draft in drafts.values():
        with_proposed(kinds, stored_proposals(draft))
    current = storage.revisions_of(
        {
            row["card_id"]: int(row["published_revision"])
            for row in rows
            if row["state"] == "changed"
        }
    )
    named = named_keys(rows)
    published = {
        key
        for key, card in storage.cards_by_key(str(base["id"]), named).items()
        if card["published_revision"]
    }
    together = {(row["draft_id"], row["card_key"]) for row in storage.drafted_keys(drafts, named)}
    labels = LabelRules(base)
    found = set()
    for row in rows:
        known = published | {key for draft_id, key in together if draft_id == row["draft_id"]}
        # The card itself is in its draft too.
        known.add(str(row["card_key"]))
        if card_problems(
            row, current.get(row["card_id"]), types=types, kinds=kinds, labels=labels, known=known
        ):
            found.add((row["draft_id"], row["card_id"]))
    return found


def list_with_drafts(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    *,
    state: str = "all",
    upload: str = "",
    filters: Mapping[str, Any] | None = None,
    linked_to: Mapping[str, Any] | None = None,
    sort: str = "",
    page: int = 1,
    limit: int = DEFAULT_PAGE,
) -> dict[str, Any]:
    """One page of the base as it is now. An administrator sees the drafted cards of all
    authors, another person their own. ``upload`` leaves the cards of one draft."""
    if state not in STATES:
        raise validation_failed(
            [FieldError("state", "invalid", f"One of {', '.join(STATES)}")],
            code="knowledge_filter_invalid",
        )
    size = max(1, min(int(limit), MAX_PAGE))
    with session() as storage:
        base, allowed = open_base(storage, scope, base_id, Action.READ)
        types = TypeSet(storage.types(base_id))
        wanted, card_type = parse_filter(
            filters or {}, types, today=today(), names=LIST_FILTER_NAMES
        )
        order = parse_sort(sort, card_type)
        wanted, start = narrow_to_linked(storage, scope, wanted, linked_to)
        drafts = _open_drafts(storage, scope, base_id, upload)
        states = set(STATES[state]) & set(_WAITING if upload else STATES["all"])
        rows, total, waiting = storage.list_with_drafts(
            base_id=base_id,
            draft_ids=list(drafts),
            states=states,
            filters=wanted,
            sort=order,
            limit=size,
            offset=max(0, page - 1) * size,
        )
        drafted = [row for row in rows if row["draft_id"]]
        shown = {row["draft_id"]: drafts[row["draft_id"]] for row in drafted}
        for draft in shown.values():
            with_proposed_types(types, stored_proposals(draft))
        incomplete = _incomplete(storage, scope, base, types, shown, drafted) if drafted else set()
        files = SourceFiles(storage, scope, base_id, [row["content_jsonb"] for row in rows])
        if start and start["base_id"] != base_id:
            origin = {start["card_id"]: (start["base_id"], start["audience"])}
            record_reads(storage, scope, origin, "link")
        published = [row["card_id"] for row in rows if not row["draft_id"]]
        record_read(storage, scope, allowed, published, "list")
        facts = link_facts(storage, scope, wanted.linked, [row["card_id"] for row in rows])
    cards = []
    for row in rows:
        item = {
            **list_item(base_id, types, row, files),
            **facts.get(row["card_id"], {}),
            "state": row["state"],
            "draft": None,
        }
        if row["draft_id"]:
            draft = drafts[row["draft_id"]]
            item["draft"] = {
                **{key: draft[key] for key in ("id", "revision", "status", "author")},
                "arrived_via": draft["arrived_via"],
                "conflict": int(row["published_revision"]) != int(row["revision"]),
                "incomplete": (row["draft_id"], row["card_id"]) in incomplete,
            }
        cards.append(item)
    return {
        "base_id": base_id,
        "base_name": base["name"],
        "total": total,
        "waiting": waiting,
        "cards": cards,
        "next_cursor": None,
        **({"linked_to": linked_view(wanted.linked, start)} if wanted.linked and start else {}),
    }


def waiting_cards(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    *,
    state: str = "all",
    upload: str = "",
    filters: Mapping[str, Any] | None = None,
    linked_to: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Every drafted card that fits, by name only: what "select all" selects."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.SEE_DRAFT)
        types = TypeSet(storage.types(base_id))
        wanted, _type = parse_filter(filters or {}, types, today=today(), names=LIST_FILTER_NAMES)
        wanted, _start = narrow_to_linked(storage, scope, wanted, linked_to)
        drafts = _open_drafts(storage, scope, base_id, upload)
        rows, _total, _waiting = storage.list_with_drafts(
            base_id=base_id,
            draft_ids=list(drafts),
            states=set(STATES.get(state, ())) & set(_WAITING),
            filters=wanted,
            sort=parse_sort("title", None),
            limit=MAX_CARDS_PER_DRAFT,
        )
    return {
        "cards": [
            {
                "card_id": row["card_id"],
                "title": row["content_jsonb"].get("title") or "",
                "draft_id": row["draft_id"],
                "draft_revision": drafts[row["draft_id"]]["revision"],
            }
            for row in rows
        ]
    }


__all__ = ["STATES", "list_with_drafts", "waiting_cards"]
