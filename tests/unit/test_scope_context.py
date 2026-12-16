from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import pytest

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.auth.principal import (
    ROLE_AUTHORIZED_AUTH_SOURCES,
    TOKEN_SCOPED_AUTH_SOURCES,
    ResolvedPrincipal,
)
from core.application.management.scope import (
    normalize_scope,
    scope_from_principal,
    scope_from_state,
)


def test_scope_from_principal_preserves_single_account_default():
    scope = scope_from_principal(None)

    assert scope.account_id == DEFAULT_ACCOUNT_ID
    assert scope.actor_id == "system"
    assert scope.principal_type == "system_actor"


def test_scope_from_state_normalizes_project_and_workflow_identifiers():
    scope = scope_from_state(
        {
            "account_id": "acc_42",
            "project_id": "7",
            "selected_workflow": "wf-review",
            "actor_username": "alice",
            "principal_type": "user",
        }
    )

    assert scope.account_id == "acc_42"
    assert scope.project_id == "7"
    assert scope.workflow_id == "wf-review"
    assert scope.actor_id == "alice"
    assert scope.principal_type == "user"


def test_normalize_scope_overrides_project_without_losing_account():
    scope = normalize_scope({"account_id": "acc_99", "project_id": 3}, project_id="11")

    assert scope.account_id == "acc_99"
    assert scope.project_id == "11"


def test_scope_from_principal_maps_interactive_roles_to_role_aware_principal_type():
    cases = [
        ("admin", ["admin"]),
        ("operator", ["operator"]),
        ("viewer", ["viewer"]),
    ]

    for expected, roles in cases:
        scope = scope_from_principal(
            {
                "username": f"{expected}@example.com",
                "roles": roles,
                "auth_source": "local",
                "account_id": "acc_roles",
            }
        )

        assert scope.account_id == "acc_roles"
        assert scope.actor_id == f"{expected}@example.com"
        assert scope.principal_type == expected


def _principal(auth_source: str, *scopes: str, **fields) -> dict:
    """What an authenticated request carries as ``request.state.auth_user``."""
    return ResolvedPrincipal(
        username="admin@example.com",
        roles=["admin"],
        scopes=list(scopes),
        auth_source=auth_source,
        **fields,
    ).to_scope_dict()


@pytest.mark.parametrize("auth_source", sorted(TOKEN_SCOPED_AUTH_SOURCES))
def test_a_token_principal_carries_its_own_scopes(auth_source):
    scope = scope_from_principal(
        _principal(auth_source, "Admin:All", "secrets:write"), project_id="p-1"
    )

    assert scope.token_scopes == {"admin:all", "secrets:write"}
    # Services normalize the scope again; the token's scopes survive it.
    assert normalize_scope(scope, project_id="p-2").token_scopes == scope.token_scopes


def test_a_service_account_carries_its_scopes_whatever_its_auth_source():
    scope = scope_from_principal(_principal("", "projects.write", principal_type="service_account"))

    assert scope.principal_type == "service_account"
    assert scope.token_scopes == {"projects.write"}


@pytest.mark.parametrize("auth_source", sorted(ROLE_AUTHORIZED_AUTH_SOURCES))
def test_a_role_authorized_principal_never_carries_token_scopes(auth_source):
    """A session is authorized by role even when its principal lists scopes."""
    scope = scope_from_principal(_principal(auth_source, "read:*", "secrets:write"))

    assert scope.principal_type == "admin"
    assert scope.token_scopes == frozenset()
