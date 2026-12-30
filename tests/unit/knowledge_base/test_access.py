"""ADR 0086 §2: who may read, draft, publish and manage a knowledge base."""

from __future__ import annotations

from dataclasses import replace

import pytest

from core.application.auth.agent_access_presets import (
    AGENT_ACCESS_PRESETS,
    OPERATIONAL_SCOPES,
    role_preset_scopes,
)
from core.application.auth.effective_permissions import effective_permissions
from core.application.auth.permissions import (
    ALL_PERMISSION_KEYS,
    PERMISSIONS,
    SYSTEM_ROLE_PERMISSIONS,
    token_grants_permission,
)
from core.application.auth.principal import (
    TokenAuthorityError,
    enforce_token_scope_within_caller_authority,
    principal_has_required_scopes,
)
from core.application.auth.route_permissions import route_permission
from core.application.knowledge_base.access import (
    Action,
    Audience,
    BaseAccess,
    authorize,
    owner_can_read,
    readable_audiences,
    require_knowledge_principal,
)
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceNotFoundError,
)
from core.application.management.scope import scope_from_principal

ACCOUNT = "00000000-0000-0000-0000-000000000001"
OTHER_ACCOUNT = "00000000-0000-0000-0000-000000000002"
SECRET_NAME = "Purchase prices"
ROLES = ("viewer", "operator", "admin")


def scope_for(role: str, *, source: str = "local", scopes: list[str] | None = None, **extra):
    """The scope the auth middleware would build for this principal."""
    principal = {
        "id": f"{role}-id",
        "username": f"{role}-name",
        "roles": [role],
        "auth_source": source,
        "principal_type": "user",
        "account_id": ACCOUNT,
        "scopes": scopes or [],
        **extra,
    }
    granted = effective_permissions(principal, role_permissions=SYSTEM_ROLE_PERMISSIONS)
    if granted.role_based:
        principal["permissions"] = sorted(granted.permissions)
    return scope_from_principal(principal)


def base(audience: Audience = Audience.ADMINISTRATORS, **changes) -> BaseAccess:
    record = BaseAccess(
        base_id="11111111-1111-1111-1111-111111111111",
        account_id=ACCOUNT,
        audience=audience,
        archived=False,
        read_only=False,
    )
    return replace(record, **changes)


@pytest.mark.parametrize(
    ("role", "audience", "allowed"),
    [
        ("viewer", Audience.ALL_EMPLOYEES, True),
        ("viewer", Audience.OPERATORS, False),
        ("viewer", Audience.ADMINISTRATORS, False),
        ("operator", Audience.ALL_EMPLOYEES, True),
        ("operator", Audience.OPERATORS, True),
        ("operator", Audience.ADMINISTRATORS, False),
        ("admin", Audience.ALL_EMPLOYEES, True),
        ("admin", Audience.OPERATORS, True),
        ("admin", Audience.ADMINISTRATORS, True),
    ],
)
@pytest.mark.parametrize("source", ["local", "external", "pat", "oauth"])
def test_direct_read_audiences(role, audience, allowed, source) -> None:
    scope = scope_for(role, source=source, scopes=["knowledge.read"])

    assert (audience.value in readable_audiences(scope)) is allowed
    if allowed:
        granted = authorize(scope, base(audience), Action.READ)
        assert granted.base_id == base().base_id
        assert granted.closed is (audience is not Audience.ALL_EMPLOYEES)
    else:
        with pytest.raises(ServiceNotFoundError):
            authorize(scope, base(audience), Action.READ)


def test_an_unknown_audience_is_closed_to_everyone_but_administrators() -> None:
    assert readable_audiences(scope_for("viewer")) == {"all_employees"}
    with pytest.raises(ValueError):
        Audience("everybody")


@pytest.mark.parametrize("role", ["viewer", "operator"])
def test_closing_a_base_takes_effect_on_the_next_call(role) -> None:
    scope = scope_for(role)
    opened = base(Audience.ALL_EMPLOYEES)
    authorize(scope, opened, Action.READ)

    with pytest.raises(ServiceNotFoundError):
        authorize(scope, replace(opened, audience=Audience.ADMINISTRATORS), Action.READ)


