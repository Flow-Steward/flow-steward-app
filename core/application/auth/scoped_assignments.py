"""Scoped role limits of a person (ADR 0076 section 8a, ADR 0082).

A row in ``scoped_role_users`` marks a person whose access is limited to the places
their scoped ``user_roles`` rows name. A place is a workspace, a project or a
workflow of a project:

* a workspace grant (``workspace_id``, no project) covers every live project of the
  workspace and all their workflows, including projects created later: the projects
  are read on every request;
* a project grant (``project_id``) covers one project and all its workflows;
* a workflow grant (``project_id`` + ``workflow_id``) makes the project reachable but
  only those workflows inside it, unless a project or workspace grant also covers the
  project.

The effective role in a place is the role of the most specific grant covering it
(workflow, then project, then workspace), and the global role stays the ceiling.
Every other workspace, project and workflow is out of reach. A person without a
limit row keeps the access of the global role.

The limit row is durable on purpose: deleting the last granted place removes its
``user_roles`` rows by cascade, but never turns a limited person into an
unrestricted one. Limits keep applying after a feature entitlement ends. A limit
applies only in the account it was set in.

Only the system roles in :data:`SCOPED_ROLE_KEYS` and the account's own place roles
are read here (ADR 0076 section 8c). A place role is a named set of place-level
permissions that belongs to one account (``roles.account_id``); a grant of another
account's place role is never read.

The limit row may also name a role for the whole account (``account_role_id``): it
covers every live workspace of the account, those created later included, below any
grant on a workspace, project or workflow.

A grant whose place role holds no permission at all takes its place out of reach
(ADR 0076 section 8c, 2026-12-16): the nearest grant still decides, so such a grant
on a workspace or project hides it unless a more specific grant inside gives access,
and on a workflow it hides that workflow. A project still covered from above that
has a workflow taken out is reached through its other live workflows only (read on
every request, so a workflow linked later is covered), as a project reached through
workflow grants is.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

#: System roles a scoped grant may carry.
SCOPED_ROLE_KEYS: frozenset[str] = frozenset({"operator", "viewer"})

#: The entitlement under which a place role may reach above the person's own role in
#: its places (ADR 0076 section 8c). Without it a place role is capped by that role.
PLACE_ROLES_FEATURE = "scoped_roles"

#: The role a person holds in a place they reach only because a grant names
#: something inside it: a project reached only through workflow grants, or a
#: workspace reached only through project or workflow grants. It shows the place;
#: it never acts on it.
CONTAINER_ROLE = "viewer"


@dataclass(frozen=True)
class ScopeLimit:
    """The places a limited person may reach, with the scoped roles of each grant.

    ``project_workspaces`` names the workspace of every reachable project, the
    projects of granted workspaces included, as they are when the limit is read.
    """

    project_roles: Mapping[str, frozenset[str]] = field(default_factory=dict)
    workspace_roles: Mapping[str, frozenset[str]] = field(default_factory=dict)
    #: ``{project id: {workflow id: roles}}`` of workflow grants.
    workflow_roles: Mapping[str, Mapping[str, frozenset[str]]] = field(default_factory=dict)
    project_workspaces: Mapping[str, str] = field(default_factory=dict)
    #: The role of the whole account, already folded into ``workspace_roles`` of every
    #: workspace without a grant of its own; empty when the limit names none.
    account_roles: frozenset[str] = frozenset()
    #: ``{place role key: permission keys}`` of the account's place roles the grants
    #: name. A key not listed here is a system role.
    place_role_permissions: Mapping[str, frozenset[str]] = field(default_factory=dict)
    #: Projects a grant without any permission takes out of reach, whatever covers them
    #: from above; reached only through their own workflow grants, if any.
    excluded_project_ids: frozenset[str] = frozenset()

    @property
    def project_ids(self) -> frozenset[str]:
        """Every reachable project: granted, in a granted workspace, or holding a granted workflow."""
        return (
            (frozenset(self.project_roles) - self.excluded_project_ids)
            | frozenset(project_id for project_id, flows in self.workflow_roles.items() if flows)
            | frozenset(
                project_id
                for project_id, workspace_id in self.project_workspaces.items()
                if workspace_id in self.workspace_roles
                and project_id not in self.excluded_project_ids
            )
        )

    @property
    def workspace_ids(self) -> frozenset[str]:
        """Every visible workspace: granted, or holding a reachable project."""
        reachable = self.project_ids
        return frozenset(self.workspace_roles) | frozenset(
            workspace_id
            for project_id, workspace_id in self.project_workspaces.items()
            if project_id in reachable and workspace_id
        )

    def project_level_roles(self, project_id: str) -> frozenset[str] | None:
        """The roles of the most specific grant that covers the whole project.

        A project grant wins over a workspace grant; ``None`` when neither covers it
        (the project is out of reach, or reached only through workflow grants).
        """
        if project_id in self.excluded_project_ids:
            return None
        if project_id in self.project_roles:
            return self.project_roles[project_id]
        workspace_id = self.project_workspaces.get(project_id)
        if workspace_id and workspace_id in self.workspace_roles:
            return self.workspace_roles[workspace_id]
        return None

    def workflow_only_projects(self) -> dict[str, frozenset[str]]:
        """``{project id: workflow ids}`` of projects reached only through workflow grants.

        In such a project only the listed workflows (and their runs) are reachable.
        """
        return {
            project_id: frozenset(workflows)
            for project_id, workflows in self.workflow_roles.items()
            if workflows and self.project_level_roles(project_id) is None
        }

    def workflow_level_roles(self, project_id: str, workflow_id: str) -> frozenset[str] | None:
        """The roles in one workflow of a project: workflow grant, then project, then workspace.

        ``None`` when the workflow is out of reach.
        """
        granted = (self.workflow_roles.get(project_id) or {}).get(workflow_id)
        if granted is not None:
            return granted
        return self.project_level_roles(project_id)


def _rows(cur: Any) -> list[dict[str, Any]]:
    rows = cur.fetchall() or []
    names = [column[0] for column in (cur.description or [])]
    return [
        dict(row) if isinstance(row, Mapping) else dict(zip(names, row, strict=False))
        for row in rows
    ]


def _text(value: Any) -> str:
    return str(value or "").strip()


def _freeze(roles: Mapping[str, set[str]]) -> dict[str, frozenset[str]]:
    return {key: frozenset(values) for key, values in roles.items()}


_GRANTS_SQL = """SELECT ur.user_id::text AS user_id,
                      ur.workspace_id::text AS workspace_id,
                      ur.project_id::text AS project_id,
                      COALESCE(ur.workflow_id, '') AS workflow_id,
                      p.workspace_id::text AS project_workspace_id,
                      r.key AS role_key
                 FROM public.user_roles ur
                 JOIN public.roles r ON r.id = ur.role_id
                 LEFT JOIN public.projects p ON p.id = ur.project_id
                 LEFT JOIN public.workspaces w ON w.id = ur.workspace_id
                 LEFT JOIN public.registry_workflows rw
                   ON rw.account_id = ur.workflow_account_id AND rw.workflow_id = ur.workflow_id
                WHERE ur.user_id = ANY(%s::uuid[])
                  AND (r.key = ANY(%s::text[]) OR r.account_id = %s::uuid)
                  AND (
                        (ur.project_id IS NOT NULL
                         AND p.account_id = %s::uuid
                         AND p.deleted_at IS NULL
                         AND (ur.workflow_id IS NULL
                              OR (rw.workflow_id IS NOT NULL AND rw.deleted_at IS NULL
                                  AND EXISTS (
                                        SELECT 1 FROM public.project_workflows pw
                                         WHERE pw.project_id = ur.project_id
                                           AND pw.workflow_id = ur.workflow_id
                                           AND pw.account_id = ur.workflow_account_id
                                           AND pw.account_id = p.account_id
                                           AND pw.deleted_at IS NULL))))
                     OR (ur.project_id IS NULL
                         AND ur.workspace_id IS NOT NULL
                         AND w.account_id = %s::uuid
                         AND w.deleted_at IS NULL)
                  )"""


class _Builder:
    def __init__(self) -> None:
        self.workspace_roles: dict[str, set[str]] = {}
        self.project_roles: dict[str, set[str]] = {}
        self.workflow_roles: dict[str, dict[str, set[str]]] = {}
        self.project_workspaces: dict[str, str] = {}
        self.account_roles: set[str] = set()

    def fold_account_role(self, workspace_ids: list[str]) -> None:
        """The whole-account role covers every workspace without a grant of its own."""
        if not self.account_roles:
            return
        for workspace_id in workspace_ids:
            self.workspace_roles.setdefault(workspace_id, set(self.account_roles))

    def role_keys(self) -> set[str]:
        keys = set(self.account_roles)
        for roles in (*self.workspace_roles.values(), *self.project_roles.values()):
            keys |= roles
        for flows in self.workflow_roles.values():
            for roles in flows.values():
                keys |= roles
        return keys

    def add(self, row: Mapping[str, Any]) -> None:
        role_key = _text(row.get("role_key"))
        project_id = _text(row.get("project_id"))
        workflow_id = _text(row.get("workflow_id"))
        workspace_id = _text(row.get("workspace_id"))
        if not role_key:
            return
        if project_id:
            self.project_workspaces[project_id] = _text(row.get("project_workspace_id"))
            if workflow_id:
                self.workflow_roles.setdefault(project_id, {}).setdefault(workflow_id, set()).add(
                    role_key
                )
            else:
                self.project_roles.setdefault(project_id, set()).add(role_key)
        elif workspace_id:
            self.workspace_roles.setdefault(workspace_id, set()).add(role_key)

    def build(
        self,
        workspace_projects: Mapping[str, Mapping[str, str]],
        place_roles: Mapping[str, frozenset[str]],
        project_workflows: Mapping[str, Iterable[str]] | None = None,
    ) -> ScopeLimit:
        """The limit; grants without any permission take their places out of reach."""

        def no_access(roles: Iterable[str]) -> bool:
            return grants_no_access(roles, place_roles)

        workspace_roles = {
            workspace_id: roles
            for workspace_id, roles in self.workspace_roles.items()
            if not no_access(roles)
        }
        project_workspaces = dict(self.project_workspaces)
        for workspace_id in workspace_roles:
            project_workspaces.update(workspace_projects.get(workspace_id) or {})
        project_roles = {
            project_id: roles
            for project_id, roles in self.project_roles.items()
            if not no_access(roles)
        }
        excluded = {
            project_id for project_id, roles in self.project_roles.items() if no_access(roles)
        }
        account_roles = frozenset() if no_access(self.account_roles) else self.account_roles
        draft = ScopeLimit(
            project_roles=_freeze(project_roles),
            workspace_roles=_freeze(workspace_roles),
            project_workspaces=project_workspaces,
            excluded_project_ids=frozenset(excluded),
        )
        workflow_roles: dict[str, dict[str, set[str]]] = {}
        for project_id, flows in self.workflow_roles.items():
            kept = {
                workflow_id: set(roles)
                for workflow_id, roles in flows.items()
                if not no_access(roles)
            }
            taken_out = [workflow_id for workflow_id, roles in flows.items() if no_access(roles)]
            covering = draft.project_level_roles(project_id)
            if taken_out and covering is not None:
                # Covered from above with some workflows taken out: every other live
                # workflow keeps the covering role, and the project is reached
                # through them only.
                for workflow_id in (project_workflows or {}).get(project_id) or ():
                    if workflow_id not in flows:
                        kept[workflow_id] = set(covering)
                excluded.add(project_id)
            if kept:
                workflow_roles[project_id] = kept
        return ScopeLimit(
            project_roles=_freeze(project_roles),
            workspace_roles=_freeze(workspace_roles),
            workflow_roles={pid: _freeze(flows) for pid, flows in workflow_roles.items()},
            project_workspaces=project_workspaces,
            account_roles=frozenset(account_roles),
            place_role_permissions={
                key: place_roles[key] for key in sorted(self.role_keys()) if key in place_roles
            },
            excluded_project_ids=frozenset(excluded),
        )


def grants_no_access(roles: Iterable[str], place_roles: Mapping[str, Iterable[str]]) -> bool:
    """Whether a place's grant gives nothing: every role is a place role without permissions.

    ``place_roles`` maps the account's place roles the grants name to their keys; a
    key not listed is a system role, which always holds permissions.
    """
    keys = [str(key) for key in roles or ()]
    return bool(keys) and all(
        key in place_roles and not frozenset(place_roles[key]) for key in keys
    )


#: The whole-account role of each limited person: a system role or the account's own
#: place role (``%s``: the people, the system role keys, the account twice).
_ACCOUNT_ROLE_SQL = """SELECT s.user_id::text AS user_id, r.key AS role_key
                         FROM public.scoped_role_users s
                         JOIN public.roles r ON r.id = s.account_role_id
                        WHERE s.user_id::text = ANY(%s::text[])
                          AND (r.key = ANY(%s::text[]) OR CAST(r.account_id AS TEXT) = %s)
                          AND CAST(s.account_id AS TEXT) = %s"""

#: The permission keys of the account's place roles (``%s``: the account, the keys).
_PLACE_ROLE_PERMISSIONS_SQL = """SELECT r.key AS role_key, rp.permission_key
                                   FROM public.roles r
                                   JOIN public.role_permissions rp ON rp.role_id = r.id
                                  WHERE CAST(r.account_id AS TEXT) = %s
                                    AND r.key = ANY(%s::text[])"""


def _read_account_roles(cur: Any, account: str, builders: Mapping[str, _Builder]) -> None:
    cur.execute(_ACCOUNT_ROLE_SQL, (sorted(builders), sorted(SCOPED_ROLE_KEYS), account, account))
    for row in _rows(cur):
        builder = builders.get(_text(row.get("user_id")))
        role_key = _text(row.get("role_key"))
        if builder is not None and role_key:
            builder.account_roles.add(role_key)
    if not any(builder.account_roles for builder in builders.values()):
        return
    # Every live workspace now: a workspace created after the grant is covered.
    cur.execute(
        """SELECT id::text AS workspace_id
             FROM public.workspaces
            WHERE CAST(account_id AS TEXT) = %s
              AND deleted_at IS NULL""",
        (account,),
    )
    workspace_ids = sorted({_text(row.get("workspace_id")) for row in _rows(cur)} - {""})
    for builder in builders.values():
        builder.fold_account_role(workspace_ids)


def _read_place_roles(
    cur: Any, account: str, builders: Mapping[str, _Builder]
) -> dict[str, frozenset[str]]:
    """``{key: permission keys}`` of the account's place roles the limits name."""
    keys = sorted(
        {key for builder in builders.values() for key in builder.role_keys()} - SCOPED_ROLE_KEYS
    )
    if not keys:
        return {}
    grouped: dict[str, set[str]] = {key: set() for key in keys}
    cur.execute(_PLACE_ROLE_PERMISSIONS_SQL, (account, keys))
    for row in _rows(cur):
        role_key = _text(row.get("role_key"))
        if role_key in grouped:
            grouped[role_key].add(_text(row.get("permission_key")))
    return {key: frozenset(values - {""}) for key, values in grouped.items()}


