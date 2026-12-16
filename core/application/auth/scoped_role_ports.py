"""Core's scoped roles port for platform modules (ADR 0076 section 8a, ADR 0082).

A module that limits people to chosen places never imports Core's repositories by path:
Core hands it this port on the runtime container as ``container.scoped_roles``. Each
call opens its own connection through the ``connection`` factory, which yields a
connection inside one transaction and commits on a clean exit.

A limited person has a row in ``scoped_role_users`` and one scoped ``user_roles``
row per granted place (see :mod:`core.application.auth.scoped_assignments`). A grant
is ``{"scope": "account" | "workspace" | "project" | "workflow", "id", "role"}``; a
workflow grant also names its ``project_id``, and an ``account`` grant (the whole
company, stored on the limit row) names only the caller's account. A role is one of
:data:`SCOPED_ROLE_KEYS` or one of the account's place roles (ADR 0076 section 8c),
which the same port lists, saves and deletes (:mod:`.place_role_ports`). The port
validates what a module cannot be trusted to know about Core's data. A refusal is
raised as :class:`LookupError` (an unknown id, one of another account, a workflow
not linked to the named project, or another account's role; a module answers 404) or
:class:`ValueError` (an administrator, an unknown scope, a place listed twice, an
unknown role, or a place role holding an account-level permission; a module answers
422). The account always comes from the module's authenticated caller, never from
the request, or, for an installation administrator, is one of the accounts Core's
accounts port (``container.accounts``) lists for that caller.

Writes take the user-lifecycle lock that the users API takes for global roles, so a
concurrent role change cannot make an administrator limited. Every write records an
auth audit entry (``auth_scoped_roles_replace`` / ``auth_scoped_roles_lift``, and
``auth_account_role_set`` when :meth:`ScopedRolesPort.set_access` changes the
person's account role; the shape of
:func:`core.application.auth.audit.log_auth_audit_event`) in its own transaction: a
change is never stored without its audit entry, and an audit entry that cannot be
written undoes the change. A person never changes their own limit
(``acting_user_id``).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import Any

from core.application.auth.membership_roles import (
    ACCOUNT_ADMIN_PREDICATE,
    is_account_admin,
    membership_role_keys,
    revoke_account_access,
    set_membership_role,
)
from core.application.auth.user_lifecycle_lock import lock_user_lifecycle

from . import place_role_ports as place_roles
from .scoped_assignments import SCOPED_ROLE_KEYS
from .workflow_places import workflow_within_places

ConnectionFactory = Callable[[], AbstractContextManager[Any]]

#: The keys a grant may carry.
_GRANT_KEYS = frozenset({"scope", "id", "project_id", "role"})
#: The places a grant may name. ``account`` is the whole account of the caller (ADR
#: 0076 section 8c): every workspace without a grant of its own, later ones included.
GRANT_SCOPES = ("account", "workspace", "project", "workflow")
#: ``user_roles`` rows this port owns: every scoped row (workspace, project, workflow).
SCOPED_ROW_PREDICATE = "(ur.workspace_id IS NOT NULL OR ur.project_id IS NOT NULL)"
#: Scoped rows on places of one account (two ``%s``: the account, twice). A limit is
#: per account (ADR 0085): replacing or lifting it in one account keeps the others.
ACCOUNT_SCOPED_ROW_PREDICATE = (
    "(ur.workspace_id IN (SELECT ws.id FROM public.workspaces AS ws"
    " WHERE CAST(ws.account_id AS TEXT) = %s)"
    " OR ur.project_id IN (SELECT pr.id FROM public.projects AS pr"
    " WHERE CAST(pr.account_id AS TEXT) = %s))"
)
#: SQL (alias ``u``) true when the person is a member of the account bound to ``%s``.
_ACCOUNT_MEMBER_PREDICATE = (
    "EXISTS (SELECT 1 FROM public.user_account_memberships AS um"
    " WHERE um.user_id = u.id AND CAST(um.account_id AS TEXT) = %s)"
)
#: Auth audit actions of the port's writes (stored as ``auth_<action>``).
SCOPE_LIMIT_REPLACE_AUDIT_ACTION = "scoped_roles_replace"
SCOPE_LIMIT_LIFT_AUDIT_ACTION = "scoped_roles_lift"
ACCOUNT_ROLE_SET_AUDIT_ACTION = "account_role_set"
#: Why a changed account role ends what the person held there (stored on OAuth grants).
ACCOUNT_ROLE_CHANGED_REASON = "account_role_changed"


class ScopedRoleUserNotFoundError(LookupError):
    """The user does not exist or is not a person of the caller's account."""


class ScopedRoleProjectNotFoundError(LookupError):
    """A workspace, project or workflow does not exist or is not of the caller's account."""


class ScopedRoleGrantInvalidError(ValueError):
    """The grant cannot be stored: an administrator, an unknown scope or an unknown role."""


class ScopedRoleSelfChangeError(ValueError):
    """The acting person asked to change their own project limit."""


def _rows(cur: Any) -> list[dict[str, Any]]:
    rows = cur.fetchall() or []
    names = [column[0] for column in (cur.description or [])]
    return [
        dict(row) if isinstance(row, Mapping) else dict(zip(names, row, strict=False))
        for row in rows
    ]


def _text(value: Any) -> str:
    return str(value or "").strip()


def _account(account_id: Any) -> str:
    account = _text(account_id)
    if not account:
        raise ScopedRoleUserNotFoundError("The caller has no account")
    return account


