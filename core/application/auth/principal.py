"""Principal inspection — pure functions, no DB or Request dependency."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.auth.scope_contracts import EXACT_ONLY_SCOPES, scope_granted


class ResolvedPrincipal(BaseModel):
    """Normalized principal that every auth source resolves to.

    Session users, PATs, machine tokens, and optional external resolvers all
    produce this same shape so downstream code never inspects raw dicts.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = ""
    username: str = ""
    email: str = ""
    display_name: str = ""
    is_active: bool = True
    roles: list[str] = Field(default_factory=list)
    scopes: list[str] = Field(default_factory=list)
    auth_source: str = ""  # one of TOKEN_SCOPED_ / ROLE_AUTHORIZED_AUTH_SOURCES
    principal_type: str = "user"  # "user", "service_account"
    account_id: str = DEFAULT_ACCOUNT_ID
    account_ids: list[str] = Field(default_factory=list)
    account_memberships: list[dict[str, Any]] = Field(default_factory=list)
    workspace_id: str | None = None
    allowed_workspace_ids: list[str] = Field(default_factory=list)
    allowed_project_ids: list[str] = Field(default_factory=list)
    allowed_workflow_ids: list[str] = Field(default_factory=list)
    service_account_id: str = ""
    service_account_key: str = ""
    expires_at: datetime | None = None
    must_change_password: bool = False
    timezone: str = ""
    locale: str = ""
    # ADR 0047 decision 12: the grant behind an ``auth_source="oauth"`` principal.
    oauth_grant_id: str = ""
    oauth_client_id: str = ""
    oauth_resource: str = ""

    def to_scope_dict(self) -> dict[str, Any]:
        """Return a dict suitable for ``scope_from_principal``."""
        return self.model_dump()


#: Auth sources whose stored scopes are the trust basis downstream (ADR 0047 decision 12).
#: Every check that decides "authorized by scopes or by role" goes through
#: :func:`is_token_scoped_principal`; no other module may hold its own copy of this set.
TOKEN_SCOPED_AUTH_SOURCES: frozenset[str] = frozenset({"pat", "machine", "token", "oauth"})
#: Auth sources authorized by the principal's live role. Every ``auth_source`` value
#: assigned in ``core/`` must be in exactly one of the two sets; a guard test fails on
#: an unclassified one instead of letting it silently receive role authority.
ROLE_AUTHORIZED_AUTH_SOURCES: frozenset[str] = frozenset(
    {"", "local", "external", "mcp_dev", "project_connection", "oauth_callback"}
)


def is_token_scoped_principal(principal: Any) -> bool:
    """Whether ``principal`` is authorized by its stored scopes rather than its role.

    PAT, machine-token, generic token, OAuth and service-account principals are;
    interactive sessions and external identities are authorized by role. Accepts a
    principal dict or an object with ``auth_source`` / ``principal_type`` attributes
    (``ScopeContext``, ``ResolvedPrincipal``).
    """
    if principal is None:
        return False
    if isinstance(principal, dict):
        auth_source = principal.get("auth_source")
        principal_type = principal.get("principal_type")
    else:
        auth_source = getattr(principal, "auth_source", "")
        principal_type = getattr(principal, "principal_type", "")
    normalized_source = str(auth_source or "").strip().lower()
    normalized_type = str(principal_type or "").strip().lower()
    return normalized_source in TOKEN_SCOPED_AUTH_SOURCES or normalized_type == "service_account"


_ROLE_LEVELS = {
    "viewer": 1,
    "operator": 2,
    "admin": 3,
}

_PRINCIPAL_TYPE_ROLE_MAP = {
    "viewer": "viewer",
    "user": "viewer",
    "operator": "operator",
    "service_account": "operator",
    "admin": "admin",
    "system_actor": "admin",
}

_VIEWER_SCOPE_CEILING = frozenset(
    {
        "read:*",
        "jobs.read",
        "projects.read",
        "workflows.read",
        "registry.read",
        "reports.read",
        "notify.read",
    }
)
_OPERATOR_SCOPE_CEILING = frozenset(
    {
        *_VIEWER_SCOPE_CEILING,
        "command:*",
        "jobs.write",
        "projects.write",
        "workflows.write",
        "reports.write",
    }
)


