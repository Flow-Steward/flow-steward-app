"""What an administrator allows workflows to do with a base (ADR 0086 §3): read it, keep it
up to date, both or nothing, and whether only they change its cards. It applies to every
workflow of the account and selects the base in none: a workflow names its bases in its own
steps."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.application.knowledge_base.access import Action, require_browser
from core.application.knowledge_base.bases import (
    actor_of,
    base_view,
    change_settings,
    open_base,
)
from core.application.knowledge_base.drafts import empty_draft
from core.application.knowledge_base.models import FieldError, validation_failed
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.sync import corrected_by_person
from core.application.management.scope import ScopeContext
from core.application.workflows.workflow_knowledge_step import READ_ACTIONS


def _using(storage: KnowledgeStorage, base: Row) -> list[dict[str, Any]]:
    """The workflows with a step that names this base, and what they do with it."""
    found: dict[str, dict[str, Any]] = {}
    for row in storage.workflow_uses(str(base["account_id"]), str(base["id"])):
        use = found.setdefault(
            row["workflow_id"],
            {
                "workflow_id": row["workflow_id"],
                "name": row["name"],
                "reads": False,
                "updates": False,
            },
        )
        use["reads" if row["action"] in READ_ACTIONS else "updates"] = True
    return sorted(found.values(), key=lambda item: (item["name"].lower(), item["workflow_id"]))


def workflow_access(session: StorageSession, scope: ScopeContext, base_id: str) -> dict[str, Any]:
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.MANAGE)
        return {
            "read": base["workflow_read"],
            "update": base["workflow_update"],
            "only": base["workflow_only"],
            "workflows": _using(storage, base),
            # What closing the base to people would bring back, and what would stay as it is.
            "cards_of_people": dict(storage.cards_of_people(base_id)),
        }


def _trust_the_source(storage: KnowledgeStorage, base_id: str) -> None:
    """From now on the source is right. What people changed before is written again by the next
    run that reads the record, also when nothing changed there."""
    for draft in storage.sync_drafts(base_id):
        if corrected_by_person(storage, draft):
            storage.update_draft(str(draft["id"]), {"status": "discarded"})
            empty_draft(storage, str(draft["id"]), draft["sync_jsonb"])
    storage.read_again(base_id)


def set_workflow_access(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base_id: str,
    *,
    read: bool,
    update: bool,
    only: bool | None = None,
) -> dict[str, Any]:
    """Takes effect at the next access of any run, also of one that is waiting. With ``only``
    people cannot change the cards any more; without a value it stays as it is."""
    # An assistant never opens a base to workflows, with any access it was given.
    require_browser(scope, "knowledge_workflow_access_browser_only")
    # Updating is a change of the cards: no one allows it for a publisher's base.
    action = Action.CHANGE_CONTENT if update else Action.MANAGE
    base, _allowed = open_base(storage, scope, base_id, action, lock=True)
    only = base["workflow_only"] if only is None else only
    if only and not update:
        message = "Nobody could change the cards. Allow workflows to update them as well"
        raise validation_failed(
            [FieldError("only", "invalid", message)], code="knowledge_base_invalid"
        )
    before = {name: base[f"workflow_{name}"] for name in ("read", "update", "only")}
    after = {"read": read, "update": update, "only": only}
    if before != after:
        actor = actor_of(scope)
        values = {f"workflow_{name}": value for name, value in after.items()}
        storage.update_base(base_id, {**values, "updated_by": actor[1]})
        if only and not before["only"]:
            _trust_the_source(storage, base_id)
        storage.audit(
            account_id=str(scope.account_id),
            command="base.workflow_access",
            actor=actor,
            target={"base_id": base_id},
            payload={**after, **{f"previous_{name}": was for name, was in before.items()}},
        )
    return {**after, "workflows": _using(storage, base)}


def change_workflow_access(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    *,
    read: bool,
    update: bool,
    only: bool | None = None,
) -> dict[str, Any]:
    """The same on its own, without the other settings of the base."""
    with session() as storage:
        return set_workflow_access(storage, scope, base_id, read=read, update=update, only=only)


def save_settings(
    session: StorageSession, scope: ScopeContext, base_id: str, raw: Mapping[str, Any]
) -> dict[str, Any]:
    """The settings of a base with ``workflow_access`` among them: all of them or none."""
    with session() as storage:
        change_settings(storage, scope, base_id, raw)
        if "workflow_access" in raw:
            set_workflow_access(storage, scope, base_id, **_parse(raw["workflow_access"]))
        updated = storage.base(str(scope.account_id), base_id)
    assert updated is not None
    return base_view(updated, scope)


def _parse(raw: object) -> dict[str, bool]:
    names = {"read", "update", "only"}
    if (
        not isinstance(raw, dict)
        or not {"read", "update"} <= set(raw) <= names
        or not all(isinstance(value, bool) for value in raw.values())
    ):
        message = "Say true or false for read, update and only"
        raise validation_failed(
            [FieldError("workflow_access", "invalid", message)], code="knowledge_base_invalid"
        )
    return raw


__all__ = [
    "change_workflow_access",
    "save_settings",
    "set_workflow_access",
    "workflow_access",
]
