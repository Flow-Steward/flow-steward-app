"""Whether a workflow may use the bases its steps name, asked before it runs, and which
bases a new step can be offered. The run asks again at every access."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.application.knowledge_base.access import (
    MANAGE_PERMISSION,
    READ_PERMISSION,
    Audience,
    holds,
    readable_audiences,
    require_knowledge_principal,
)
from core.application.knowledge_base.schema import TypeSet
from core.application.knowledge_base.storage import KnowledgeStorage, Row
from core.application.management.errors import ServiceForbiddenError
from core.application.management.scope import ScopeContext
from core.application.workflows.workflow_knowledge_step import (
    READ_ACTIONS,
    SAVE_LINKS,
    UPDATE_ACTIONS,
)

NOT_ALLOWED = "workflow.step_knowledge_base_not_allowed"


def base_url(base_id: str) -> str:
    return f"/knowledge/{base_id}"


def allowed_actions(base: Row) -> tuple[str, ...]:
    """What workflows can do with the base now."""
    if base["status"] != "active":
        return ()
    return (
        *(READ_ACTIONS if base["workflow_read"] else ()),
        *(UPDATE_ACTIONS if base["workflow_update"] and not base["read_only"] else ()),
    )


def step_issues(
    storage: KnowledgeStorage, account_id: str, config: Mapping[str, Any], path: str
) -> list[dict[str, Any]]:
    """Why this step cannot run yet. A base is never named here: whoever sees the workflow
    may not be allowed to see the base."""

    def issue(code: str, message: str, **more: str) -> dict[str, Any]:
        return {
            "code": code,
            "message": message,
            "path": f"{path}.base_ids",
            "severity": "error",
            **more,
        }

    named = [str(item) for item in config.get("base_ids") or ()]
    if not named:
        return [issue("workflow.step_knowledge_base_missing", "Choose a knowledge base")]
    action = str(config.get("action") or "")
    use = "read" if action in READ_ACTIONS else "update"
    found = []
    for place, base_id in enumerate(named):
        base = storage.base(account_id, base_id)
        if base is None:
            found.append(
                issue("workflow.step_knowledge_base_missing", "This knowledge base does not exist")
            )
        elif action == SAVE_LINKS and place and allowed_actions(base):
            # The other card of a link is only looked up.
            continue
        elif action not in allowed_actions(base):
            message = (
                f"Workflows may not {use} this knowledge base. An administrator allows it in the "
                "browser, in the Knowledge base settings, under Use in workflows"
            )
            found.append(issue(NOT_ALLOWED, message, setup_url=base_url(base_id)))
    return found


def _reads_knowledge(scope: ScopeContext) -> bool:
    try:
        require_knowledge_principal(scope)
    except ServiceForbiddenError:
        return False
    return holds(scope, READ_PERMISSION)


def offered_bases(storage: KnowledgeStorage, scope: ScopeContext) -> list[dict[str, Any]]:
    """The bases a workflow step can use, for whoever builds the workflow. A caller who may
    not read knowledge learns of none."""
    if not _reads_knowledge(scope):
        return []
    rows = storage.bases(str(scope.account_id), readable_audiences(scope), archived=False)
    return [
        {
            "id": row["id"],
            "display_name": row["name"],
            "description": row["description"],
            "actions": list(actions),
            #: Only administrators see the runs that use it in full.
            "restricted_runs": row["audience"] != Audience.ALL_EMPLOYEES,
        }
        for row in rows
        if (actions := allowed_actions(row))
    ]


def describe_offered(storage: KnowledgeStorage, scope: ScopeContext, base_id: str) -> dict | None:
    """One of them with its types and fields, for the mapping of columns."""
    base = next((row for row in offered_bases(storage, scope) if row["id"] == base_id), None)
    if base is None:
        return None
    return {
        **base,
        "types": [
            item.view(manager=holds(scope, MANAGE_PERMISSION))
            for item in TypeSet(storage.types(base_id))
        ],
        "setup_url": base_url(base_id),
    }


__all__ = ["NOT_ALLOWED", "allowed_actions", "describe_offered", "offered_bases", "step_issues"]
