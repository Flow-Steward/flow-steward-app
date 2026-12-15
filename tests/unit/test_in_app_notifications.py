"""In-app delivery (the bell): the producer call, the reader service and retention.

``notify`` checks its input and never raises into the producer's action. The service
answers only the caller's own notifications of the account the caller works in now;
anything else is missing.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from core.application.management.errors import ServiceForbiddenError, ServiceNotFoundError
from core.application.management.scope import ScopeContext
from core.application.notifications import in_app
from core.application.notifications.in_app import (
    MAX_TITLE_CHARS,
    InMemoryUserNotificationStore,
    UserNotificationService,
    notify,
    safe_link,
)
from core.application.tooling.ops import retention_repository

ACCOUNT_A = "11111111-1111-1111-1111-111111111111"
ACCOUNT_B = "22222222-2222-2222-2222-222222222222"
ANN = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
BEN = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


def _scope(account_id: str, user_id: str | None) -> ScopeContext:
    return ScopeContext(account_id=account_id, principal_type="viewer", user_id=user_id)


@pytest.fixture
def world() -> dict[str, Any]:
    store = InMemoryUserNotificationStore()
    return {"store": store, "service": UserNotificationService(get_store=lambda: store)}


@pytest.mark.parametrize(
    "link",
    ["/extensions/acme.crm-sync", "/settings/users?search=sam%2Bwork%40example.com", "/"],
)
def test_a_same_origin_path_is_a_safe_link(link: str) -> None:
    assert safe_link(link) == link


@pytest.mark.parametrize(
    "link",
    [
        "",
        "//example.com",
        "https://example.com/extensions",
        "javascript:alert(1)",
        "extensions/acme",
        "/%2fexample.com",
        "/settings/../users",
        "/settings/%2e%2e/users",
        "/settings//users",
        "/settings\\users",
        "/settings%5cusers",
        "/settings#top",
        "/api/notifications/mine",
        "/API",
        "/settings/users?search=%0A",
        "/settings/users?search=%",
        " /settings",
    ],
)
def test_anything_else_is_not_a_safe_link(link: str) -> None:
    assert safe_link(link) is None


def test_notify_writes_one_row_per_distinct_person(world) -> None:
    written = notify(
        world["store"],
        user_ids=[ANN, BEN, ANN, "not-a-uuid", ""],
        account_id=ACCOUNT_A,
        kind="extension_install_request_approved",
        title="CRM sync is now available in your company.",
        body="",
        link="/extensions/acme.crm-sync",
    )

    assert written == 2
    assert [row.user_id for row in world["store"].rows] == [ANN, BEN]
    item = world["store"].rows[0].notification
    assert item.link == "/extensions/acme.crm-sync"
    assert item.read_at is None


def test_notify_drops_an_unsafe_link_and_bounds_the_text(world) -> None:
    notify(
        world["store"],
        user_ids=[ANN],
        account_id=ACCOUNT_A,
        kind="kind",
        title="x" * (MAX_TITLE_CHARS + 50),
        link="https://evil.example/",
    )

    item = world["store"].rows[0].notification
    assert item.link is None
    assert len(item.title) == MAX_TITLE_CHARS


@pytest.mark.parametrize(
    "values",
    [
        {"kind": "", "title": "t"},
        {"kind": "Not A Kind", "title": "t"},
        {"kind": "k", "title": "  "},
        {"kind": "k", "title": "t", "account_id": "nope"},
    ],
)
def test_notify_refuses_invalid_input_without_raising(world, values) -> None:
    arguments = {"user_ids": [ANN], "account_id": ACCOUNT_A, **values}

    assert notify(world["store"], **arguments) == 0
    assert world["store"].rows == []


def test_notify_never_raises_when_the_database_fails() -> None:
    class _Broken:
        def cursor(self):
            raise RuntimeError("database gone")

    assert notify(_Broken(), user_ids=[ANN], account_id=ACCOUNT_A, kind="k", title="t") == 0


def test_notify_without_a_database_writes_nothing() -> None:
    assert notify(object(), user_ids=[ANN], account_id=ACCOUNT_A, kind="k", title="t") == 0


def test_notify_inserts_one_statement_with_every_recipient() -> None:
    executed: list[tuple[str, tuple[Any, ...]]] = []

    class _Cursor:
        rowcount = 2

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def execute(self, sql, params):
            executed.append((sql, params))

    class _Conn:
        def cursor(self):
            return _Cursor()

    class _Logger:
        conn = _Conn()

    written = notify(
        _Logger(), user_ids=[ANN, BEN], account_id=ACCOUNT_A, kind="k", title="t", body="b"
    )

    assert written == 2
    sql, params = executed[0]
    assert "INSERT INTO notification_delivery_logs" in sql
    assert "recipient_user_id" in sql and "'delivered'" in sql and "unnest" in sql
    assert params[:2] == (ACCOUNT_A, "k")
    assert json.loads(params[2]) == {"title": "t", "body": "b", "link": None}
    assert params[3] == [ANN, BEN]


def test_a_person_reads_only_their_own_notifications_of_the_current_account(world) -> None:
    store, service = world["store"], world["service"]
    notify(store, user_ids=[ANN], account_id=ACCOUNT_A, kind="k", title="Ann in A")
    notify(store, user_ids=[ANN], account_id=ACCOUNT_B, kind="k", title="Ann in B")
    notify(store, user_ids=[BEN], account_id=ACCOUNT_A, kind="k", title="Ben in A")
    notify(store, user_ids=[ANN], account_id=ACCOUNT_A, kind="k", title="Ann in A again")

    mine = service.list_mine(scope=_scope(ACCOUNT_A, ANN))

    assert [item["title"] for item in mine["items"]] == ["Ann in A again", "Ann in A"]
    assert mine["unread_count"] == 2
    assert set(mine["items"][0]) == {"id", "kind", "title", "body", "link", "created_at", "read_at"}
    assert service.list_mine(scope=_scope(ACCOUNT_A, ANN), limit=1)["items"][0]["title"] == (
        "Ann in A again"
    )


def test_marking_read_another_persons_or_another_accounts_notification_is_missing(world) -> None:
    store, service = world["store"], world["service"]
    notify(store, user_ids=[ANN], account_id=ACCOUNT_A, kind="k", title="Ann in A")
    notify(store, user_ids=[ANN], account_id=ACCOUNT_B, kind="k", title="Ann in B")
    ann_a = service.list_mine(scope=_scope(ACCOUNT_A, ANN))["items"][0]["id"]
    ann_b = service.list_mine(scope=_scope(ACCOUNT_B, ANN))["items"][0]["id"]

    for notification_id, scope in (
        (ann_a, _scope(ACCOUNT_A, BEN)),
        (ann_b, _scope(ACCOUNT_A, ANN)),
        ("not-a-uuid", _scope(ACCOUNT_A, ANN)),
    ):
        with pytest.raises(ServiceNotFoundError):
            service.mark_read(notification_id, scope=scope)

    read = service.mark_read(ann_a, scope=_scope(ACCOUNT_A, ANN))
    again = service.mark_read(ann_a, scope=_scope(ACCOUNT_A, ANN))
    assert read["read_at"] is not None and again["read_at"] == read["read_at"]
    assert service.unread_count(scope=_scope(ACCOUNT_B, ANN)) == 1
    unread = service.list_mine(scope=_scope(ACCOUNT_A, ANN), unread_only=True)
    assert unread == {"items": [], "unread_count": 0}


def test_mark_all_read_reaches_only_the_callers_rows_in_the_current_account(world) -> None:
    store, service = world["store"], world["service"]
    notify(store, user_ids=[ANN, BEN], account_id=ACCOUNT_A, kind="k", title="A")
    notify(store, user_ids=[ANN], account_id=ACCOUNT_B, kind="k", title="B")

    assert service.mark_all_read(scope=_scope(ACCOUNT_A, ANN)) == {"updated": 1}
    assert service.unread_count(scope=_scope(ACCOUNT_A, BEN)) == 1
    assert service.unread_count(scope=_scope(ACCOUNT_B, ANN)) == 1


def test_a_caller_without_a_person_is_refused(world) -> None:
    with pytest.raises(ServiceForbiddenError):
        world["service"].list_mine(scope=_scope(ACCOUNT_A, None))
    with pytest.raises(ServiceForbiddenError):
        world["service"].mark_all_read(scope=None)


def test_retention_deletes_read_after_90_days_and_everything_after_365(monkeypatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(retention_repository, "_table_exists", lambda *_args: True)
    monkeypatch.setattr(
        retention_repository, "_delete_or_count", lambda _cur, **values: calls.append(values) or 3
    )

    assert (
        retention_repository._delete_or_count_in_app_notifications(
            object(), cache={}, dry_run=False
        )
        == 3
    )
    assert calls[0]["table"] == "notification_delivery_logs"
    assert calls[0]["where_sql"].startswith("recipient_user_id IS NOT NULL AND (")
    assert "read_at IS NOT NULL" in calls[0]["where_sql"]
    assert calls[0]["params"] == (
        in_app.RETENTION_DAYS,
        in_app.READ_RETENTION_DAYS,
    )
    assert (in_app.RETENTION_DAYS, in_app.READ_RETENTION_DAYS) == (365, 90)


def test_retention_skips_a_database_without_the_table(monkeypatch) -> None:
    monkeypatch.setattr(retention_repository, "_table_exists", lambda *_args: False)

    assert (
        retention_repository._delete_or_count_in_app_notifications(object(), cache={}, dry_run=True)
        == 0
    )
