"""Read one card, an exact list and a card's history (ADR 0086 §6, §7)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

from core.application.knowledge_base.access import (
    MANAGE_PERMISSION,
    READ_PERMISSION,
    Action,
    readable_audiences,
    require_permission,
)
from core.application.knowledge_base.bases import actor_of, base_view, is_manager, open_base
from core.application.knowledge_base.computed_relations import computed_links, link_facts
from core.application.knowledge_base.drafts import linked_workflows, visible_content
from core.application.knowledge_base.file_sources import SourceFiles
from core.application.knowledge_base.following import linked_view, narrow_to_linked
from core.application.knowledge_base.models import (
    CATEGORY_SEPARATOR,
    BaseKind,
    card_notices,
    is_uuid,
)
from core.application.knowledge_base.narrowing import (
    LIST_FILTER_NAMES,
    parse_filter,
    parse_sort,
)
from core.application.knowledge_base.publication import card_not_found
from core.application.knowledge_base.read_log import read_links, record_read, record_reads
from core.application.knowledge_base.relation_kinds import open_kinds
from core.application.knowledge_base.relations import card_path
from core.application.knowledge_base.schema import KINDS, TypeSet, field_lines
from core.application.knowledge_base.snapshots import (
    SNAPSHOT_MINUTES,
    encode_cursor,
    query_hash,
    resume,
)
from core.application.knowledge_base.storage import Row, StorageSession
from core.application.knowledge_base.sync_records import updated_by
from core.application.knowledge_base.system_cards import (
    short_standard,
    standard_lines,
    standard_notices,
    standard_views,
    visible_standard,
)
from core.application.knowledge_base.taxonomy import LIMIT as TERM_LIMIT
from core.application.knowledge_base.taxonomy import SEPARATOR, initial
from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext

DEFAULT_PAGE = 50
MAX_PAGE = 200
SUMMARY = 280
#: What the description of a base lists of its categories and tags.
MAX_CATEGORIES = 300
MAX_TAGS = 100


def today() -> date:
    return datetime.now(UTC).date()


def summary(content: Mapping[str, Any]) -> str:
    text = " ".join(str(content.get("description") or "").split())
    return text if len(text) <= SUMMARY else text[:SUMMARY].rsplit(" ", 1)[0] + "…"


def get_card(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    card_id: str,
    *,
    revision: int | None = None,
    how: str = "get",
) -> dict[str, Any]:
    """The published card. Asked for a revision that was replaced, it says so and does
    not pass the new text off as the one that was cited."""
    with session() as storage:
        base, allowed = open_base(storage, scope, base_id, Action.READ)
        card = storage.card(base_id, card_id) if is_uuid(card_id) else None
        if card is None:
            raise card_not_found()
        current = card["published_revision"]
        if current is None:
            message = "This card was withdrawn and is no longer published"
            raise ServiceNotFoundError(
                message, payload={"error": message, "code": "knowledge_card_withdrawn"}
            )
        view: dict[str, Any] = {
            "base_id": base_id,
            "base_name": base["name"],
            "card_id": card_id,
            "current_revision": current,
            "path": card_path(base_id, card_id, int(current)),
        }
        if revision is not None and int(revision) != int(current):
            return {**view, "status": "replaced", "revision": int(revision)}
        row = storage.revision(card_id, int(current))
        assert row is not None
        record_read(storage, scope, allowed, [card_id], how)
        links = read_links(storage, scope, readable_audiences(scope), [card_id])[card_id]
        kinds = open_kinds(storage, scope)
        counted = computed_links(storage, scope, kinds, card_id)
        types = TypeSet(storage.types(base_id))
        workflows = linked_workflows(storage, scope, row["content_jsonb"])
        files = SourceFiles(storage, scope, base_id, [row["content_jsonb"]])
        source = updated_by(storage, card_id)
    content = {key: value for key, value in row["content_jsonb"].items() if key != "relations"}
    return {
        **view,
        **content,
        **types.of_card(row),
        **visible_standard(row["standard_jsonb"]),
        "fields_text": "\n".join(
            [
                *field_lines(types.get(row["type_id"]), row["fields_jsonb"]),
                *standard_lines(row["standard_jsonb"]),
            ]
        ),
        "workflows": workflows,
        "sources": files.view(content),
        "status": "current",
        "revision": int(current),
        "card_key": card["card_key"],
        "owner_name": card["owner_name"],
        **({"owner_user_id": card["owner_user_id"]} if is_manager(scope) else {}),
        "published_at": row["published_at"],
        # The workflow that replaces this text when its source changes.
        "updated_by": source,
        "notices": [
            *card_notices(content, today()),
            *files.notices(content),
            *standard_notices(row["standard_jsonb"]),
        ],
        **links,
        # What data links to it, apart from what people wrote.
        "computed_relations": counted,
        # What these links mean, for an assistant that has only this card.
        "relation_kinds": [
            {
                "kind": kind.id,
                "name": kind.name,
                "reverse_name": kind.reverse_name,
                "meaning": kind.meaning,
            }
            for kind in map(
                kinds.get, sorted({link["kind"] for link in (*links["relations"], *counted)})
            )
        ],
    }


def list_records(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    *,
    filters: Mapping[str, Any] | None = None,
    linked_to: Mapping[str, Any] | None = None,
    sort: str = "",
    cursor: str | None = None,
    limit: int = DEFAULT_PAGE,
    how: str = "list",
) -> dict[str, Any]:
    """An exact list by filters: every match, page by page, on one snapshot.

    ``linked_to`` leaves the cards linked to one card. Links have no snapshot: like access,
    they are asked for again on every page."""
    size = max(1, min(int(limit), MAX_PAGE))
    kind, actor = actor_of(scope)
    with session() as storage:
        base, allowed = open_base(storage, scope, base_id, Action.READ)
        types = TypeSet(storage.types(base_id))
        wanted, card_type = parse_filter(
            filters or {}, types, today=today(), names=LIST_FILTER_NAMES
        )
        if kind != "human" and not wanted.marked:
            # What the system no longer has is for its owner to decide, not for an assistant
            # or a workflow.
            wanted = replace(wanted, marked="without")
        order = parse_sort(sort, card_type)
        wanted, start = narrow_to_linked(storage, scope, wanted, linked_to)
        wanted_hash = query_hash(base_id, wanted, order)
        snapshot_id, seq, after = None, int(base["snapshot_seq"]), None
        if cursor:
            snapshot_id, seq, after = resume(
                storage, cursor, actor=actor, expected_hash=wanted_hash
            )
        rows, total = storage.list_page(
            base_id=base_id,
            snapshot_seq=seq,
            filters=wanted,
            sort=order,
            after=after,
            limit=size + 1,
        )
        page, more = rows[:size], len(rows) > size
        files = SourceFiles(storage, scope, base_id, [row["content_jsonb"] for row in page])
        if start and start["base_id"] != base_id:
            origin = {start["card_id"]: (start["base_id"], start["audience"])}
            record_reads(storage, scope, origin, "link")
        record_read(storage, scope, allowed, [row["card_id"] for row in page], how)
        facts = link_facts(storage, scope, wanted.linked, [row["card_id"] for row in page])
        next_cursor = None
        if more:
            if snapshot_id is None:
                snapshot_id = storage.open_snapshot(
                    base_id=base_id,
                    snapshot_seq=seq,
                    actor=actor,
                    query_hash=wanted_hash,
                    minutes=SNAPSHOT_MINUTES,
                )
            next_cursor = encode_cursor(snapshot_id, page[-1]["sort_key"], page[-1]["card_id"])
    return {
        "base_id": base_id,
        "base_name": base["name"],
        "snapshot": seq,
        "total": total,
        "cards": [
            {**_list_item(base_id, types, row, files), **facts.get(row["card_id"], {})}
            for row in page
        ],
        "next_cursor": next_cursor,
        **({"linked_to": linked_view(wanted.linked, start)} if wanted.linked and start else {}),
    }


def _short_fields(types: TypeSet, row: Row) -> dict[str, Any]:
    """The card's type and the values a table can show; long ones are read in the card."""
    view = types.of_card(row)
    card_type = types.get(view["type_id"])
    if card_type:
        short = {item.key for item in card_type.fields if KINDS[item.kind].column}
        view["fields"] = {key: item for key, item in view["fields"].items() if key in short}
    return view


