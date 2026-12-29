"""Who may read, draft, publish and manage a knowledge base (ADR 0086 §2).

Every surface (interface, API, MCP) asks :func:`authorize` for one base and one action,
and :func:`readable_audiences` when it lists or searches several. Two things decide:
the ADR 0076 permission, which carries the role and the token's scopes, and the base's
own setting, who can read it.

A base the caller cannot read answers exactly like a base that does not exist, so that
a refusal never confirms a closed base.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from core.application.auth.permissions import (
    ADMIN_ROLE,
    OPERATOR_ROLE,
    PERMISSIONS,
    SYSTEM_ROLE_PERMISSIONS,
    VIEWER_ROLE,
    role_level,
    token_grants_permission,
)
from core.application.auth.principal import is_token_scoped_principal
from core.application.knowledge_base.run_access import (
    NamedBasesScope,
    RunScope,
    SiteScope,
    policies_allow,
)
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceNotFoundError,
)
from core.application.management.scope import ScopeContext

READ_PERMISSION = "knowledge.read"
DRAFT_PERMISSION = "knowledge.draft"
PUBLISH_PERMISSION = "knowledge.publish"
MANAGE_PERMISSION = "knowledge.manage"

BASE_NOT_FOUND = "Knowledge base not found"


class Audience(StrEnum):
    """Who can read a base: the one read setting it has."""

    ALL_EMPLOYEES = "all_employees"
    OPERATORS = "operators"
    ADMINISTRATORS = "administrators"


class Action(StrEnum):
    READ = "read"
    WRITE_DRAFT = "write_draft"
    #: Look at a draft or at the history of a card, and throw a draft away.
    SEE_DRAFT = "see_draft"
    PUBLISH = "publish"
    #: Say yes to what is there already: a draft a workflow left, a category with a new name.
    ACCEPT = "accept"
    #: Settings of the base: who reads it, who looks after it, what workflows may do.
    MANAGE = "manage"
    #: What only an administrator changes in its content: types, files, erasing, archiving.
    CHANGE_CONTENT = "change_content"


#: The lowest role that reads a base of each audience.
_LOWEST_READER: dict[Audience, str] = {
    Audience.ALL_EMPLOYEES: VIEWER_ROLE,
    Audience.OPERATORS: OPERATOR_ROLE,
    Audience.ADMINISTRATORS: ADMIN_ROLE,
}

_ACTION_PERMISSIONS: dict[Action, str] = {
    Action.READ: READ_PERMISSION,
    Action.WRITE_DRAFT: DRAFT_PERMISSION,
    Action.PUBLISH: PUBLISH_PERMISSION,
    Action.SEE_DRAFT: DRAFT_PERMISSION,
    Action.ACCEPT: PUBLISH_PERMISSION,
    Action.MANAGE: MANAGE_PERMISSION,
    Action.CHANGE_CONTENT: MANAGE_PERMISSION,
}

#: An archived base still answers these.
_MANAGING = frozenset({Action.MANAGE, Action.CHANGE_CONTENT})
#: What a base that comes with an extension refuses to everyone.
_CHANGING = frozenset(
    {
        Action.WRITE_DRAFT,
        Action.SEE_DRAFT,
        Action.PUBLISH,
        Action.ACCEPT,
        Action.CHANGE_CONTENT,
    }
)
#: What a base that only workflows fill refuses to people and their assistants.
_WRITING = frozenset({Action.WRITE_DRAFT, Action.PUBLISH})

#: A run never manages a base.
_RUN_PERMISSIONS = frozenset({READ_PERMISSION, DRAFT_PERMISSION, PUBLISH_PERMISSION})


@dataclass(frozen=True, slots=True)
class BaseAccess:
    """The stored facts about a base that decide access to it."""

    base_id: str
    account_id: str
    audience: Audience
    archived: bool
    read_only: bool
    #: What an administrator allows workflows to do with it.
    workflow_read: bool = False
    workflow_update: bool = False
    #: Its cards come from another system, so that only workflows change them.
    workflow_only: bool = False
    #: Who is responsible for the content. Never consulted for a permission.
    owner_user_id: str | None = None

    @property
    def closed(self) -> bool:
        return self.audience is not Audience.ALL_EMPLOYEES


@dataclass(frozen=True, slots=True)
class AllowedScope:
    """A granted action on one base."""

    base_id: str
    account_id: str
    action: Action
    #: Reads of a closed base are recorded in the audit log.
    closed: bool


def _refuse(message: str, code: str) -> ServiceForbiddenError:
    return ServiceForbiddenError(message, payload={"error": message, "code": code})


def require_browser(scope: ScopeContext, code: str) -> None:
    """Refuse a credential of an assistant or a program, whatever access it was given: a
    person decides this and sees what it changes."""
    if is_token_scoped_principal(scope):
        raise _refuse("Only an administrator can change this, in the browser", code)


def opens_to_more(current: Audience, wanted: Audience) -> bool:
    """Whether people who cannot read the base now could read it afterwards."""
    return role_level(_LOWEST_READER[wanted]) < role_level(_LOWEST_READER[current])


def _not_found() -> ServiceNotFoundError:
    return ServiceNotFoundError(
        BASE_NOT_FOUND, payload={"error": BASE_NOT_FOUND, "code": "knowledge_base_not_found"}
    )


def require_knowledge_principal(scope: ScopeContext) -> None:
    """Refuse callers a base cannot be narrowed for: service accounts and limited tokens.

    A base belongs to the account, so such a caller would reach all company knowledge. A
    website key is the exception, because it names its bases.
    """
    if isinstance(scope, SiteScope):
        return
    if str(scope.principal_type or "").strip().lower() == "service_account":
        raise _refuse(
            "Service accounts cannot use knowledge bases",
            "knowledge_service_account_unsupported",
        )
    if scope.allowed_project_ids or scope.allowed_workflow_ids or scope.allowed_workspace_ids:
        raise _refuse(
            "A token limited to projects or workflows cannot use knowledge bases",
            "knowledge_token_restricted",
        )


def _role(scope: ScopeContext) -> str:
    role = str(scope.principal_type or "").strip().lower()
    return role if role_level(role) else VIEWER_ROLE


def _role_permissions(scope: ScopeContext) -> frozenset[str]:
    role = _role(scope)
    if role == ADMIN_ROLE:
        return frozenset(PERMISSIONS)
    return SYSTEM_ROLE_PERMISSIONS.get(role, frozenset())


def holds(scope: ScopeContext, permission: str) -> bool:
    """Whether the caller holds ``permission`` in this request.

    The middleware computes the role's permissions once per request, already cut to a
    token's scopes. A scope built outside a request falls back to the system role it
    names; the token check runs either way, so a token is never wider than its scopes.
    """
    if isinstance(scope, RunScope):
        # What a run may do is decided for each base, in `_authorize_run`.
        return permission in _RUN_PERMISSIONS
    if isinstance(scope, SiteScope):
        return permission == READ_PERMISSION
    granted = scope.permissions if scope.permissions is not None else _role_permissions(scope)
    if permission not in granted:
        return False
    if is_token_scoped_principal(scope):
        return token_grants_permission(PERMISSIONS[permission], scope.token_scopes)
    return True


def require_permission(scope: ScopeContext, permission: str) -> None:
    """Refuse a caller without ``permission``, telling a token's owner what to do."""
    require_knowledge_principal(scope)
    if holds(scope, permission):
        return
    if isinstance(scope, RunScope):
        raise _refuse("A workflow cannot do this", "knowledge_permission_missing")
    if is_token_scoped_principal(scope) and permission in _role_permissions(scope):
        raise _refuse(
            f"This connection has no '{permission}' access. Reconnect it and allow "
            "access to knowledge bases",
            "knowledge_scope_missing",
        )
    raise _refuse(f"Your role does not include '{permission}'", "knowledge_permission_missing")