def principal_type_role(principal_type: str | None) -> str:
    normalized = str(principal_type or "").strip().lower()
    return _PRINCIPAL_TYPE_ROLE_MAP.get(normalized, "")


def principal_type_has_minimum_role(principal_type: str | None, minimum_role: str) -> bool:
    required = str(minimum_role or "").strip().lower()
    if required not in _ROLE_LEVELS:
        return False
    actual = principal_type_role(principal_type)
    if not actual:
        return False
    return _ROLE_LEVELS[actual] >= _ROLE_LEVELS[required]


def roles_intersect(actual: list[str], required: set[str]) -> bool:
    if not required:
        return True
    return bool({str(role or "").strip().lower() for role in (actual or [])}.intersection(required))


def principal_account_id(user: dict | None) -> str:
    if not isinstance(user, dict):
        return DEFAULT_ACCOUNT_ID
    return str(user.get("account_id") or DEFAULT_ACCOUNT_ID).strip() or DEFAULT_ACCOUNT_ID


def coerce_optional_uuid(value: Any) -> str | None:
    normalized = str(value or "").strip()
    if not normalized:
        return None
    return normalized


def coerce_optional_workspace_id(value: Any) -> str | None:
    return coerce_optional_uuid(value)


def coerce_optional_project_id(value: Any) -> str | None:
    return coerce_optional_uuid(value)


def coerce_optional_workflow_id(value: Any) -> str | None:
    normalized = str(value or "").strip()
    return normalized or None


def principal_allowed_workspace_ids(user: dict | None) -> set[str]:
    if not isinstance(user, dict):
        return set()
    return {
        workspace_id
        for workspace_id in (
            coerce_optional_workspace_id(item) for item in (user.get("allowed_workspace_ids") or [])
        )
        if workspace_id
    }


def principal_allowed_project_ids(user: dict | None) -> set[str]:
    if not isinstance(user, dict):
        return set()
    allowed: set[str] = set()
    for item in user.get("allowed_project_ids") or []:
        normalized = coerce_optional_project_id(item)
        if normalized is not None:
            allowed.add(normalized)
    return allowed


def principal_allowed_workflow_ids(user: dict | None) -> set[str]:
    if not isinstance(user, dict):
        return set()
    return {
        workflow_id
        for workflow_id in (
            coerce_optional_workflow_id(item) for item in (user.get("allowed_workflow_ids") or [])
        )
        if workflow_id
    }


def principal_scopes(user: dict | None) -> set[str]:
    if not isinstance(user, dict):
        return set()
    return {
        str(scope or "").strip().lower()
        for scope in (user.get("scopes") or [])
        if str(scope or "").strip()
    }


def principal_has_required_scopes(
    user: dict | None,
    required_scopes: list[str] | set[str] | tuple[str, ...],
    *,
    require_all: bool = False,
) -> bool:
    needed = [
        str(item or "").strip().lower()
        for item in (required_scopes or [])
        if str(item or "").strip()
    ]
    if not needed:
        return True
    scopes = principal_scopes(user)
    if not scopes:
        return False
    if require_all:
        return all(scope_granted(scopes, scope) for scope in needed)
    return any(scope_granted(scopes, scope) for scope in needed)


class PatIssuanceForbiddenError(PermissionError):
    """The token owner or issuing credential is no longer eligible."""


class TokenAuthorityError(ValueError):
    """Raised when a requested token grant exceeds the caller's own authority.

    Carries an HTTP status (403) so route handlers can translate it into a
    Forbidden response without leaking which specific value was rejected beyond
    the safe category message.
    """

    status_code: int = 403


def _normalized_requested_scopes(scopes: list[str] | None) -> list[str]:
    return [
        str(scope or "").strip().lower() for scope in (scopes or []) if str(scope or "").strip()
    ]