def _read_limits(cur: Any, account: str, user_ids: list[str]) -> dict[str, ScopeLimit]:
    # Both callers have already matched these IDs against UUID-backed limit rows.
    builders = {user_id: _Builder() for user_id in user_ids}
    if not builders:
        return {}
    cur.execute(
        _GRANTS_SQL, (sorted(builders), sorted(SCOPED_ROLE_KEYS), account, account, account)
    )
    for row in _rows(cur):
        builder = builders.get(_text(row.get("user_id")))
        if builder is not None:
            builder.add(row)
    _read_account_roles(cur, account, builders)
    place_roles = _read_place_roles(cur, account, builders)
    project_workflows = _read_project_workflows(
        cur,
        account,
        sorted(
            {
                project_id
                for builder in builders.values()
                for project_id, flows in builder.workflow_roles.items()
                if any(grants_no_access(roles, place_roles) for roles in flows.values())
            }
        ),
    )
    workspaces = sorted({ws for b in builders.values() for ws in b.workspace_roles})
    workspace_projects: dict[str, dict[str, str]] = {}
    if workspaces:
        # The workspace's projects now: a project created after the grant is covered.
        cur.execute(
            """SELECT p.id::text AS project_id, p.workspace_id::text AS workspace_id
                 FROM public.projects p
                WHERE p.account_id = %s::uuid
                  AND p.deleted_at IS NULL
                  AND p.workspace_id = ANY(%s::uuid[])""",
            (account, workspaces),
        )
        for row in _rows(cur):
            project_id, workspace_id = _text(row.get("project_id")), _text(row.get("workspace_id"))
            if project_id and workspace_id:
                workspace_projects.setdefault(workspace_id, {})[project_id] = workspace_id
    return {
        user_id: builder.build(workspace_projects, place_roles, project_workflows)
        for user_id, builder in builders.items()
    }