def readable_audiences(scope: ScopeContext) -> frozenset[str]:
    """The audiences whose bases the caller's role reads, for lists and search."""
    if isinstance(scope, RunScope) and scope.run.restricted:
        return frozenset(audience.value for audience in Audience)
    if isinstance(scope, SiteScope) and scope.internal:
        return frozenset(audience.value for audience in Audience)
    if isinstance(scope, NamedBasesScope):
        return frozenset({Audience.ALL_EMPLOYEES.value})
    level = role_level(_role(scope))
    return frozenset(
        audience.value for audience, role in _LOWEST_READER.items() if level >= role_level(role)
    )


def owner_can_read(owner_role: str, audience: Audience) -> bool:
    """Whether a base's owner reads it; only a warning depends on the answer."""
    role = str(owner_role or "").strip().lower()
    return role_level(role if role_level(role) else VIEWER_ROLE) >= role_level(
        _LOWEST_READER[audience]
    )


def _authorize_run(scope: RunScope, base: BaseAccess | None, action: Action) -> AllowedScope:
    """The same question for a workflow. Whoever launched it plays no part."""
    if (
        base is None
        or str(base.account_id) != str(scope.account_id)
        or base.base_id not in scope.base_ids
    ):
        raise _not_found()
    if action in _MANAGING:
        raise _refuse("A workflow cannot change a knowledge base", "knowledge_permission_missing")
    if base.archived:
        message = "This knowledge base is archived"
        raise ServiceConflictError(
            message, payload={"error": message, "code": "knowledge_base_archived"}
        )
    use = "read" if action is Action.READ else "update"
    if not (base.workflow_read if use == "read" else base.workflow_update):
        raise _refuse(
            f"An administrator has not allowed workflows to {use} this knowledge base",
            f"knowledge_workflow_{use}_off",
        )
    if base.closed and not scope.run.restricted:
        # The step marks its run first (`enter_bases`), so the base was closed just now.
        raise _refuse(
            "This knowledge base was closed while the step was running. Run the step again",
            "knowledge_base_closed_meanwhile",
        )
    if use == "update" and base.read_only:
        raise _read_only()
    if not policies_allow(scope.run, base.base_id, use):
        raise _refuse(f"This workflow may not {use} this knowledge base", "knowledge_run_refused")
    return AllowedScope(base.base_id, str(base.account_id), action, closed=False)


