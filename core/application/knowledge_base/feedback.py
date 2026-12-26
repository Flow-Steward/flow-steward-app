"""What readers tell administrators: errors in cards and questions without an answer."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from core.application.knowledge_base.access import (
    MANAGE_PERMISSION,
    READ_PERMISSION,
    Action,
    holds,
    readable_audiences,
    require_permission,
)
from core.application.knowledge_base.bases import actor_of, open_base
from core.application.knowledge_base.computed_relations import computed_sets
from core.application.knowledge_base.drafts import review_queue
from core.application.knowledge_base.models import (
    LANGUAGES,
    FieldError,
    is_uuid,
    validation_failed,
)
from core.application.knowledge_base.publication import card_not_found
from core.application.knowledge_base.relation_kinds import open_kinds
from core.application.knowledge_base.semantic import SemanticIndex, SemanticState
from core.application.knowledge_base.storage import StorageSession
from core.application.management.scope import ScopeContext

MAX_REPORT = 2000
#: The same period after which retention deletes them.
UNANSWERED_DAYS = 30
#: So many failures in a row mean the provider does not work, not that it is busy.
_STOPPED_AFTER = 3


def report_card(
    session: StorageSession, scope: ScopeContext, base_id: str, card_id: str, message: str
) -> dict[str, Any]:
    text = str(message or "").strip()
    if not 1 <= len(text) <= MAX_REPORT:
        raise validation_failed(
            [FieldError("message", "required", "Say what is wrong in this card")],
            code="knowledge_report_invalid",
        )
    with session() as storage:
        open_base(storage, scope, base_id, Action.READ)
        card = storage.card(base_id, card_id) if is_uuid(card_id) else None
        if card is None or card["published_revision"] is None:
            raise card_not_found()
        storage.insert_report(card_id, int(card["published_revision"]), text, actor_of(scope)[1])
    return {"card_id": card_id, "status": "reported"}


def resolve_reports(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    card_id: str,
    report_ids: Sequence[str],
) -> dict[str, Any]:
    """Close the reports the person read. One that came since stays open."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.MANAGE)
        if not is_uuid(card_id) or storage.card(base_id, card_id) is None:
            raise card_not_found()
        resolved = storage.resolve_reports(
            card_id, [item for item in report_ids if is_uuid(item)], actor_of(scope)[1]
        )
    return {"card_id": card_id, "resolved": resolved}


def review(session: StorageSession, scope: ScopeContext) -> dict[str, Any]:
    """Everything that waits for an administrator."""
    drafts = review_queue(session, scope)
    with session() as storage:
        reports = storage.open_reports(str(scope.account_id))
        counted = computed_sets(storage, scope, open_kinds(storage, scope), status="waiting")
    return {"drafts": drafts, "reports": reports, "computed_links": counted}


def queue_counts(session: StorageSession, scope: ScopeContext) -> dict[str, int]:
    """The two actionable queues, without draft content or the text of questions."""
    require_permission(scope, MANAGE_PERMISSION)
    with session() as storage:
        return storage.queue_counts(
            str(scope.account_id),
            actor_of(scope)[1],
            readable_audiences(scope),
            days=UNANSWERED_DAYS,
        )


def unanswered(
    session: StorageSession,
    scope: ScopeContext,
    *,
    page: int = 1,
    per_page: int = 20,
    search: str = "",
    frequency: str = "",
) -> dict[str, Any]:
    require_permission(scope, MANAGE_PERMISSION)
    with session() as storage:
        questions, total = storage.unanswered(
            str(scope.account_id),
            days=UNANSWERED_DAYS,
            page=page,
            per_page=per_page,
            search=search.strip(),
            frequency=frequency,
        )
    return {"questions": questions, "total": total, "page": page, "per_page": per_page}


def forget_unanswered(
    session: StorageSession, scope: ScopeContext, question_id: str
) -> dict[str, Any]:
    dismiss_questions(session, scope, [question_id])
    return {"id": question_id, "status": "forgotten"}


def dismiss_questions(
    session: StorageSession, scope: ScopeContext, question_ids: Sequence[str]
) -> dict[str, int]:
    require_permission(scope, MANAGE_PERMISSION)
    with session() as storage:
        return {"dismissed": storage.forget_unanswered(str(scope.account_id), question_ids)}


def search_state(
    session: StorageSession, scope: ScopeContext, semantic: SemanticIndex
) -> dict[str, Any]:
    """Whether search by meaning works, for the notice above the bases."""
    require_permission(scope, READ_PERMISSION)
    account_id = str(scope.account_id)
    state = semantic.state(account_id)
    with session() as storage:
        index = storage.index_state(account_id, readable_audiences(scope), None)
    waiting = int(index["waiting"])
    if state is SemanticState.ON and waiting and int(index["attempts"]) >= _STOPPED_AFTER:
        state = SemanticState.UNAVAILABLE
    return {
        "state": state.value,
        "waiting": waiting,
        "languages": sorted(LANGUAGES),
        "can_manage": holds(scope, MANAGE_PERMISSION),
    }


__all__ = [
    "UNANSWERED_DAYS",
    "dismiss_questions",
    "forget_unanswered",
    "queue_counts",
    "report_card",
    "resolve_reports",
    "review",
    "search_state",
    "unanswered",
]
