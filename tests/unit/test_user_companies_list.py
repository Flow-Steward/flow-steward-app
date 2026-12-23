"""Users & access: each person's companies with their role there (ADR 0085 amendment).

The list shows, per person, the companies the viewing administrator may see: every
company for the installation administrator, only the companies they administer for
any other administrator. The acting company comes first; a module's role label for a
company is asked once for the whole page.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.auth.user_admin.contracts import PublicUserView, UserListView
from core.application.auth.user_admin.user_companies import (
    company_role_labels,
    visible_companies,
)
from core.entrypoints.api.auth_users import create_auth_users_router

ADMIN = "11111111-1111-1111-1111-111111111111"
PERSON = "22222222-2222-2222-2222-222222222222"
ACCOUNT_A = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
ACCOUNT_B = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
ACCOUNT_C = "cccccccc-cccc-cccc-cccc-cccccccccccc"


def _membership(account: str, name: str, role: str, **extra: Any) -> dict[str, Any]:
    return {"account_id": account, "display_name": name, "role": role, "is_active": True, **extra}


PERSON_MEMBERSHIPS = [
    _membership(ACCOUNT_B, "Beta", "operator"),
    _membership(ACCOUNT_C, "Gamma", "viewer", is_owner=False),
    _membership(ACCOUNT_A, "Alpha", "viewer"),
    _membership(DEFAULT_ACCOUNT_ID, "Main", "admin", is_owner=True),
]


class _Users:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def list_users(self, **kwargs: Any) -> UserListView:
        self.calls.append(kwargs)
        person = PublicUserView.model_validate(
            {
                "id": PERSON,
                "username": "maya@x.test",
                "email": "maya@x.test",
                "display_name": "Maya",
                "roles": ["viewer"],
                "account_id": ACCOUNT_A,
                "account_ids": [item["account_id"] for item in PERSON_MEMBERSHIPS],
                "account_memberships": PERSON_MEMBERSHIPS,
            }
        )
        return UserListView(users=[person], total=1, limit=25, offset=0)


def _client(admin: dict[str, Any], *, resolver: Any = None) -> TestClient:
    router = create_auth_users_router(
        local_auth_enabled=lambda: True,
        external_auth_enabled=lambda: False,
        get_logger_only=lambda: SimpleNamespace(conn=None),
        auth_tables_available=lambda _bl: True,
        require_authenticated_user=lambda _request, **_kwargs: dict(admin),
        request_auth_user_payload=lambda request: None,
        api_error_response=lambda exc: JSONResponse({"api_error": str(exc)}, status_code=500),
        log_auth_audit_event=lambda *_args, **_kwargs: None,
        auth_login_clear_user_failures=lambda _username, *, bl=None: None,
        get_user_by_id=lambda _bl, _user_id: None,
        get_user_by_username=lambda _bl, _username: None,
        normalize_requested_roles=lambda roles: list(roles or []),
        seed_default_roles=lambda _bl: None,
        password_hash=lambda value: value,
        auth_user_column_exists=lambda _bl, _column: True,
        real_dict_cursor_kwargs=dict,
        auth_admin_roles={"admin"},
        err_authentication_required="auth-required",
        err_database_not_configured="db-missing",
        err_auth_tables_not_available="auth-tables-missing",
        err_admin_role_required="admin-required",
        err_local_auth_disabled="local-auth-disabled",
        err_invalid_json_body="invalid-json",
        auth_csrf_cookie_name="csrf_cookie",
        user_query_service=_Users(),  # type: ignore[arg-type]
        account_role_labels_resolver=(lambda: resolver) if resolver is not None else None,
    )
    app = FastAPI()
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


def _company_admin() -> dict[str, Any]:
    # Administers Alpha (acting) and Gamma; Beta and Main are not theirs.
    return {
        "id": ADMIN,
        "username": "admin@x.test",
        "auth_source": "local",
        "account_id": ACCOUNT_A,
        "roles": ["admin"],
        "account_memberships": [
            {"account_id": ACCOUNT_A, "role": "admin"},
            {"account_id": ACCOUNT_C, "role": "admin"},
            {"account_id": ACCOUNT_B, "role": "viewer"},
        ],
    }


def _installation_admin(**extra: Any) -> dict[str, Any]:
    return {
        "id": ADMIN,
        "username": "owner@x.test",
        "auth_source": "local",
        "account_id": DEFAULT_ACCOUNT_ID,
        "roles": ["admin"],
        "account_memberships": [{"account_id": DEFAULT_ACCOUNT_ID, "role": "admin"}],
        **extra,
    }


def _companies(client: TestClient) -> list[dict[str, Any]]:
    response = client.get("/api/auth/users")
    assert response.status_code == 200, response.text
    (user,) = response.json()["users"]
    return user["companies"]


def test_a_company_admin_sees_only_the_companies_they_administer() -> None:
    companies = _companies(_client(_company_admin()))

    assert [item["account_id"] for item in companies] == [ACCOUNT_A, ACCOUNT_C]
    assert [(item["name"], item["role"]) for item in companies] == [
        ("Alpha", "viewer"),
        ("Gamma", "viewer"),
    ]
    shown = repr(companies)
    assert ACCOUNT_B not in shown and "Beta" not in shown
    assert DEFAULT_ACCOUNT_ID not in shown and "Main" not in shown


def test_the_installation_admin_sees_every_company_acting_company_first() -> None:
    companies = _companies(_client(_installation_admin()))

    assert [item["name"] for item in companies] == ["Main", "Alpha", "Beta", "Gamma"]
    assert companies[0]["is_owner"] is True
    assert companies[0]["role"] == "admin"


def test_an_installation_admin_token_sees_only_the_managed_companies() -> None:
    companies = _companies(_client(_installation_admin(auth_source="pat")))

    assert [item["name"] for item in companies] == ["Main"]


def test_module_labels_are_asked_once_for_the_page_and_only_for_shown_companies() -> None:
    asked: list[list[dict[str, Any]]] = []

    def resolver(**_kwargs: Any) -> dict[str, str]:
        raise AssertionError("the per-person form must not be used")

    def for_users(*, users: list[dict[str, Any]], locale: str) -> dict[str, dict[str, str]]:
        asked.append(users)
        return {PERSON: {ACCOUNT_A: "Finance clerk", ACCOUNT_B: "Leaked", ACCOUNT_C: "\x00bad"}}

    resolver.for_users = for_users  # type: ignore[attr-defined]
    companies = _companies(_client(_company_admin(), resolver=resolver))

    assert len(asked) == 1
    (user,) = asked[0]
    assert {item["account_id"] for item in user["account_memberships"]} == {ACCOUNT_A, ACCOUNT_C}
    assert companies[0]["role_label"] == "Finance clerk"
    assert "role_label" not in companies[1]
    assert "Leaked" not in repr(companies)


def test_a_resolver_without_the_batch_form_is_asked_per_person_and_may_fail() -> None:
    calls: list[str] = []

    def resolver(*, user: dict[str, Any], locale: str) -> dict[str, str]:
        calls.append(user["id"])
        return {ACCOUNT_C: "Selected places"}

    companies = _companies(_client(_company_admin(), resolver=resolver))
    assert calls == [PERSON]
    assert companies[1]["role_label"] == "Selected places"

    def failing(**_kwargs: Any) -> dict[str, str]:
        raise RuntimeError("down")

    assert [
        item.get("role_label") for item in _companies(_client(_company_admin(), resolver=failing))
    ] == [None, None]


def test_a_company_without_a_role_shows_only_when_it_is_the_acting_one() -> None:
    memberships = [
        _membership(ACCOUNT_A, "Alpha", ""),
        _membership(ACCOUNT_B, "Beta", ""),
        _membership(ACCOUNT_C, "Gamma", "viewer", is_active=False),
    ]
    shown = visible_companies(memberships, visible_account_ids=None, acting_account_id=ACCOUNT_A)
    assert [(item["name"], item["role"]) for item in shown] == [("Alpha", "")]


def test_no_resolver_gives_no_labels() -> None:
    assert company_role_labels(None, {PERSON: []}, locale="en") == {}