def _uuid(value: Any, error: type[Exception], what: str) -> str:
    try:
        return str(uuid.UUID(_text(value)))
    except (ValueError, AttributeError, TypeError) as exc:
        raise error(f"{what} {value!r} was not found") from exc


@dataclass(frozen=True)
class _Grant:
    scope: str
    place_id: str
    role: str
    project_id: str = ""

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.scope, self.project_id, self.place_id)

    def view(self) -> dict[str, str]:
        item = {"scope": self.scope, "id": self.place_id, "role": self.role}
        if self.scope == "workflow":
            item["project_id"] = self.project_id
        return item


def _workflow_key(value: Any) -> str:
    text = _text(value)
    if not text or len(text) > 200:
        raise ScopedRoleProjectNotFoundError(f"Workflow {value!r} was not found")
    return text


def _normalise_grants(grants: Iterable[Any], account_id: str = "") -> list[_Grant]:
    """The grants; refuses unknown keys and scopes, unknown roles and duplicates.

    A role is a system role of :data:`SCOPED_ROLE_KEYS` or a place role key (ADR 0076
    section 8c); the caller checks that a place role is one of the account's. An
    ``account`` grant names the caller's account (``id`` empty or that account).
    """
    result: list[_Grant] = []
    seen: set[tuple[str, str, str]] = set()
    for grant in grants or ():
        if not isinstance(grant, Mapping):
            raise ScopedRoleGrantInvalidError("A grant is an object with scope, id and role")
        unknown = sorted(key for key in grant if key not in _GRANT_KEYS)
        if unknown:
            raise ScopedRoleGrantInvalidError("Unknown grant field: " + ", ".join(unknown))
        scope = _text(grant.get("scope")).lower()
        if scope not in GRANT_SCOPES:
            raise ScopedRoleGrantInvalidError(
                f"Scope {scope!r} cannot be granted; use one of: " + ", ".join(GRANT_SCOPES)
            )
        role = _text(grant.get("role")).lower()
        if role not in SCOPED_ROLE_KEYS and not place_roles.is_place_role_key(role):
            raise ScopedRoleGrantInvalidError(
                f"Role {role!r} cannot be granted for a {scope}; use one of: "
                + ", ".join(sorted(SCOPED_ROLE_KEYS))
                + " or a role of this account"
            )
        if scope == "account":
            if _text(grant.get("project_id")) or _text(grant.get("id")) not in {"", account_id}:
                raise ScopedRoleGrantInvalidError("An account grant names only the own account")
            item = _Grant(scope, account_id, role)
        elif scope == "workflow":
            project_id = _uuid(grant.get("project_id"), ScopedRoleProjectNotFoundError, "Project")
            item = _Grant(scope, _workflow_key(grant.get("id")), role, project_id)
        else:
            if _text(grant.get("project_id")):
                raise ScopedRoleGrantInvalidError(
                    f"A {scope} grant names its place in id, not project_id"
                )
            label = "Workspace" if scope == "workspace" else "Project"
            item = _Grant(
                scope, _uuid(grant.get("id"), ScopedRoleProjectNotFoundError, label), role
            )
        if item.key in seen:
            raise ScopedRoleGrantInvalidError(
                f"The {scope} {item.place_id} is listed more than once"
            )
        seen.add(item.key)
        result.append(item)
    return result


def _refuse_self_change(user_id: str, acting_user_id: str | None) -> None:
    if acting_user_id is None:
        return
    try:
        acting = str(uuid.UUID(_text(acting_user_id)))
    except (ValueError, AttributeError, TypeError):
        return
    if acting == user_id:
        raise ScopedRoleSelfChangeError("You cannot change your own project access")


def _require_account_user(cur: Any, account_id: str, user_id: str) -> str:
    """The username of ``user_id``, a member of the account; refused when there is none."""
    cur.execute(
        f"""SELECT COALESCE(username, '') AS username
             FROM public.users AS u
            WHERE u.id::text = %s
              AND {_ACCOUNT_MEMBER_PREDICATE}
              AND u.deleted_at IS NULL
            LIMIT 1""",  # nosec B608 - a constant predicate.
        (user_id, account_id),
    )
    rows = _rows(cur)
    if not rows:
        raise ScopedRoleUserNotFoundError(f"User {user_id!r} was not found")
    return _text(rows[0].get("username"))


def record_scope_limit_audit(
    cur: Any,
    *,
    action: str,
    actor: str,
    username: str,
    detail: Mapping[str, Any],
    status: str = "ok",
) -> None:
    """One auth audit entry in the write's transaction; an error undoes the write."""
    cur.execute(
        """INSERT INTO public.platform_action_log
               (project_id, job_id, task_id, task_summary, agent, action_type,
                payload, result, meta, status)
           VALUES (NULL, NULL, 'auth', %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s)""",
        (
            f"Auth {action}",
            _text(actor) or "auth",
            f"auth_{action}",
            json.dumps({"username": username}),
            json.dumps(dict(detail)),
            json.dumps({"audit_category": "auth"}),
            _text(status) or "ok",
        ),
    )


def _is_admin(cur: Any, user_id: str, account_id: str) -> bool:
    """Whether the person is an administrator of the account (ADR 0085)."""
    return is_account_admin(cur, user_id, account_id)


def _missing(cur: Any, sql: str, params: tuple[Any, ...], wanted: list[str], key: str) -> list[str]:
    if not wanted:
        return []
    cur.execute(sql, params)
    found = {_text(row.get(key)) for row in _rows(cur)}
    return [item for item in wanted if item not in found]


