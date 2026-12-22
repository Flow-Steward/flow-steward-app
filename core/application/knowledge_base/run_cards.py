"""Which cards a run used (ADR 0086 §12): IDs and revisions, never text. With a wrong card
in hand, an administrator finds the runs that read it; and a run that read knowledge is
kept out of the agents' memory."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import is_manager, open_base
from core.application.knowledge_base.models import is_uuid
from core.application.knowledge_base.publication import card_not_found
from core.application.knowledge_base.run_access import WorkflowRun
from core.application.knowledge_base.storage import StorageSession
from core.application.management.scope import ScopeContext
from core.application.workflows.workflow_knowledge_step import (
    COMPARE,
    GET,
    READ_ACTIONS,
    SAVE_DRAFT,
    SAVE_LINKS,
    SEARCH,
)

#: The most recent runs shown for a card.
SHOWN = 50


def _used(action: str, base_id: str, result: Mapping[str, Any]) -> list[tuple[str, str, int]]:
    """(base, card, revision) of every card in the result; a draft has no revision yet."""
    if action == SEARCH:
        cards: Sequence[Mapping[str, Any]] = result["results"]
    elif action == GET:
        cards = [result]
    elif action in {COMPARE, SAVE_DRAFT, SAVE_LINKS}:
        cards = ()
    else:
        cards = result["cards"]
    return [
        (str(card.get("base_id") or base_id), str(card["card_id"]), int(card["revision"]))
        for card in cards
        if card.get("revision")
    ]


def record_run_cards(
    session: StorageSession,
    run: WorkflowRun,
    step_id: str,
    action: str,
    base_id: str,
    result: Mapping[str, Any],
) -> None:
    used = _used(action, base_id, result)
    if result.get("test_run") or not used:
        return
    with session() as storage:
        storage.add_run_cards(run.job_id, run.account_id, step_id, action, used)
        if action in READ_ACTIONS:
            storage.mark_reading_run(run.job_id)


def runs_of_card(
    session: StorageSession, scope: ScopeContext, base_id: str, card_id: str
) -> dict[str, Any]:
    """The runs that read or published this card, newest first."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.MANAGE)
        if not (is_manager(scope) and is_uuid(card_id) and storage.card(base_id, card_id)):
            raise card_not_found()
        rows = storage.runs_of_card(card_id, SHOWN + 1)
    return {"runs": rows[:SHOWN], "more": len(rows) > SHOWN}


__all__ = ["record_run_cards", "runs_of_card"]