def _authorize_site(scope: SiteScope, base: BaseAccess | None, action: Action) -> AllowedScope:
    """The same question for a website key. Every other base answers as if it did not exist,
    also one that was named and is archived now, or closed when visitors read with the key."""
    if (
        action is not Action.READ
        or base is None
        or str(base.account_id) != str(scope.account_id)
        or base.base_id not in scope.base_ids
        or (base.closed and not scope.internal)
        or base.archived
    ):
        raise _not_found()
    return AllowedScope(base.base_id, str(base.account_id), action, closed=base.closed)


def _read_only() -> ServiceForbiddenError:
    return _refuse(
        "This knowledge base comes with an extension and is read-only. Keep additions of your "
        "own in a base of the company",
        "knowledge_base_read_only",
    )


def workflow_only() -> ServiceForbiddenError:
    return _refuse(
        "Only workflows change the cards of this knowledge base, because its data comes from "
        "another system. Change it there, and the next run of the workflow brings it here",
        "knowledge_base_workflow_only",
    )


def authorize(scope: ScopeContext, base: BaseAccess | None, action: Action) -> AllowedScope:
    """Allow ``action`` on ``base`` or raise.

    ``base`` is the stored record, never something the client sent, and ``None`` when
    the ID matches nothing. A project or workflow named in the request plays no part.
    """
    if isinstance(scope, RunScope):
        return _authorize_run(scope, base, action)
    if isinstance(scope, SiteScope):
        return _authorize_site(scope, base, action)
    require_permission(scope, READ_PERMISSION)
    if (
        base is None
        or str(base.account_id) != str(scope.account_id)
        or base.audience.value not in readable_audiences(scope)
    ):
        raise _not_found()
    if base.archived and action not in _MANAGING:
        if not holds(scope, MANAGE_PERMISSION):
            raise _not_found()
        message = "This knowledge base is archived"
        raise ServiceConflictError(
            message, payload={"error": message, "code": "knowledge_base_archived"}
        )
    if action is not Action.READ:
        require_permission(scope, _ACTION_PERMISSIONS[action])
    if base.read_only and action in _CHANGING:
        raise _read_only()
    if base.workflow_only and action in _WRITING:
        raise workflow_only()
    return AllowedScope(
        base_id=base.base_id,
        account_id=str(base.account_id),
        action=action,
        closed=base.closed,
    )


__all__ = [
    "DRAFT_PERMISSION",
    "MANAGE_PERMISSION",
    "PUBLISH_PERMISSION",
    "READ_PERMISSION",
    "Action",
    "AllowedScope",
    "Audience",
    "BaseAccess",
    "authorize",
    "holds",
    "opens_to_more",
    "owner_can_read",
    "readable_audiences",
    "require_browser",
    "require_knowledge_principal",
    "require_permission",
    "workflow_only",
]