def _require_account_places(cur: Any, account_id: str, grants: list[_Grant]) -> None:
    """Every granted place is a live place of the account; a workflow is linked to its project.

    A place role named by a grant must be one of the account's (ADR 0076 section 8c).
    """
    place_roles.require_account_place_roles(
        cur, account_id, [g.role for g in grants if g.role not in SCOPED_ROLE_KEYS]
    )
    workspaces = sorted({g.place_id for g in grants if g.scope == "workspace"})
    projects = sorted(
        {g.place_id for g in grants if g.scope == "project"}
        | {g.project_id for g in grants if g.scope == "workflow"}
    )
    missing = _missing(
        cur,
        """SELECT id::text AS id FROM public.workspaces
            WHERE id::text = ANY(%s::text[])
              AND CAST(account_id AS TEXT) = %s
              AND deleted_at IS NULL""",
        (workspaces, account_id),
        workspaces,
        "id",
    )
    missing += _missing(
        cur,
        """SELECT id::text AS id FROM public.projects
            WHERE id::text = ANY(%s::text[])
              AND CAST(account_id AS TEXT) = %s
              AND deleted_at IS NULL""",
        (projects, account_id),
        projects,
        "id",
    )
    if missing:
        raise ScopedRoleProjectNotFoundError("Not found in this account: " + ", ".join(missing))
    pairs = sorted({f"{g.project_id}|{g.place_id}" for g in grants if g.scope == "workflow"})
    missing = _missing(
        cur,
        """SELECT pw.project_id::text || '|' || pw.workflow_id AS pair
             FROM public.project_workflows pw
             JOIN public.registry_workflows rw
             ON rw.account_id = pw.account_id AND rw.workflow_id = pw.workflow_id
            WHERE pw.project_id::text || '|' || pw.workflow_id = ANY(%s::text[])
              AND pw.deleted_at IS NULL
              AND rw.deleted_at IS NULL
              AND CAST(rw.account_id AS TEXT) = %s""",
        (pairs, account_id),
        pairs,
        "pair",
    )
    if missing:
        raise ScopedRoleProjectNotFoundError(
            "Workflow is not a workflow of the project in this account: "
            + ", ".join(item.replace("|", " / ") for item in missing)
        )


def _delete_scoped_rows(cur: Any, user_id: str, account_id: str) -> None:
    """Remove the person's scoped rows on places of ``account_id`` only."""
    cur.execute(
        f"DELETE FROM public.user_roles AS ur WHERE ur.user_id::text = %s AND {ACCOUNT_SCOPED_ROW_PREDICATE}",  # nosec B608 - a constant predicate.
        (user_id, account_id, account_id),
    )


def _limited(cur: Any, account: str, user: str) -> bool:
    """Whether the person has a limit row in the account."""
    cur.execute(
        "SELECT 1 FROM public.scoped_role_users WHERE user_id::text = %s AND account_id::text = %s",
        (user, account),
    )
    return bool(_rows(cur))


def _write_limit(
    cur: Any,
    *,
    account: str,
    user: str,
    username: str,
    grants: list[_Grant],
    created_by: str,
    source: str,
) -> None:
    """Write the limit row, replace the scoped rows and audit it, in the caller's transaction."""
    account_role = next((g.role for g in grants if g.scope == "account"), None)
    cur.execute(
        """INSERT INTO public.scoped_role_users
               (user_id, account_id, created_by, account_role_id)
           VALUES (%s, %s, %s,
                   (SELECT r.id FROM public.roles r
                     WHERE r.key = %s
                       AND (r.account_id IS NULL OR CAST(r.account_id AS TEXT) = %s)))
           ON CONFLICT (user_id, account_id) DO UPDATE
              SET created_by = EXCLUDED.created_by,
                  created_at = now(),
                  account_role_id = EXCLUDED.account_role_id""",
        (user, account, _text(created_by), account_role, account),
    )
    _delete_scoped_rows(cur, user, account)
    for grant in grants:
        if grant.scope == "account":
            continue
        workspace_id = grant.place_id if grant.scope == "workspace" else None
        project_id = (
            grant.place_id
            if grant.scope == "project"
            else grant.project_id
            if grant.scope == "workflow"
            else None
        )
        workflow_id = grant.place_id if grant.scope == "workflow" else None
        cur.execute(
            """INSERT INTO public.user_roles
                   (user_id, role_id, workspace_id, project_id, workflow_id)
               SELECT %s, r.id, %s, %s, %s FROM public.roles r WHERE r.key = %s""",
            (user, workspace_id, project_id, workflow_id, grant.role),
        )
    record_scope_limit_audit(
        cur,
        action=SCOPE_LIMIT_REPLACE_AUDIT_ACTION,
        actor=created_by,
        username=username,
        detail={
            "user_id": user,
            "account_id": account,
            "grants": [grant.view() for grant in grants],
            "source": _text(source),
        },
    )


def _lift_limit(
    cur: Any, *, account: str, user: str, username: str, created_by: str, source: str
) -> None:
    """Delete the limit row and scoped rows and audit it, in the caller's transaction."""
    _delete_scoped_rows(cur, user, account)
    cur.execute(
        "DELETE FROM public.scoped_role_users"
        " WHERE user_id::text = %s AND account_id::text = %s"
        " RETURNING user_id::text AS user_id",
        (user, account),
    )
    was_limited = bool(_rows(cur))
    record_scope_limit_audit(
        cur,
        action=SCOPE_LIMIT_LIFT_AUDIT_ACTION,
        actor=created_by,
        username=username,
        detail={
            "user_id": user,
            "account_id": account,
            "was_limited": was_limited,
            "source": _text(source),
        },
    )