def _caller_is_admin(caller: dict | None) -> bool:
    if not isinstance(caller, dict):
        return False
    if "admin:all" in principal_scopes(caller):
        return True
    roles = {str(role or "").strip().lower() for role in (caller.get("roles") or [])}
    if _caller_is_scope_restricted(caller):
        # A PAT keeps its owner's roles, but its scopes are its authority: an admin's
        # token without admin:all must not mint one that has it.
        return "system_actor" in roles
    return bool(roles.intersection({"admin", "system_actor"}))


def _caller_is_scope_restricted(caller: dict | None) -> bool:
    """Whether the caller's persisted scopes are the trust basis downstream.

    PAT, machine-token, and service-account principals are authorized by their
    stored scope set (see ``auth_http_runtime._principal_requires_http_scopes``).
    Interactive session / external users are authorized by *role* and carry no
    meaningful scope list, so scope-subset enforcement does not apply to them
    beyond the admin carve-out handled separately.
    """
    return is_token_scoped_principal(caller)


def _caller_has_project_limit(caller: dict | None) -> bool:
    """Whether the caller is a person (not a token) whose projects a stored limit sets.

    The auth middleware puts ``project_permissions`` on such a person only.
    """
    return (
        isinstance(caller, dict)
        and isinstance(caller.get("project_permissions"), dict)
        and not _caller_is_scope_restricted(caller)
    )


def _caller_role_scope_ceiling(caller: dict | None) -> set[str]:
    if not isinstance(caller, dict):
        return set()
    roles = {str(role or "").strip().lower() for role in (caller.get("roles") or [])}
    principal_role = principal_type_role(str(caller.get("principal_type") or ""))
    if principal_role:
        roles.add(principal_role)
    if "operator" in roles:
        return set(_OPERATOR_SCOPE_CEILING)
    return set(_VIEWER_SCOPE_CEILING)


def enforce_token_scope_within_caller_authority(
    caller: dict | None,
    *,
    requested_scopes: list[str] | None,
    requested_project_ids: list[str] | None,
    requested_workflow_ids: list[str] | None,
) -> None:
    """Reject token issuance that would exceed the caller principal's authority.

    A token (PAT, service account, or machine token) must never be broader than
    the principal minting it. This enforces subset/intersection semantics:

    * **Scopes** — an ``admin`` (or ``admin:all``-bearing) caller may grant any
      scope, with one exception: a token hands out an exact-only scope
      (``secrets:write``, ``secrets:bind``) only when it holds that scope itself.
      ``admin:all`` does not grant those scopes (ADR 0057), so it cannot issue
      them either; an administrator signed in interactively can. A
      *scope-restricted* caller (PAT / machine token / service account,
      whose persisted scopes are the downstream trust basis) may only grant
      scopes it effectively holds: every requested scope must pass
      :func:`scope_granted` against the caller's own scope set (so wildcard
      holders grant within their reach, a narrow caller cannot widen).
      Interactive session/external users are bounded by a role-derived scope
      ceiling: viewers can mint read-only PATs, operators can mint read-only
      and generic ``command:*`` PATs, and admins can grant freely. Special
      machine/admin scopes such as ``admin:all``, ``mcp:use``, ``agent:*``, and
      ``notify:dispatch`` require an admin or a scope-restricted caller that
      already holds them.
    * **allowed_project_ids / allowed_workflow_ids** — an *empty* caller
      allowlist means the caller is unrestricted on that axis and may set any
      value (this is the privileged/admin carve-out, since admins carry empty
      allowlists). A *restricted* caller may only narrow, never widen: every
      requested id must be in the caller's allowlist, and the caller may not
      mint an unrestricted token (empty requested allowlist) on an axis where it
      is itself restricted.

    Raises :class:`TokenAuthorityError` (HTTP 403) on any violation. A caller of
    ``None`` is treated as having no authority and may grant nothing.
    """
    is_admin = _caller_is_admin(caller)

    if _caller_is_scope_restricted(caller):
        missing = EXACT_ONLY_SCOPES - principal_scopes(caller)
        if missing.intersection(_normalized_requested_scopes(requested_scopes)):
            raise TokenAuthorityError("Requested scopes exceed the caller's authority")

    if not is_admin and _caller_is_scope_restricted(caller):
        caller_scopes = principal_scopes(caller)
        for scope in _normalized_requested_scopes(requested_scopes):
            if not scope_granted(caller_scopes, scope):
                raise TokenAuthorityError("Requested scopes exceed the caller's authority")
    elif not is_admin:
        caller_scopes = _caller_role_scope_ceiling(caller)
        for scope in _normalized_requested_scopes(requested_scopes):
            if not scope_granted(caller_scopes, scope):
                raise TokenAuthorityError("Requested scopes exceed the caller's role authority")

    caller_projects = principal_allowed_project_ids(caller)
    if caller_projects:
        requested_projects = {
            normalized
            for normalized in (
                coerce_optional_project_id(item) for item in (requested_project_ids or [])
            )
            if normalized is not None
        }
        # A person limited to chosen projects (ADR 0076 section 8) may mint a token
        # without a project list: every request it makes reaches only the projects
        # both it and its owner reach, read again on each request, so it follows the
        # owner's limit as the limit changes. A list it names must stay inside.
        follows_owner_limit = not requested_projects and _caller_has_project_limit(caller)
        if not follows_owner_limit and (
            not requested_projects or not requested_projects.issubset(caller_projects)
        ):
            raise TokenAuthorityError("Requested project allowlist exceeds the caller's authority")

    caller_workflows = principal_allowed_workflow_ids(caller)
    if caller_workflows:
        requested_workflows = {
            normalized
            for normalized in (
                coerce_optional_workflow_id(item) for item in (requested_workflow_ids or [])
            )
            if normalized is not None
        }
        if not requested_workflows or not requested_workflows.issubset(caller_workflows):
            raise TokenAuthorityError("Requested workflow allowlist exceeds the caller's authority")


