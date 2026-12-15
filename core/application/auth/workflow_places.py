"""A workflow's places, and when a place role may change it (ADR 0076 section 8c).

A workflow belongs to the account; it is used by the projects it is linked to
(``project_workflows`` rows that are not deleted, disabled ones included). Those
projects are the workflow's places. A person limited to places may change a workflow
with a permission held only through a role of a place (``workflows.manage``,
``secrets.project.manage``) only when the workflow is linked to at least one project
and the person holds that permission in **every** project it is linked to: a change
then reaches nobody else. A workflow linked to no project, or to any project outside
the person's places, stays with the person's own role.

Links can change while a request runs. The check therefore runs under a shared
transaction advisory lock on the workflow (:func:`lock_workflow_places`); the trigger
``trg_project_workflows_places_lock`` takes the same lock exclusively whenever a link
becomes live, so a new place can only be added before the check or after the change
commits. The key is ``(hashtext(WORKFLOW_PLACES_LOCK), hashtext('<account>/<id>'))``:
workflow ids are unique per account only.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from typing import Any

#: The first key of the advisory lock; the second is ``hashtext('<account>/<workflow>')``.
WORKFLOW_PLACES_LOCK = "flow-steward:workflow-places"

#: The refusal when a workflow reaches places outside the person's.
WORKFLOW_SHARED_MESSAGE = (
    "This workflow is used outside your places; only someone whose role covers every "
    "project it is used in can change it"
)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _account_key(account_id: Any) -> str:
    """The account as PostgreSQL prints a uuid, so the key is the trigger's key."""
    text = _text(account_id)
    try:
        return str(uuid.UUID(text))
    except ValueError:
        return text


def _exact(value: Any) -> str:
    """An id exactly as given; one with surrounding blanks names nothing (``""``).

    The route acts on the id it was given: checking a trimmed one would check the
    places of another workflow.
    """
    text = str(value or "")
    return text if text == text.strip() else ""


def _first(row: Any) -> Any:
    if isinstance(row, Mapping):
        return next(iter(row.values()), None)
    if isinstance(row, (list, tuple)):
        return row[0] if row else None
    return row


def lock_workflow_places(cur: Any, account_id: str, workflow_id: str) -> None:
    """Hold the workflow's places lock until the transaction ends.

    The lock is taken shared: checks of the same workflow do not wait for each other,
    and the trigger, which takes it exclusively, waits for every one of them.
    """
    cur.execute(
        "SELECT pg_advisory_xact_lock_shared(hashtext(%s), hashtext(%s))",
        (WORKFLOW_PLACES_LOCK, f"{_account_key(account_id)}/{workflow_id}"),
    )


def workflow_place_ids(cur: Any, account_id: str, workflow_id: str) -> frozenset[str]:
    """The projects the workflow is linked to (links not deleted, disabled ones too)."""
    cur.execute(
        """SELECT DISTINCT pw.project_id::text AS project_id
             FROM public.project_workflows pw
            WHERE CAST(pw.account_id AS TEXT) = %s
              AND pw.workflow_id = %s
              AND pw.deleted_at IS NULL""",
        (_account_key(account_id), workflow_id),
    )
    return frozenset(_text(_first(row)) for row in cur.fetchall() or ()) - {""}


def workflow_within_places(
    cur: Any, account_id: str, workflow_id: str, allowed_project_ids: Iterable[str]
) -> bool:
    """Lock the workflow's places, then whether all of them are among ``allowed``.

    ``False`` for a workflow linked to no project. The lock is held until the
    caller's transaction ends.
    """
    allowed = frozenset(_text(item) for item in allowed_project_ids or ()) - {""}
    workflow = _exact(workflow_id)
    if not allowed or not _text(account_id) or not workflow:
        return False
    workflow_id = workflow
    lock_workflow_places(cur, account_id, workflow_id)
    places = workflow_place_ids(cur, account_id, workflow_id)
    return bool(places) and places <= allowed


def projects_holding(
    project_permissions: Mapping[str, Iterable[str]] | None,
    workflow_permissions: Mapping[str, Mapping[str, Iterable[str]]] | None,
    project_workflow_ids: Mapping[str, Iterable[str]] | None,
    workflow_id: str,
    permission: str,
) -> frozenset[str]:
    """The projects where a limited person holds ``permission`` for this workflow.

    The most specific grant decides in each project: the workflow's own grant, else
    the project's (which folds in the workspace and the whole account). In a project
    reached only through grants of other workflows, this workflow is out of reach.
    """
    from core.application.auth.project_scope_limit import place_permissions

    held: set[str] = set()
    for project_id in project_permissions or {}:
        keys = place_permissions(
            project_id,
            workflow_id,
            project_permissions or {},
            workflow_permissions,
            project_workflow_ids,
        )
        if keys is not None and permission in keys:
            held.add(str(project_id))
    return frozenset(held)


__all__ = [
    "WORKFLOW_PLACES_LOCK",
    "WORKFLOW_SHARED_MESSAGE",
    "lock_workflow_places",
    "projects_holding",
    "workflow_place_ids",
    "workflow_within_places",
]