def _read_project_workflows(cur: Any, account: str, project_ids: list[str]) -> dict[str, list[str]]:
    """``{project id: live workflow ids}`` of the projects (the links as they are now)."""
    if not project_ids:
        return {}
    cur.execute(
        """SELECT pw.project_id::text AS project_id, pw.workflow_id
             FROM public.project_workflows pw
             JOIN public.projects p ON p.id = pw.project_id
             JOIN public.registry_workflows rw
               ON rw.account_id = pw.account_id AND rw.workflow_id = pw.workflow_id
            WHERE p.account_id = %s::uuid
              AND pw.account_id = p.account_id
              AND p.deleted_at IS NULL
              AND pw.deleted_at IS NULL
              AND rw.deleted_at IS NULL
              AND pw.project_id = ANY(%s::uuid[])""",
        (account, project_ids),
    )
    result: dict[str, list[str]] = {}
    for row in _rows(cur):
        project_id, workflow_id = _text(row.get("project_id")), _text(row.get("workflow_id"))
        if project_id and workflow_id:
            result.setdefault(project_id, []).append(workflow_id)
    return result


def load_scope_limit(conn: Any, *, account_id: str, user_id: str) -> ScopeLimit | None:
    """The person's scope limit in ``account_id``; ``None`` when there is no limit row.

    A database error propagates: the caller fails closed. Grants on places of another
    account, on deleted workspaces, projects or workflows are not listed. The
    projects of a granted workspace are read now, so a project created after the
    grant is covered.
    """
    account, user = _text(account_id), _text(user_id)
    if not account or not user:
        return None
    with conn.cursor() as cur:
        cur.execute(
            """SELECT 1 AS present
                 FROM public.scoped_role_users
                WHERE user_id::text = %s
                  AND account_id::text = %s
                LIMIT 1""",
            (user, account),
        )
        if not _rows(cur):
            return None
        return _read_limits(cur, account, [user])[user]


def load_account_scope_limits(conn: Any, *, account_id: str) -> dict[str, ScopeLimit]:
    """``{user id: limit}`` of every limited person of the account (three queries).

    A database error propagates: the caller fails closed.
    """
    account = _text(account_id)
    if not account:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            """SELECT user_id::text AS user_id
                 FROM public.scoped_role_users
                WHERE account_id::text = %s""",
            (account,),
        )
        users = sorted({_text(row.get("user_id")) for row in _rows(cur)} - {""})
        return _read_limits(cur, account, users)


__all__ = [
    "CONTAINER_ROLE",
    "PLACE_ROLES_FEATURE",
    "SCOPED_ROLE_KEYS",
    "ScopeLimit",
    "grants_no_access",
    "load_account_scope_limits",
    "load_scope_limit",
]
