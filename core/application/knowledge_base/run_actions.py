"""The actions of the workflow step: the commands people and assistants use, run for a
workflow (ADR 0086 §12). The same rules, results and errors as in the interface and MCP."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import open_base
from core.application.knowledge_base.computed_relations import save_links
from core.application.knowledge_base.draft_saving import MAX_CARDS_PER_DRAFT, save_draft
from core.application.knowledge_base.models import FieldError, validation_failed
from core.application.knowledge_base.publication import publish
from core.application.knowledge_base.queries import MAX_PAGE, get_card, list_records
from core.application.knowledge_base.run_access import RunScope
from core.application.knowledge_base.search import DEFAULT_RESULTS, QueryEmbedder, search
from core.application.knowledge_base.storage import KnowledgeStorage, StorageSession
from core.application.knowledge_base.sync import compare, held_draft, save_changes
from core.application.workflows.workflow_knowledge_step import (
    ACTIONS,
    COMPARE,
    GET,
    LIST,
    MAX_LISTED,
    SAVE_DRAFT,
    SAVE_LINKS,
    SEARCH,
)


class _Undo(Exception):
    """Ends the transaction of a Test Run, so that nothing it wrote remains."""


@contextmanager
def _without_writing(session: StorageSession) -> Iterator[StorageSession]:
    """One transaction for every session opened inside it, undone at the end."""
    try:
        with session() as storage:

            @contextmanager
            def shared() -> Iterator[KnowledgeStorage]:
                yield storage

            yield shared
            raise _Undo
    except _Undo:
        pass


def _invalid(path: str, code: str, message: str) -> Exception:
    return validation_failed([FieldError(path, code, message)], code="knowledge_step_invalid")


def _counts(cards: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    changes = [card["change"] for card in cards]
    counts = {name: changes.count(name) for name in ("new", "changed", "unchanged")}
    gone = changes.count("unpublished")
    return {**counts, "unpublished": gone} if gone else counts


def _read_card(
    session: StorageSession, scope: RunScope, base_id: str, request: Mapping[str, Any]
) -> dict[str, Any]:
    card_id, key = str(request.get("card_id") or ""), str(request.get("card_key") or "")
    if bool(card_id) == bool(key):
        raise _invalid("card_id", "required", "Name one card, by card_id or by card_key")
    if key:
        with session() as storage:
            open_base(storage, scope, base_id, Action.READ)
            found = storage.cards_by_key(base_id, {key}).get(key)
        # An unknown key answers like an unknown card.
        card_id = str(found["id"]) if found else ""
    return get_card(session, scope, base_id, card_id, how="workflow")


def _list(
    session: StorageSession, scope: RunScope, base_id: str, request: Mapping[str, Any]
) -> dict[str, Any]:
    """Every matching card up to ``limit``. ``complete`` says whether that was all."""
    limit = max(1, min(int(request.get("limit") or MAX_PAGE), MAX_LISTED))
    cards: list[dict[str, Any]] = []
    cursor, page = None, {}
    while len(cards) < limit:
        page = list_records(
            session,
            scope,
            base_id,
            filters=request.get("filters"),
            sort=str(request.get("sort") or ""),
            cursor=cursor,
            limit=min(MAX_PAGE, limit - len(cards)),
            how="workflow",
        )
        cards += page["cards"]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    return {
        "base_id": base_id,
        "base_name": page["base_name"],
        "total": page["total"],
        "complete": cursor is None,
        "cards": cards,
    }


def _mark_filled(session: StorageSession, base_id: str) -> None:
    with session() as storage:
        storage.mark_filled(base_id)


def _save(
    session: StorageSession,
    scope: RunScope,
    base_id: str,
    request: Mapping[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    if "comparison" in request:
        saved = save_changes(
            session,
            scope,
            base_id,
            request["comparison"],
            request["items"],
            completes=request.get("completes"),
            skipped=request.get("skipped") or (),
            moved=request.get("moved"),
        )
        if saved["status"] not in {"late", "conflict"}:
            _mark_filled(session, base_id)
        return saved
    cards = request.get("cards")
    if not isinstance(cards, list) or not cards:
        raise _invalid("cards", "required", "The step got no cards to save")
    if not all(isinstance(card, Mapping) for card in cards):
        raise _invalid("cards", "invalid", "Every card is an object")
    draft = save_draft(
        session,
        scope,
        base_id,
        cards,
        idempotency_key=idempotency_key,
        most=MAX_CARDS_PER_DRAFT,
    )
    _mark_filled(session, base_id)
    return {
        "draft_id": draft.draft_id,
        "base_id": base_id,
        "revision": draft.revision,
        "status": draft.status,
        "counts": _counts(draft.cards),
        "cards": list(draft.cards),
    }


def _publish(
    session: StorageSession, scope: RunScope, base_id: str, request: Mapping[str, Any]
) -> dict[str, Any]:
    draft = request.get("draft")
    if isinstance(draft, Mapping) and draft.get("status") in {"nothing", "late", "conflict"}:
        return {
            "status": draft["status"],
            "base_id": base_id,
            "counts": dict(draft.get("counts") or {}),
            "cards": [],
        }
    if not isinstance(draft, Mapping) or not draft.get("draft_id") or not draft.get("revision"):
        raise _invalid("draft", "required", "Give the result of Save Draft")
    if str(draft.get("base_id") or base_id) != base_id:
        raise _invalid("draft", "invalid", "This draft belongs to another knowledge base")
    test = scope.run.test_run and draft.get("test_run")
    if draft.get("status") == "held" and (
        test or held_draft(session, base_id, str(draft["draft_id"]))
    ):
        # Too many records are gone at once. The draft is under Company knowledge.
        return {
            "status": "held",
            "draft_id": draft["draft_id"],
            "base_id": base_id,
            "counts": dict(draft.get("counts") or {}),
            "cards": [],
        }
    if test:
        # The draft of a Test Run was never written; what it would change is known.
        with session() as storage:
            open_base(storage, scope, base_id, Action.PUBLISH)
        cards = [dict(card) for card in draft.get("cards") or ()]
        counts = draft["counts"] if draft.get("status") else _counts(cards)
        return {"status": "published", "base_id": base_id, "counts": counts, "cards": cards}
    done = publish(session, scope, base_id, str(draft["draft_id"]), int(draft["revision"]))
    return {
        "status": "published",
        "draft_id": done.draft_id,
        "base_id": base_id,
        "snapshot": done.snapshot_seq,
        "counts": _counts(done.cards),
        "cards": list(done.cards),
    }


def run_action(
    session: StorageSession,
    scope: RunScope,
    action: str,
    request: Mapping[str, Any],
    *,
    embed: QueryEmbedder,
    idempotency_key: str,
) -> dict[str, Any]:
    """Do ``action`` with the bases of ``scope`` and return what the next steps get.

    The answer to an update has IDs, counts and what happened to the sent rows, never the
    text of a published card: a base may be open for updates and closed for reading."""
    if action not in ACTIONS:
        raise _invalid("action", "invalid", f"Choose one of: {', '.join(ACTIONS)}")
    bases = sorted(scope.base_ids)
    if not bases or (action not in {SEARCH, SAVE_LINKS} and len(bases) != 1):
        message = "Choose a knowledge base" if not bases else "Choose exactly one knowledge base"
        raise _invalid("base_ids", "required", message)
    if action == SEARCH:
        found = search(
            session,
            scope,
            str(request.get("query") or ""),
            embed=embed,
            base_ids=bases,
            filters=request.get("filters"),
            limit=int(request.get("limit") or DEFAULT_RESULTS),
            how="workflow",
        )
        # The columns are how the page shows a result; the values are in fields.
        results = [{k: v for k, v in hit.items() if k != "columns"} for hit in found["results"]]
        return {**found, "results": results}
    if action == GET:
        return _read_card(session, scope, bases[0], request)
    if action == LIST:
        return _list(session, scope, bases[0], request)
    if action == COMPARE:
        return compare(session, scope, bases[0], request)
    writes: dict[str, Callable[[StorageSession], dict[str, Any]]] = {
        SAVE_DRAFT: lambda opened: _save(opened, scope, bases[0], request, idempotency_key),
        # The order says which base has the first card of every link.
        SAVE_LINKS: lambda opened: save_links(opened, scope, request["bases"], request),
    }
    write = writes.get(action, lambda opened: _publish(opened, scope, bases[0], request))
    if not scope.run.test_run:
        return write(session)
    result: dict[str, Any] = {}
    with _without_writing(session) as opened:
        result = write(opened)
    return {**result, "test_run": True}


__all__ = ["run_action"]
