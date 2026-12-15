"""The personal notification routes: permissions, transport and isolation.

Every signed-in person reaches them, a viewer included; the routes are controllers
that pass the request's scope to the service, which answers only the caller's own
notifications of the account the caller works in now. Another person's or another
account's notification is missing (404).
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from core.application.auth.permissions import SYSTEM_ROLE_PERMISSIONS
from core.application.auth.route_permissions import (
    route_admin_only,
    route_allowed,
    route_permission,
)
from core.application.management.errors import ServiceError
from core.application.management.scope import ScopeContext
from core.application.notifications.user_notifications import (
    InMemoryUserNotificationStore,
    build_user_notification_service,
    notify,
)
from core.entrypoints.api.user_notifications import create_user_notifications_router

ACCOUNT_A = "11111111-1111-1111-1111-111111111111"
ACCOUNT_B = "22222222-2222-2222-2222-222222222222"
ANN = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
BEN = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
ROUTES = (
    ("GET", "/api/notifications/mine"),
    ("POST", "/api/notifications/read-all"),
    ("POST", "/api/notifications/n-1/read"),
)


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_every_role_reaches_the_routes(method: str, path: str) -> None:
    match = route_permission(method, path)

    assert match is not None
    assert match.permission in {None, "account.self"}
    assert route_admin_only(method, path) is False
    for role in ("admin", "operator", "viewer"):
        assert route_allowed(method, path, SYSTEM_ROLE_PERMISSIONS[role]), role


def test_other_notification_paths_are_not_opened() -> None:
    assert route_permission("DELETE", "/api/notifications/n-1") is None or (
        route_permission("DELETE", "/api/notifications/n-1").permission != "account.self"
    )
    assert route_permission("POST", "/api/notifications/n-1/unread") is None or (
        route_permission("POST", "/api/notifications/n-1/unread").permission != "account.self"
    )


@pytest.fixture
def client() -> tuple[TestClient, dict[str, Any]]:
    store = InMemoryUserNotificationStore()
    state: dict[str, Any] = {"scope": None, "store": store}

    def _error(exc: ServiceError, request: Request | None = None) -> JSONResponse:
        del request
        return JSONResponse(exc.payload, status_code=exc.status_code)

    def _api_error(exc: Exception, request: Request | None = None) -> JSONResponse:
        del request
        return JSONResponse({"error": str(exc)}, status_code=500)

    app = FastAPI()
    app.include_router(
        create_user_notifications_router(
            user_notification_service=lambda: build_user_notification_service(
                get_logger=lambda: None, get_store=lambda: store
            ),
            request_scope=lambda _request: state["scope"],
            service_error_response=_error,
            api_error_response=_api_error,
        )
    )
    return TestClient(app), state


def _scope(account_id: str, user_id: str | None) -> ScopeContext:
    return ScopeContext(account_id=account_id, principal_type="viewer", user_id=user_id)


def _seed(store: InMemoryUserNotificationStore) -> None:
    notify(store, user_ids=[ANN], account_id=ACCOUNT_A, kind="k", title="Ann in A", link="/x")
    notify(store, user_ids=[ANN], account_id=ACCOUNT_B, kind="k", title="Ann in B")
    notify(store, user_ids=[BEN], account_id=ACCOUNT_A, kind="k", title="Ben in A")


def test_the_list_shows_only_the_callers_own_notifications(client) -> None:
    http, state = client
    _seed(state["store"])
    state["scope"] = _scope(ACCOUNT_A, ANN)

    response = http.get("/api/notifications/mine", params={"unread_only": "true", "limit": 5})

    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["title"] for item in body["items"]] == ["Ann in A"]
    assert body["items"][0]["link"] == "/x"
    assert body["unread_count"] == 1


def test_the_limit_is_bounded(client) -> None:
    http, state = client
    state["scope"] = _scope(ACCOUNT_A, ANN)

    assert http.get("/api/notifications/mine", params={"limit": 0}).status_code == 422
    assert http.get("/api/notifications/mine", params={"limit": 101}).status_code == 422


def test_marking_read_own_notification(client) -> None:
    http, state = client
    _seed(state["store"])
    state["scope"] = _scope(ACCOUNT_A, ANN)
    notification_id = http.get("/api/notifications/mine").json()["items"][0]["id"]

    response = http.post(f"/api/notifications/{notification_id}/read")

    assert response.status_code == 200, response.text
    assert response.json()["read_at"] is not None
    assert http.get("/api/notifications/mine").json()["unread_count"] == 0


def test_another_persons_notification_is_missing(client) -> None:
    http, state = client
    _seed(state["store"])
    state["scope"] = _scope(ACCOUNT_A, BEN)
    bens = http.get("/api/notifications/mine").json()["items"][0]["id"]
    state["scope"] = _scope(ACCOUNT_A, ANN)

    assert http.post(f"/api/notifications/{bens}/read").status_code == 404
    state["scope"] = _scope(ACCOUNT_A, BEN)
    assert http.get("/api/notifications/mine").json()["unread_count"] == 1


def test_another_accounts_notification_is_missing(client) -> None:
    http, state = client
    _seed(state["store"])
    state["scope"] = _scope(ACCOUNT_B, ANN)
    in_b = http.get("/api/notifications/mine").json()["items"][0]["id"]
    state["scope"] = _scope(ACCOUNT_A, ANN)

    assert http.post(f"/api/notifications/{in_b}/read").status_code == 404
    assert http.post("/api/notifications/not-a-uuid/read").status_code == 404


def test_read_all_marks_only_the_callers_rows_in_the_current_account(client) -> None:
    http, state = client
    _seed(state["store"])
    state["scope"] = _scope(ACCOUNT_A, ANN)

    response = http.post("/api/notifications/read-all")

    assert response.json() == {"updated": 1}
    state["scope"] = _scope(ACCOUNT_B, ANN)
    assert http.get("/api/notifications/mine").json()["unread_count"] == 1
    state["scope"] = _scope(ACCOUNT_A, BEN)
    assert http.get("/api/notifications/mine").json()["unread_count"] == 1


def test_a_caller_without_a_person_is_refused(client) -> None:
    http, state = client
    state["scope"] = _scope(ACCOUNT_A, None)

    assert http.get("/api/notifications/mine").status_code == 403
    assert http.post("/api/notifications/read-all").status_code == 403