def test_a_refusal_does_not_reveal_that_a_closed_base_exists() -> None:
    scope = scope_for("viewer")

    with pytest.raises(ServiceNotFoundError) as closed:
        authorize(scope, base(Audience.ADMINISTRATORS), Action.READ)
    with pytest.raises(ServiceNotFoundError) as missing:
        authorize(scope, None, Action.READ)
    with pytest.raises(ServiceNotFoundError) as foreign:
        authorize(scope, base(Audience.ALL_EMPLOYEES, account_id=OTHER_ACCOUNT), Action.READ)

    assert closed.value.payload == missing.value.payload == foreign.value.payload
    assert SECRET_NAME not in str(closed.value.payload)


@pytest.mark.parametrize("action", list(Action))
def test_another_accounts_base_is_not_found_even_for_an_administrator(action) -> None:
    with pytest.raises(ServiceNotFoundError):
        authorize(scope_for("admin"), base(account_id=OTHER_ACCOUNT), action)


@pytest.mark.parametrize(
    ("role", "allowed"),
    [
        ("viewer", {Action.READ}),
        ("operator", {Action.READ, Action.WRITE_DRAFT, Action.SEE_DRAFT}),
        ("admin", set(Action)),
    ],
)
def test_each_role_has_its_actions_on_a_base_it_reads(role, allowed) -> None:
    for action in Action:
        if action in allowed:
            assert authorize(scope_for(role), base(Audience.ALL_EMPLOYEES), action)
        else:
            with pytest.raises(ServiceForbiddenError):
                authorize(scope_for(role), base(Audience.ALL_EMPLOYEES), action)


def test_an_operator_cannot_draft_into_a_base_it_cannot_read() -> None:
    with pytest.raises(ServiceNotFoundError):
        authorize(scope_for("operator"), base(Audience.ADMINISTRATORS), Action.WRITE_DRAFT)


def test_base_owner_does_not_inherit_publish() -> None:
    owned = base(Audience.OPERATORS, owner_user_id="operator-id")

    assert authorize(scope_for("operator"), owned, Action.WRITE_DRAFT)
    with pytest.raises(ServiceForbiddenError):
        authorize(scope_for("operator"), owned, Action.PUBLISH)
    assert authorize(scope_for("admin"), owned, Action.PUBLISH)
    handed_over = replace(owned, owner_user_id="admin-id")
    with pytest.raises(ServiceForbiddenError):
        authorize(scope_for("operator"), handed_over, Action.PUBLISH)


@pytest.mark.parametrize(
    ("role", "audience", "expected"),
    [
        ("viewer", Audience.OPERATORS, False),
        ("operator", Audience.ADMINISTRATORS, False),
        ("operator", Audience.OPERATORS, True),
        ("admin", Audience.ADMINISTRATORS, True),
        ("", Audience.ALL_EMPLOYEES, True),
    ],
)
def test_an_owner_who_cannot_read_the_base_is_reported(role, audience, expected) -> None:
    assert owner_can_read(role, audience) is expected


# --- tokens -----------------------------------------------------------------------


def test_token_with_only_knowledge_read_reads_and_does_nothing_else() -> None:
    scope = scope_for("admin", source="pat", scopes=["knowledge.read"])

    assert authorize(scope, base(Audience.ADMINISTRATORS), Action.READ)
    for action in (Action.WRITE_DRAFT, Action.PUBLISH, Action.MANAGE):
        with pytest.raises(ServiceForbiddenError):
            authorize(scope, base(), action)


def test_a_token_never_exceeds_its_owner() -> None:
    scope = scope_for("viewer", source="pat", scopes=["admin:all", "knowledge.publish"])

    with pytest.raises(ServiceNotFoundError):
        authorize(scope, base(Audience.OPERATORS), Action.READ)
    with pytest.raises(ServiceForbiddenError):
        authorize(scope, base(Audience.ALL_EMPLOYEES), Action.PUBLISH)