def _aware_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def enforce_token_lifetime_within_caller(
    caller: dict | None, *, requested_expires_at: datetime | None
) -> None:
    """Reject a token that would outlive the token minting it.

    Scope-subset checks bound *what* a minted token may do; this bounds *how long*.
    A PAT or machine-token caller with an expiry may only mint tokens that expire
    no later than itself, so a short-lived token cannot renew itself indefinitely.
    ``requested_expires_at=None`` asks for a token that never expires. Interactive
    session callers and non-expiring tokens are not bounded here.
    """
    if not _caller_is_scope_restricted(caller):
        return
    caller_expires_at = _aware_datetime((caller or {}).get("expires_at"))
    if caller_expires_at is None:
        return
    requested = _aware_datetime(requested_expires_at)
    if requested is None or requested > caller_expires_at:
        raise TokenAuthorityError("Requested expiry exceeds the caller's token lifetime")


#: Auth sources that never speak for one person, whatever ``id`` they carry.
_NON_PERSONAL_AUTH_SOURCES: frozenset[str] = frozenset(
    {"machine", "mcp_dev", "project_connection", "oauth_callback"}
)
_NON_PERSONAL_PRINCIPAL_TYPES: frozenset[str] = frozenset({"service_account", "system_actor"})


def principal_user_id(user: dict | None) -> str | None:
    """The ``users.id`` of the person behind a principal, or ``None``.

    A session, a personal access token and an OAuth grant of a person carry the
    person's id. A service account, a machine token, the system actor and a
    callback or connection identity never do, whatever ``id`` they hold. An id that
    is not a UUID is not a user id.
    """
    if not isinstance(user, dict):
        return None
    if str(user.get("principal_type") or "").strip().lower() in _NON_PERSONAL_PRINCIPAL_TYPES:
        return None
    if str(user.get("auth_source") or "").strip().lower() in _NON_PERSONAL_AUTH_SOURCES:
        return None
    raw_id = str(user.get("id") or "").strip()
    try:
        return str(uuid.UUID(raw_id)) if raw_id else None
    except ValueError:
        return None


def is_machine_principal(user: dict | None) -> bool:
    if not isinstance(user, dict):
        return False
    source = str(user.get("auth_source") or "").strip().lower()
    principal_type = str(user.get("principal_type") or "").strip().lower()
    return source == "machine" or principal_type == "service_account"