class _PlaceRolesMixin:
    """The account's place roles (ADR 0076 section 8c), on the same port."""

    _connection: ConnectionFactory

    @contextmanager
    def hold_workflow_places(
        self, account_id: str, workflow_id: str, allowed_project_ids: Iterable[str], /
    ) -> Iterator[bool]:
        """Hold the workflow's places lock; yield whether every place is ``allowed``.

        The transaction stays open, holding the lock, until the ``with`` block ends: a
        project linked to the workflow meanwhile waits for it (ADR 0076 section 8c).
        """
        account = _account(account_id)
        with self._connection() as conn, conn.cursor() as cur:
            yield workflow_within_places(cur, account, workflow_id, allowed_project_ids)

    @staticmethod
    def permission_catalogue() -> list[dict[str, Any]]:
        """Every permission: ``{"key", "area", "description", "place_level"}``.

        Only ``place_level`` permissions can be held by a place role; the others act
        on the whole account and stay with the person's own role.
        """
        return place_roles.permission_catalogue()

    def list_place_roles(self, account_id: str, /) -> list[dict[str, Any]]:
        """The account's place roles with their permissions and how many hold each."""
        account = _account(account_id)
        with self._connection() as conn, conn.cursor() as cur:
            return place_roles.list_place_roles(cur, account)

    def save_place_role(
        self,
        account_id: str,
        key: str | None,
        /,
        *,
        label: str,
        description: str = "",
        permissions: Iterable[str],
        created_by: str,
        source: str = "",
    ) -> dict[str, Any]:
        """Create (``key`` ``None``) or change a place role; refused for account-level keys.

        A change applies to everyone holding the role from their next request. The
        audit entry is written in the same transaction.
        """
        account = _account(account_id)
        with self._connection() as conn, conn.cursor() as cur:
            lock_user_lifecycle(cur)
            saved = place_roles.save_place_role(
                cur,
                account,
                None if key is None else _text(key),
                label=label,
                description=description,
                permissions=permissions,
            )
            record_scope_limit_audit(
                cur,
                action=place_roles.PLACE_ROLE_SAVE_AUDIT_ACTION,
                actor=created_by,
                username="",
                detail={
                    "account_id": account,
                    "created": key is None,
                    **saved,
                    "source": _text(source),
                },
            )
        return saved

    def delete_place_role(
        self, account_id: str, key: str, /, *, created_by: str, source: str = ""
    ) -> None:
        """Delete a place role nobody holds; one still granted is refused."""
        account = _account(account_id)
        with self._connection() as conn, conn.cursor() as cur:
            lock_user_lifecycle(cur)
            deleted = place_roles.delete_place_role(cur, account, _text(key))
            record_scope_limit_audit(
                cur,
                action=place_roles.PLACE_ROLE_DELETE_AUDIT_ACTION,
                actor=created_by,
                username="",
                detail={"account_id": account, **deleted, "source": _text(source)},
            )


#: System roles whose stored permissions the installation administrator may change
#: through a platform module (ADR 0076 section 2, 2026-12-17). ``admin`` holds every
#: permission implicitly and is never changed, so nobody is locked out.
EDITABLE_SYSTEM_ROLES = ("viewer", "operator")
SYSTEM_ROLE_SAVE_AUDIT_ACTION = "system_role_save"
SYSTEM_ROLE_RESET_AUDIT_ACTION = "system_role_reset"


class SystemRoleInvalidError(ValueError):
    """The system role or a permission key cannot be stored as asked."""