def test_a_token_without_a_knowledge_scope_is_told_to_reconnect() -> None:
    old_operational = [scope for scope in OPERATIONAL_SCOPES if not scope.startswith("knowledge.")]

    with pytest.raises(ServiceForbiddenError) as refused:
        authorize(
            scope_for("admin", source="oauth", scopes=old_operational),
            base(Audience.ALL_EMPLOYEES),
            Action.READ,
        )

    assert refused.value.payload["code"] == "knowledge_scope_missing"
    assert "reconnect" in refused.value.payload["error"].lower()


@pytest.mark.parametrize(
    ("scopes", "allowed"),
    [
        (["read:*"], {Action.READ}),
        (["read:*", "command:*"], {Action.READ, Action.WRITE_DRAFT, Action.SEE_DRAFT}),
        (
            ["admin:all"],
            {
                Action.READ,
                Action.WRITE_DRAFT,
                Action.SEE_DRAFT,
                Action.MANAGE,
                Action.CHANGE_CONTENT,
            },
        ),
        (["knowledge:*"], {Action.READ, Action.WRITE_DRAFT, Action.SEE_DRAFT}),
        (["knowledge.read", "knowledge.publish"], {Action.READ, Action.PUBLISH, Action.ACCEPT}),
    ],
)
def test_an_administrators_token_by_scope(scopes, allowed) -> None:
    scope = scope_for("admin", source="pat", scopes=scopes)

    for action in Action:
        if action in allowed:
            assert authorize(scope, base(), action)
        else:
            with pytest.raises(ServiceForbiddenError):
                authorize(scope, base(), action)


def test_no_preset_and_no_wildcard_lets_an_assistant_publish() -> None:
    for preset in AGENT_ACCESS_PRESETS:
        assert "knowledge.publish" not in preset.scopes
        scope = scope_for("admin", source="oauth", scopes=list(preset.scopes))
        with pytest.raises(ServiceForbiddenError):
            authorize(scope, base(), Action.PUBLISH)
    assert "knowledge.publish" not in role_preset_scopes(ALL_PERMISSION_KEYS)
    assert {"knowledge.read", "knowledge.draft"} <= set(OPERATIONAL_SCOPES)


def test_an_admin_token_cannot_mint_a_publishing_token() -> None:
    caller = {"auth_source": "pat", "roles": ["admin"], "scopes": ["admin:all"]}

    with pytest.raises(TokenAuthorityError):
        enforce_token_scope_within_caller_authority(
            caller,
            requested_scopes=["knowledge.publish"],
            requested_project_ids=[],
            requested_workflow_ids=[],
        )


@pytest.mark.parametrize(
    ("role", "scope", "allowed"),
    [
        ("viewer", "knowledge.read", True),
        ("viewer", "knowledge.draft", False),
        ("operator", "knowledge.draft", True),
        ("operator", "knowledge.publish", False),
        ("admin", "knowledge.publish", True),
    ],
)
def test_a_person_mints_knowledge_scopes_up_to_their_role(role, scope, allowed) -> None:
    def mint() -> None:
        enforce_token_scope_within_caller_authority(
            {"auth_source": "local", "roles": [role]},
            requested_scopes=[scope],
            requested_project_ids=[],
            requested_workflow_ids=[],
        )

    if allowed:
        mint()
    else:
        with pytest.raises(TokenAuthorityError):
            mint()


@pytest.mark.parametrize(
    "restriction",
    [
        {"allowed_project_ids": ["22222222-2222-2222-2222-222222222222"]},
        {"allowed_workflow_ids": ["wf-1"]},
        {"allowed_workspace_ids": ["33333333-3333-3333-3333-333333333333"]},
    ],
)
def test_a_token_limited_to_projects_or_workflows_is_refused(restriction) -> None:
    scope = scope_for("admin", source="pat", scopes=["admin:all"], **restriction)

    with pytest.raises(ServiceForbiddenError) as refused:
        authorize(scope, base(Audience.ALL_EMPLOYEES), Action.READ)

    assert refused.value.payload["code"] == "knowledge_token_restricted"


