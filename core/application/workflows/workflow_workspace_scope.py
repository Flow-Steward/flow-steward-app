"""Which workspace a workflow of the catalog belongs to, for the lists of one workspace.

A workflow belongs to the workspaces of the projects that list it. A workflow no
project lists is shared by the company and belongs to every workspace. Narrowing a
list to a workspace only hides rows; what a person may read is decided elsewhere.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


def workflow_workspaces(db: Any, account_id: str | None) -> dict[str, frozenset[str]] | None:
    """``{workflow id: workspace ids}`` of the account's project links.

    ``None`` when the store cannot tell (no such read): then nothing is narrowed
    and no row is marked.
    """
    reader = getattr(db, "list_workflow_workspace_links", None)
    if not callable(reader):
        return None
    placement: dict[str, set[str]] = {}
    for row in reader(account_id=account_id) or []:
        workflow_id = str(row.get("workflow_id") or "").strip()
        workspace_id = str(row.get("workspace_id") or "").strip()
        if workflow_id and workspace_id:
            placement.setdefault(workflow_id, set()).add(workspace_id)
    return {workflow_id: frozenset(ids) for workflow_id, ids in placement.items()}


def scope_rows_to_workspace(
    rows: Iterable[Mapping[str, Any]],
    placement: Mapping[str, frozenset[str]] | None,
    workspace_id: str | None,
) -> list[dict[str, Any]]:
    """Mark each row ``shared`` (listed by no project) and keep, for a workspace,
    the workflows its projects list and the shared ones."""
    selected = str(workspace_id or "").strip()
    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if placement is None:
            result.append(item)
            continue
        workspaces = placement.get(str(item.get("workflow_id") or "").strip(), frozenset())
        item["shared"] = not workspaces
        if selected and workspaces and selected not in workspaces:
            continue
        result.append(item)
    return result