class _SystemRolesMixin:
    """The installation's system roles (``viewer``, ``operator``), on the same port.

    Their permissions apply in every account of the installation, so only the
    installation administrator changes them (``caller``: the module route's
    authenticated principal; anyone else is refused with ``PermissionError``). Each
    change is audited in its own transaction and applies from everyone's next
    request.
    """

    _connection: ConnectionFactory

    def system_role_permissions(self) -> list[dict[str, Any]]:
        """``{"key", "permissions", "defaults", "changed"}`` of each editable system role.

        ``permissions`` are the stored keys the catalogue knows; ``defaults`` the
        product's own list; ``changed`` whether they differ.
        """
        from core.application.auth.effective_permissions import (
            load_role_permissions,
            role_permission_keys,
        )
        from core.application.auth.permissions import SYSTEM_ROLE_PERMISSIONS

        with self._connection() as conn:
            stored = load_role_permissions(conn)
        result = []
        for role in EDITABLE_SYSTEM_ROLES:
            held = sorted(role_permission_keys(role, stored))
            defaults = sorted(SYSTEM_ROLE_PERMISSIONS.get(role, frozenset()))
            result.append(
                {
                    "key": role,
                    "permissions": held,
                    "defaults": defaults,
                    "changed": held != defaults,
                }
            )
        return result

    def save_system_role(
        self,
        role: str,
        /,
        *,
        permissions: Iterable[str],
        caller: Any,
        created_by: str,
        source: str = "",
    ) -> list[str]:
        """Store the permissions of ``viewer`` or ``operator`` for the whole installation."""
        key = self._editable_system_role(role, caller)
        wanted = sorted({_text(item) for item in permissions or ()} - {""})
        from core.application.auth.permissions import ALL_PERMISSION_KEYS

        unknown = [item for item in wanted if item not in ALL_PERMISSION_KEYS]
        if unknown:
            raise SystemRoleInvalidError("Unknown permission: " + ", ".join(unknown))
        self._write_system_role(
            key, wanted, created_by=created_by, source=source, action=SYSTEM_ROLE_SAVE_AUDIT_ACTION
        )
        return wanted

    def reset_system_role(
        self, role: str, /, *, caller: Any, created_by: str, source: str = ""
    ) -> list[str]:
        """Put the product's own permissions back on ``viewer`` or ``operator``."""
        from core.application.auth.permissions import SYSTEM_ROLE_PERMISSIONS

        key = self._editable_system_role(role, caller)
        defaults = sorted(SYSTEM_ROLE_PERMISSIONS.get(key, frozenset()))
        self._write_system_role(
            key,
            defaults,
            created_by=created_by,
            source=source,
            action=SYSTEM_ROLE_RESET_AUDIT_ACTION,
        )
        return defaults

    @staticmethod
    def _editable_system_role(role: str, caller: Any) -> str:
        from core.application.auth.installation_admin import is_installation_admin

        if not is_installation_admin(caller):
            raise PermissionError(
                "Only the installation administrator changes the permissions of system roles"
            )
        key = _text(role).lower()
        if key not in EDITABLE_SYSTEM_ROLES:
            raise SystemRoleInvalidError(
                "Only the permissions of viewer and operator can be changed"
            )
        return key

    def _write_system_role(
        self, key: str, permissions: list[str], *, created_by: str, source: str, action: str
    ) -> None:
        with self._connection() as conn, conn.cursor() as cur:
            lock_user_lifecycle(cur)
            cur.execute(
                """SELECT id::text AS id FROM public.roles
                    WHERE key = %s AND account_id IS NULL AND is_system
                    FOR UPDATE""",
                (key,),
            )
            rows = _rows(cur)
            if not rows:
                raise SystemRoleInvalidError(f"System role {key!r} was not found")
            role_id = _text(rows[0].get("id"))
            cur.execute("DELETE FROM public.role_permissions WHERE role_id::text = %s", (role_id,))
            for permission in permissions:
                cur.execute(
                    "INSERT INTO public.role_permissions (role_id, permission_key) VALUES (%s, %s)",
                    (role_id, permission),
                )
            record_scope_limit_audit(
                cur,
                action=action,
                actor=created_by,
                username="",
                detail={"role": key, "permissions": permissions, "source": _text(source)},
            )