def test_a_service_account_is_refused() -> None:
    scope = scope_for(
        "admin", source="machine", scopes=["admin:all"], principal_type="service_account"
    )

    with pytest.raises(ServiceForbiddenError) as refused:
        require_knowledge_principal(scope)

    assert refused.value.payload["code"] == "knowledge_service_account_unsupported"


@pytest.mark.parametrize("field", ["project_id", "workflow_id"])
def test_a_project_or_workflow_in_the_request_does_not_widen_access(field) -> None:
    scope = scope_for("viewer").model_copy(update={field: "44444444-4444-4444-4444-444444444444"})

    with pytest.raises(ServiceNotFoundError):
        authorize(scope, base(Audience.OPERATORS), Action.READ)


# --- state of the base ------------------------------------------------------------


@pytest.mark.parametrize("action", [Action.READ, Action.WRITE_DRAFT, Action.PUBLISH])
def test_an_archived_base_is_closed_to_reading_and_writing(action) -> None:
    with pytest.raises(ServiceConflictError) as refused:
        authorize(scope_for("admin"), base(archived=True), action)

    assert refused.value.payload["code"] == "knowledge_base_archived"
    assert authorize(scope_for("admin"), base(archived=True), Action.MANAGE)


def test_an_archived_base_is_not_found_for_those_who_do_not_manage_it() -> None:
    with pytest.raises(ServiceNotFoundError):
        authorize(scope_for("operator"), base(Audience.ALL_EMPLOYEES, archived=True), Action.READ)


@pytest.mark.parametrize(
    "action", [Action.WRITE_DRAFT, Action.PUBLISH, Action.SEE_DRAFT, Action.ACCEPT]
)
def test_a_read_only_base_refuses_changes(action) -> None:
    with pytest.raises(ServiceForbiddenError) as refused:
        authorize(scope_for("admin"), base(read_only=True), action)

    assert refused.value.payload["code"] == "knowledge_base_read_only"


@pytest.mark.parametrize(
    ("action", "allowed"),
    [(item, item not in {Action.WRITE_DRAFT, Action.PUBLISH}) for item in Action],
)
def test_a_base_of_another_system_refuses_only_the_writing_of_cards(action, allowed) -> None:
    record = base(workflow_update=True, workflow_only=True)
    if allowed:
        assert authorize(scope_for("admin"), record, action)
        return
    with pytest.raises(ServiceForbiddenError) as refused:
        authorize(scope_for("admin"), record, action)
    assert refused.value.payload["code"] == "knowledge_base_workflow_only"


# --- the HTTP boundary --------------------------------------------------------------