def _list_item(
    base_id: str, types: TypeSet, row: Row, files: SourceFiles | None = None
) -> dict[str, Any]:
    content = row["content_jsonb"]
    return {
        **_short_fields(types, row),
        **short_standard(row["standard_jsonb"]),
        "card_id": row["card_id"],
        "card_key": row["card_key"],
        "title": content.get("title") or "",
        "summary": summary(content),
        "categories": content.get("categories") or [],
        "tags": content.get("tags") or [],
        "review_by": content.get("review_by") or "",
        "notices": [
            *card_notices(content, today()),
            *(files.notices(content) if files else ()),
            *standard_notices(row["standard_jsonb"]),
        ],
        "revision": row["revision"],
        "owner_name": row["owner_name"],
        "published_at": row["published_at"],
        "path": card_path(base_id, row["card_id"], int(row["revision"])),
    }


def _taxonomy_view(base: Row, categories: list[Row], tags: list[Row]) -> Row:
    """Published usage guides selection in the unnamed tree only. It never grants
    permissions or becomes a stored constraint when a term is renamed."""
    vocabulary = initial(
        base,
        sorted(categories, key=lambda row: row["name"]),
        sorted(tags, key=lambda row: row["name"]),
    )
    usage = {row["name"]: row["used_by"] for row in categories if row.get("used_by")}
    if usage:
        vocabulary["groups"] = [
            {**group, "usage": {term: usage[term] for term in group["terms"] if term in usage}}
            if group["id"] == "default" and not group["name"] and not group["type_ids"]
            else group
            for group in vocabulary["groups"]
        ]
    return vocabulary