class ScopedRolesPort(_SystemRolesMixin, _PlaceRolesMixin):
    """``container.scoped_roles``: read and replace the scope limits of people."""

    def __init__(self, connection: ConnectionFactory) -> None:
        self._connection = connection

    def list_grants(
        self,
        account_id: str,
        /,
        *,
        user_id: str | None = None,
        project_id: str | None = None,
    ) -> list[dict[str, str]]:
        """Grants of the account's limited people, one item per granted place.

        Each item is ``{"user_id", "username", "display_name", "scope", "id", "name",
        "role", "workspace_id", "workspace_name", "project_id", "project_name",
        "workflow_id", "workflow_name"}``: ``scope`` is ``workspace``, ``project`` or
        ``workflow`` and ``id`` / ``name`` the granted place; the other place fields
        name its containers (empty for a workspace's project or workflow). Only people
        with a limit row, of the account, and live places of the account are listed.
        ``project_id`` keeps the grants on that project and its workflows. A limited
        person with no place has no item: :meth:`list_limited_users` lists every
        limited person.
        """
        account = _account(account_id)
        filters = [_ACCOUNT_MEMBER_PREDICATE, "CAST(s.account_id AS TEXT) = %s"]
        # The workspace and project joins, then the filters.
        params: list[Any] = [account, account, account, account]
        if user_id is not None:
            filters.append("u.id::text = %s")
            params.append(_text(user_id))
        if project_id is not None:
            filters.append("ur.project_id::text = %s")
            params.append(_text(project_id))
        params.extend([sorted(SCOPED_ROLE_KEYS), account])
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute(
                f"""SELECT u.id::text AS user_id,
                           COALESCE(u.username, '') AS username,
                           COALESCE(u.display_name, '') AS display_name,
                           CASE WHEN ur.workflow_id IS NOT NULL THEN 'workflow'
                                WHEN ur.project_id IS NOT NULL THEN 'project'
                                ELSE 'workspace' END AS scope,
                           COALESCE(w.id::text, pw.id::text, '') AS workspace_id,
                           COALESCE(w.display_name, pw.display_name, '') AS workspace_name,
                           COALESCE(p.id::text, '') AS project_id,
                           COALESCE(p.name, '') AS project_name,
                           COALESCE(ur.workflow_id, '') AS workflow_id,
                           COALESCE(rw.display_name, ur.workflow_id, '') AS workflow_name,
                           r.key AS role
                      FROM public.scoped_role_users s
                      JOIN public.users u ON u.id = s.user_id
                      JOIN public.user_roles ur ON ur.user_id = u.id
                      JOIN public.roles r ON r.id = ur.role_id
                      LEFT JOIN public.workspaces w
                        ON w.id = ur.workspace_id AND ur.project_id IS NULL
                       AND w.deleted_at IS NULL AND CAST(w.account_id AS TEXT) = %s
                      LEFT JOIN public.projects p
                        ON p.id = ur.project_id
                       AND p.deleted_at IS NULL AND CAST(p.account_id AS TEXT) = %s
                      LEFT JOIN public.workspaces pw ON pw.id = p.workspace_id
                      LEFT JOIN public.registry_workflows rw
                        ON rw.account_id = ur.workflow_account_id AND rw.workflow_id = ur.workflow_id
                       AND rw.deleted_at IS NULL
                     WHERE {SCOPED_ROW_PREDICATE}
                       AND u.deleted_at IS NULL
                       AND (w.id IS NOT NULL OR p.id IS NOT NULL)
                       AND (ur.workflow_id IS NULL OR rw.workflow_id IS NOT NULL)
                       AND {" AND ".join(filters)}
                       AND (r.key = ANY(%s::text[]) OR CAST(r.account_id AS TEXT) = %s)
                     ORDER BY lower(COALESCE(NULLIF(u.display_name, ''), u.username)), u.id,
                              lower(COALESCE(w.display_name, pw.display_name, '')),
                              lower(COALESCE(p.name, '')), p.id,
                              lower(COALESCE(rw.display_name, ur.workflow_id, ''))""",  # nosec B608 - constant fragments; values are bound.
                tuple(params),
            )
            rows = _rows(cur)
            account_rows = (
                [] if project_id is not None else _account_grant_rows(cur, account, user_id)
            )
        items: list[dict[str, str]] = [
            {**{key: _text(row.get(key)) for key in _LIST_KEYS}, "id": account, "name": ""}
            for row in account_rows
        ]
        for row in rows:
            item = {key: _text(row.get(key)) for key in _LIST_KEYS}
            scope = item["scope"]
            item["id"] = {
                "workspace": item["workspace_id"],
                "project": item["project_id"],
                "workflow": item["workflow_id"],
            }[scope]
            item["name"] = {
                "workspace": item["workspace_name"],
                "project": item["project_name"],
                "workflow": item["workflow_name"],
            }[scope]
            items.append(item)
        return items

    def list_limited_users(self, account_id: str, /) -> list[dict[str, str]]:
        """Every limited person of the account, ``{"user_id", "created_by", "created_at"}``.

        ``created_by`` and ``created_at`` name who set the current limit and when.
        """
        account = _account(account_id)
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT s.user_id::text AS user_id,
                          s.created_by,
                          s.created_at
                     FROM public.scoped_role_users s
                     JOIN public.users u ON u.id = s.user_id
                    WHERE CAST(s.account_id AS TEXT) = %s
                      AND EXISTS (SELECT 1 FROM public.user_account_memberships AS um
                                   WHERE um.user_id = u.id
                                     AND CAST(um.account_id AS TEXT) = %s)
                      AND u.deleted_at IS NULL
                    ORDER BY s.user_id""",
                (account, account),
            )
            rows = _rows(cur)
        return [
            {
                "user_id": _text(row.get("user_id")),
                "created_by": _text(row.get("created_by")),
                "created_at": _iso(row.get("created_at")),
            }
            for row in rows
        ]

    def replace_user_grants(
        self,
        account_id: str,
        user_id: str,
        grants: Iterable[Mapping[str, Any]],
        /,
        *,
        created_by: str,
        acting_user_id: str | None = None,
        source: str = "",
    ) -> None:
        """Limit the person to ``grants`` (``{"scope", "id", "role"}`` each).

        A workflow grant also names its ``project_id``; the workflow must be linked to
        that project. One transaction writes the limit row and replaces the person's
        scoped rows. An empty list keeps the person limited to nothing;
        :meth:`lift_limit` removes the limit. Refused, with nothing written, for a
        person of another account or an administrator, a place of another account, an
        unknown scope, a role other than ``operator`` or ``viewer``, and for the acting
        person's own limit (``acting_user_id``).

        ``created_by`` and ``created_at`` of the limit row name who set the person's
        current limit and when: a repeated write replaces both, with the grants.
        """
        account = _account(account_id)
        user = _uuid(user_id, ScopedRoleUserNotFoundError, "User")
        _refuse_self_change(user, acting_user_id)
        normalised = _normalise_grants(grants, account)
        with self._connection() as conn, conn.cursor() as cur:
            lock_user_lifecycle(cur)
            username = _require_account_user(cur, account, user)
            if _is_admin(cur, user, account):
                raise ScopedRoleGrantInvalidError("An administrator cannot be limited")
            _require_account_places(cur, account, normalised)
            _write_limit(
                cur,
                account=account,
                user=user,
                username=username,
                grants=normalised,
                created_by=created_by,
                source=source,
            )

    def lift_limit(
        self,
        account_id: str,
        user_id: str,
        /,
        *,
        created_by: str,
        acting_user_id: str | None = None,
        source: str = "",
    ) -> None:
        """Remove the person's limit and scoped rows in the account: their role there applies.

        ``created_by`` names who lifted it in the audit entry written in the same
        transaction; Core keeps no row for a person without a limit. Refused for the
        acting person's own limit (``acting_user_id``).
        """
        account = _account(account_id)
        user = _uuid(user_id, ScopedRoleUserNotFoundError, "User")
        _refuse_self_change(user, acting_user_id)
        with self._connection() as conn, conn.cursor() as cur:
            lock_user_lifecycle(cur)
            username = _require_account_user(cur, account, user)
            _lift_limit(
                cur,
                account=account,
                user=user,
                username=username,
                created_by=created_by,
                source=source,
            )

    def set_access(
        self,
        account_id: str,
        user_id: str,
        /,
        *,
        member_role: str,
        grants: Iterable[Mapping[str, Any]] | None,
        created_by: str,
        acting_user_id: str | None = None,
        source: str = "",
    ) -> None:
        """Set the person's account role and their limit in the account, in one transaction.

        ``member_role`` (``operator`` or ``viewer``) becomes the role of the person's
        membership of the account (ADR 0085), the role Settings → Users sets: what the
        person may do across the account and the ceiling of a system role granted on a
        place. ``grants`` is then their limit there, as :meth:`replace_user_grants`
        takes it, or ``None`` for no limit (an existing one is lifted as
        :meth:`lift_limit` lifts it). A changed account role ends what the person holds
        in that account (sessions, personal access tokens and OAuth grants), as a role
        change on Users does, and is audited as ``auth_account_role_set``; an unchanged
        one writes nothing of its own. Refused, with nothing written, as
        :meth:`replace_user_grants` refuses, for an administrator (whose role Users
        changes) and for an account role other than ``operator`` or ``viewer``.
        """
        account = _account(account_id)
        user = _uuid(user_id, ScopedRoleUserNotFoundError, "User")
        _refuse_self_change(user, acting_user_id)
        role = _text(member_role).lower()
        if role not in SCOPED_ROLE_KEYS:
            raise ScopedRoleGrantInvalidError("The account role must be operator or viewer")
        normalised = None if grants is None else _normalise_grants(grants, account)
        with self._connection() as conn, conn.cursor() as cur:
            lock_user_lifecycle(cur)
            username = _require_account_user(cur, account, user)
            if _is_admin(cur, user, account):
                raise ScopedRoleGrantInvalidError("An administrator's role is changed on Users")
            if normalised is not None:
                _require_account_places(cur, account, normalised)
            previous = membership_role_keys(cur, user, account)
            if previous != [role]:
                revoked = revoke_account_access(
                    cur, user_id=user, account_id=account, reason=ACCOUNT_ROLE_CHANGED_REASON
                )
                set_membership_role(cur, user_id=user, account_id=account, role=role)
                record_scope_limit_audit(
                    cur,
                    action=ACCOUNT_ROLE_SET_AUDIT_ACTION,
                    actor=created_by,
                    username=username,
                    detail={
                        "user_id": user,
                        "account_id": account,
                        "role": role,
                        "previous_role": previous[0] if previous else "",
                        "revoked_sessions": revoked,
                        "source": _text(source),
                    },
                )
            if normalised is not None:
                _write_limit(
                    cur,
                    account=account,
                    user=user,
                    username=username,
                    grants=normalised,
                    created_by=created_by,
                    source=source,
                )
            elif _limited(cur, account, user):
                _lift_limit(
                    cur,
                    account=account,
                    user=user,
                    username=username,
                    created_by=created_by,
                    source=source,
                )

    def members(self, account_id: str, /) -> list[dict[str, Any]]:
        """Every active member of the account, administrators included.

        Each item is ``{"user_id", "username", "display_name", "account_role",
        "is_admin", "limited"}``: ``account_role`` is the key of the role held on the
        person's membership of this account (ADR 0085; ``""`` when it has none),
        ``is_admin`` whether that membership makes them an administrator, and
        ``limited`` whether they have a limit row in this account. Only people with a
        membership of the account are listed; nothing of another account is read.
        """
        account = _account(account_id)
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute(
                f"""SELECT u.id::text AS user_id,
                           COALESCE(u.username, '') AS username,
                           COALESCE(u.display_name, '') AS display_name,
                           COALESCE((SELECT mr.key
                                       FROM public.user_account_memberships AS mm
                                       JOIN public.roles AS mr ON mr.id = mm.role_id
                                      WHERE mm.user_id = u.id
                                        AND CAST(mm.account_id AS TEXT) = %s
                                      LIMIT 1), '') AS account_role,
                           {ACCOUNT_ADMIN_PREDICATE} AS is_admin,
                           EXISTS (SELECT 1 FROM public.scoped_role_users AS s
                                    WHERE s.user_id = u.id
                                      AND CAST(s.account_id AS TEXT) = %s) AS limited
                      FROM public.users u
                     WHERE {_ACCOUNT_MEMBER_PREDICATE}
                       AND u.is_active
                       AND u.deleted_at IS NULL
                     ORDER BY lower(COALESCE(NULLIF(u.display_name, ''), u.username)), u.id""",  # nosec B608 - constant predicates.
                (account, account, account, account),
            )
            rows = _rows(cur)
        return [
            {
                "user_id": _text(row.get("user_id")),
                "username": _text(row.get("username")),
                "display_name": _text(row.get("display_name")),
                "account_role": _text(row.get("account_role")),
                "is_admin": bool(row.get("is_admin")),
                "limited": bool(row.get("limited")),
            }
            for row in rows
        ]

    def candidates(self, account_id: str, /) -> list[dict[str, str]]:
        """What a module may offer: non-admin people and the account's places.

        People are ``{"kind": "user", "user_id", "username", "display_name"}``;
        workspaces ``{"kind": "workspace", "workspace_id", "name"}``; projects
        ``{"kind": "project", "project_id", "workspace_id", "name"}``; workflows
        ``{"kind": "workflow", "workflow_id", "project_id", "name"}``, one per live
        link of a workflow of the account to a live project.
        """
        account = _account(account_id)
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute(
                f"""SELECT u.id::text AS user_id,
                           COALESCE(u.username, '') AS username,
                           COALESCE(u.display_name, '') AS display_name
                      FROM public.users u
                     WHERE {_ACCOUNT_MEMBER_PREDICATE}
                       AND u.is_active
                       AND u.deleted_at IS NULL
                       AND NOT {ACCOUNT_ADMIN_PREDICATE}
                     ORDER BY lower(COALESCE(NULLIF(u.display_name, ''), u.username)), u.id""",  # nosec B608 - constant predicates.
                (account, account),
            )
            users = _rows(cur)
            cur.execute(
                """SELECT id::text AS workspace_id, COALESCE(display_name, '') AS name
                     FROM public.workspaces
                    WHERE CAST(account_id AS TEXT) = %s
                      AND deleted_at IS NULL
                    ORDER BY lower(display_name), id""",
                (account,),
            )
            workspaces = _rows(cur)
            cur.execute(
                """SELECT id::text AS project_id, workspace_id::text AS workspace_id,
                          COALESCE(name, '') AS name
                     FROM public.projects
                    WHERE CAST(account_id AS TEXT) = %s
                      AND deleted_at IS NULL
                    ORDER BY lower(name), id""",
                (account,),
            )
            projects = _rows(cur)
            cur.execute(
                """SELECT rw.workflow_id, pw.project_id::text AS project_id,
                          COALESCE(NULLIF(rw.display_name, ''), rw.workflow_id) AS name
                     FROM public.project_workflows pw
                     JOIN public.projects p ON p.id = pw.project_id
                     JOIN public.registry_workflows rw
                       ON rw.account_id = pw.account_id AND rw.workflow_id = pw.workflow_id
                    WHERE CAST(p.account_id AS TEXT) = %s
                      AND CAST(rw.account_id AS TEXT) = %s
                      AND p.deleted_at IS NULL
                      AND pw.deleted_at IS NULL
                      AND rw.deleted_at IS NULL
                    ORDER BY lower(COALESCE(NULLIF(rw.display_name, ''), rw.workflow_id)),
                             rw.workflow_id, pw.project_id""",
                (account, account),
            )
            workflows = _rows(cur)
        return (
            [
                {
                    "kind": "user",
                    "user_id": _text(row.get("user_id")),
                    "username": _text(row.get("username")),
                    "display_name": _text(row.get("display_name")),
                }
                for row in users
            ]
            + [
                {
                    "kind": "workspace",
                    "workspace_id": _text(row.get("workspace_id")),
                    "name": _text(row.get("name")),
                }
                for row in workspaces
            ]
            + [
                {
                    "kind": "project",
                    "project_id": _text(row.get("project_id")),
                    "workspace_id": _text(row.get("workspace_id")),
                    "name": _text(row.get("name")),
                }
                for row in projects
            ]
            + [
                {
                    "kind": "workflow",
                    "workflow_id": _text(row.get("workflow_id")),
                    "project_id": _text(row.get("project_id")),
                    "name": _text(row.get("name")),
                }
                for row in workflows
            ]
        )


def _account_grant_rows(cur: Any, account: str, user_id: str | None) -> list[dict[str, Any]]:
    """The whole-account grants of the account's limited people (ADR 0076 section 8c)."""
    params: list[Any] = [account, account, sorted(SCOPED_ROLE_KEYS), account]
    person = ""
    if user_id is not None:
        person = " AND u.id::text = %s"
        params.append(_text(user_id))
    cur.execute(
        f"""SELECT u.id::text AS user_id,
                   COALESCE(u.username, '') AS username,
                   COALESCE(u.display_name, '') AS display_name,
                   'account' AS scope,
                   r.key AS role
              FROM public.scoped_role_users s
              JOIN public.users u ON u.id = s.user_id
              JOIN public.roles r ON r.id = s.account_role_id
             WHERE CAST(s.account_id AS TEXT) = %s
               AND {_ACCOUNT_MEMBER_PREDICATE}
               AND u.deleted_at IS NULL
               AND (r.key = ANY(%s::text[]) OR CAST(r.account_id AS TEXT) = %s){person}
             ORDER BY lower(COALESCE(NULLIF(u.display_name, ''), u.username)), u.id""",  # nosec B608 - constant fragments; values are bound.
        tuple(params),
    )
    return _rows(cur)


_LIST_KEYS = (
    "user_id",
    "username",
    "display_name",
    "scope",
    "workspace_id",
    "workspace_name",
    "project_id",
    "project_name",
    "workflow_id",
    "workflow_name",
    "role",
)


def _iso(value: Any) -> str:
    isoformat = getattr(value, "isoformat", None)
    return str(isoformat()) if callable(isoformat) else _text(value)


__all__ = [
    "ACCOUNT_SCOPED_ROW_PREDICATE",
    "GRANT_SCOPES",
    "SCOPED_ROW_PREDICATE",
    "SCOPE_LIMIT_LIFT_AUDIT_ACTION",
    "SCOPE_LIMIT_REPLACE_AUDIT_ACTION",
    "ScopedRoleGrantInvalidError",
    "ScopedRoleProjectNotFoundError",
    "ScopedRoleSelfChangeError",
    "ScopedRoleUserNotFoundError",
    "ScopedRolesPort",
    "SystemRoleInvalidError",
    "record_scope_limit_audit",
]