BASE_PATH = "/api/knowledge-bases/11111111-1111-1111-1111-111111111111"
CARD_PATH = f"{BASE_PATH}/cards/22222222-2222-2222-2222-222222222222"
DRAFT_PATH = f"{BASE_PATH}/drafts/33333333-3333-3333-3333-333333333333"
KNOWLEDGE_ROUTES = [
    ("GET", "/api/knowledge-bases", "knowledge.read"),
    ("POST", "/api/knowledge-bases/search", "knowledge.read"),
    ("GET", BASE_PATH, "knowledge.read"),
    ("GET", f"{BASE_PATH}/cards", "knowledge.read"),
    ("GET", CARD_PATH, "knowledge.read"),
    ("GET", f"{BASE_PATH}/export", "knowledge.read"),
    ("POST", f"{CARD_PATH}/report", "knowledge.read"),
    ("GET", f"{BASE_PATH}/drafts", "knowledge.draft"),
    ("GET", DRAFT_PATH, "knowledge.draft"),
    ("GET", f"{CARD_PATH}/revisions", "knowledge.draft"),
    ("POST", f"{BASE_PATH}/drafts", "knowledge.draft"),
    ("POST", DRAFT_PATH, "knowledge.draft"),
    ("POST", f"{DRAFT_PATH}/submit", "knowledge.draft"),
    ("POST", f"{DRAFT_PATH}/discard", "knowledge.draft"),
    ("POST", f"{DRAFT_PATH}/remove-cards", "knowledge.draft"),
    ("POST", f"{DRAFT_PATH}/return", "knowledge.publish"),
    ("POST", f"{DRAFT_PATH}/publish", "knowledge.publish"),
    ("POST", f"{BASE_PATH}/publish", "knowledge.publish"),
    ("POST", f"{CARD_PATH}/unpublish", "knowledge.publish"),
    ("POST", f"{CARD_PATH}/restore", "knowledge.publish"),
    ("POST", "/api/knowledge-bases", "knowledge.manage"),
    ("PATCH", BASE_PATH, "knowledge.manage"),
    ("DELETE", BASE_PATH, "knowledge.manage"),
    ("DELETE", CARD_PATH, "knowledge.manage"),
    ("POST", f"{BASE_PATH}/archive", "knowledge.manage"),
    ("POST", "/api/knowledge-bases/unanswered/dismiss", "knowledge.manage"),
    ("GET", "/api/knowledge-bases/queue-counts", "knowledge.manage"),
    ("GET", "/api/knowledge-bases/structure", "knowledge.manage"),
    ("GET", "/api/knowledge-bases/review", "knowledge.manage"),
    ("GET", "/api/knowledge-bases/unanswered", "knowledge.manage"),
    ("GET", f"{BASE_PATH}/workflow-access", "knowledge.manage"),
    ("PUT", f"{BASE_PATH}/workflow-access", "knowledge.manage"),
    ("GET", f"{CARD_PATH}/runs", "knowledge.manage"),
    ("GET", f"{BASE_PATH}/link-targets", "knowledge.read"),
    ("POST", f"{BASE_PATH}/drafts/d1/relation-kinds/k1", "knowledge.manage"),
    ("GET", "/api/knowledge-bases/relation-kinds", "knowledge.read"),
    ("GET", "/api/knowledge-bases/sites", "knowledge.manage"),
    ("POST", "/api/knowledge-bases/sites", "knowledge.manage"),
    ("DELETE", "/api/knowledge-bases/sites/s1", "knowledge.manage"),
    ("POST", "/api/knowledge-site/search", "knowledge.read"),
    ("POST", "/api/knowledge-site/similar", "knowledge.read"),
    ("GET", "/api/knowledge-site/structure", "knowledge.read"),
    ("GET", "/api/knowledge-site/card", "knowledge.read"),
    ("POST", "/api/knowledge-bases/relation-kinds", "knowledge.manage"),
    ("PATCH", "/api/knowledge-bases/relation-kinds/k1", "knowledge.manage"),
    ("DELETE", "/api/knowledge-bases/relation-kinds/k1", "knowledge.manage"),
]


def _required_scopes(method: str, path: str) -> list[str]:
    from core.application.auth.auth_http_runtime import _required_http_scopes

    return _required_http_scopes(
        path,
        method,
        admin_required=method == "DELETE",
        project_callback_write=False,
        registry_read=False,
        registry_write=False,
    )


@pytest.mark.parametrize(("method", "path", "permission"), KNOWLEDGE_ROUTES)
def test_every_knowledge_route_names_its_permission(method, path, permission) -> None:
    match = route_permission(method, path)

    assert match is not None
    assert match.permission == permission
    assert match.rule.admin_only is False


@pytest.mark.parametrize(("method", "path", "permission"), KNOWLEDGE_ROUTES)
def test_the_token_scope_of_a_route_is_the_scope_of_its_permission(
    method, path, permission
) -> None:
    """A token passes the HTTP scope check exactly when it is granted the permission."""
    required = _required_scopes(method, path)

    for held in (
        "knowledge.read",
        "knowledge.draft",
        "knowledge.publish",
        "knowledge:*",
        "read:*",
        "command:*",
        "admin:all",
        "jobs.read",
        "registry.read",
    ):
        passes = principal_has_required_scopes({"scopes": [held]}, required)
        assert passes is token_grants_permission(PERMISSIONS[permission], {held}), held