def list_structures(session: StorageSession, scope: ScopeContext) -> dict[str, Any]:
    """The management tables share one account-scoped, read-only projection."""
    require_permission(scope, MANAGE_PERMISSION)
    require_permission(scope, READ_PERMISSION)
    with session() as storage:
        rows = storage.structures(str(scope.account_id), readable_audiences(scope))
    result = []
    for row in rows:
        branches: dict[str, set[str]] = {}
        for path, type_id in row["paths"]:
            parts = path.split(SEPARATOR)
            for depth in range(1, len(parts) + 1):
                branches.setdefault(SEPARATOR.join(parts[:depth]), set()).add(type_id)
        result.append(
            {
                "id": row["id"],
                "name": row["name"],
                "read_only": row["read_only"],
                "taxonomy": _taxonomy_view(
                    row,
                    [
                        {"name": term, "used_by": sorted(branches[term])}
                        for term in sorted(branches)
                    ],
                    [{"name": tag} for tag in row["tags"]],
                ),
                "types": [
                    {
                        "id": item.id,
                        "name": item.name,
                        "card_count": item.card_count,
                        "fields": [{"label": field.label} for field in item.fields],
                    }
                    for item in TypeSet(row["types"])
                ],
            }
        )
    return {"bases": result}


def describe_base(session: StorageSession, scope: ScopeContext, base_id: str) -> dict[str, Any]:
    """The base with its types and the categories and tags its cards use most. This is what
    an assistant reads before it fills or filters cards."""
    action = Action.MANAGE if is_manager(scope) else Action.READ
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, action)
        # Selectors need the legacy vocabulary even for terms outside the counted preview.
        settings = base.get("taxonomy_jsonb") or {}
        branches, all_branches = storage.categories(base_id, limit=TERM_LIMIT)
        tags, all_tags = storage.tags(
            base_id, "", limit=MAX_TAGS if settings.get("tags_managed") else TERM_LIMIT
        )
        vocabulary = _taxonomy_view(base, branches, tags)
        branches = [
            {"name": row["name"], "cards": row["cards"]} for row in branches[:MAX_CATEGORIES]
        ]
        tags = tags[:MAX_TAGS]
        types = TypeSet(storage.types(base_id))
        kinds = open_kinds(storage, scope)
        system = storage.system_card(base_id) if base["kind"] == BaseKind.SYSTEM else None
    view = {
        **base_view(base, scope),
        "taxonomy": vocabulary,
        # A large catalogue has more than anyone reads: the rest is counted, not listed.
        "categories": sorted(branches, key=lambda row: row["name"].split(CATEGORY_SEPARATOR)),
        "more_categories": all_branches - len(branches),
        "tags": tags,
        "more_tags": all_tags - len(tags),
        "types": [item.view(manager=is_manager(scope)) for item in types],
        "relation_kinds": [kinds.view(kind) for kind in kinds.open()],
    }
    if base["kind"] == BaseKind.SYSTEM:
        view["system"] = {
            "standards": standard_views(),
            "manifest": system["standard_jsonb"]["manifest"] if system else None,
            "card_id": system["card_id"] if system else None,
            "published_at": system["published_at"] if system else None,
        }
    if is_manager(scope):
        view["field_kinds"] = [
            {
                "kind": name,
                "filter": bool(kind.filter),
                "sort": kind.sort,
                "column": kind.column,
                **{setting: setting in kind.defaults for setting in ("search", "meaning")},
                "filter_default": "filter" in kind.defaults,
                "sort_default": "sort" in kind.defaults,
            }
            for name, kind in KINDS.items()
        ]
    return view


def find_tags(
    session: StorageSession, scope: ScopeContext, base_id: str, text: str
) -> dict[str, Any]:
    """Tags of the base for someone who is typing one."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.READ)
        tags, total = storage.tags(base_id, " ".join(text.split()), limit=MAX_TAGS)
    return {"tags": tags, "more_tags": total - len(tags)}


def cards_about_workflow(
    session: StorageSession, scope: ScopeContext, workflow_id: str
) -> dict[str, Any]:
    """The cards that explain one workflow, from every base open to the caller."""
    require_permission(scope, READ_PERMISSION)
    account_id, audiences = str(scope.account_id), readable_audiences(scope)
    with session() as storage:
        order = storage.cards_about_workflow(account_id, audiences, workflow_id)
        rows = storage.published_cards(account_id, audiences, order) if order else {}
        types = TypeSet(storage.readable_types(account_id, audiences, None))
        order = [card_id for card_id in order if card_id in rows]
        shown = {
            card_id: (rows[card_id]["base_id"], rows[card_id]["audience"]) for card_id in order
        }
        record_reads(storage, scope, shown, "list")
    return {
        "workflow_id": workflow_id,
        "cards": [
            {
                "base_id": rows[card_id]["base_id"],
                "base_name": rows[card_id]["base_name"],
                **_list_item(rows[card_id]["base_id"], types, rows[card_id]),
            }
            for card_id in order
        ],
    }


def card_history(
    session: StorageSession, scope: ScopeContext, base_id: str, card_id: str
) -> dict[str, Any]:
    """The kept published revisions, newest first, with their text for comparison."""
    with session() as storage:
        _base, allowed = open_base(storage, scope, base_id, Action.WRITE_DRAFT)
        card = storage.card(base_id, card_id) if is_uuid(card_id) else None
        # What was withdrawn is shown to administrators, who may bring it back.
        if card is None or (card["published_revision"] is None and not is_manager(scope)):
            raise card_not_found()
        rows = storage.revisions(card_id)
        types = TypeSet(storage.types(base_id))
        kinds = open_kinds(storage, scope)
        files = SourceFiles(storage, scope, base_id, [row["content_jsonb"] for row in rows])
        record_read(storage, scope, allowed, [card_id], "history")
        source = updated_by(storage, card_id)
        revisions = [
            {
                "revision": row["revision"],
                "current": row["revision"] == card["published_revision"],
                "author": row["author"],
                "published_by": row["published_by"],
                "published_at": row["published_at"],
                "arrived_via": row["arrived_via"],
                "content": visible_content(storage, scope, types, kinds, files, row),
            }
            for row in rows
        ]
    return {
        "card_id": card_id,
        "card_key": card["card_key"],
        "published_revision": card["published_revision"],
        "owner_user_id": card["owner_user_id"],
        "updated_by": source,
        "revisions": revisions,
    }


def list_withdrawn(
    session: StorageSession, scope: ScopeContext, base_id: str
) -> list[dict[str, Any]]:
    """Unpublished cards, for the administrator who may restore or erase them."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.MANAGE)
        rows = storage.withdrawn(base_id)
    return [
        {
            "card_id": row["id"],
            "card_key": row["card_key"],
            "title": row["title"] or "",
            "revision": row["last_revision"],
        }
        for row in rows
    ]


__all__ = [
    "DEFAULT_PAGE",
    "MAX_PAGE",
    "card_history",
    "cards_about_workflow",
    "describe_base",
    "find_tags",
    "get_card",
    "list_records",
    "list_withdrawn",
    "summary",
    "today",
]
