"""In-app delivery (the bell) on the disposable audit database.

Ann works in company A and company B, Ben in company A. A notification is an in-app row
of notification_delivery_logs per person and company; each person reads and marks only their own notifications of the
company they work in now, another person's or another company's notification is
missing, deleting the person or the company deletes their notifications, and the
retention pass deletes read notifications after 90 days and every one after 365 days.
Every test runs in a transaction that is rolled back.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext
from core.application.notifications.in_app import (
    DBUserNotificationStore,
    UserNotificationService,
    notify,
)
from core.application.tooling.ops.retention_repository import (
    _delete_or_count_in_app_notifications,
)
from core.infrastructure.config.platform_identity import DEFAULT_TENANT_ID


def _account(conn: Any, key: str) -> str:
    account_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO accounts (id, tenant_id, account_key, display_name, is_active)
           VALUES (%s, %s, %s, %s, true)""",
        (account_id, DEFAULT_TENANT_ID, f"{key}-{account_id[:8]}", key),
    )
    return account_id


def _person(conn: Any, name: str, account_id: str) -> str:
    user_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO users (id, username, password_hash, display_name, account_id)
           VALUES (%s, %s, 'x', %s, %s)""",
        (user_id, f"{name}-{user_id[:8]}@example.invalid", name, account_id),
    )
    return user_id


def _scope(account_id: str, user_id: str) -> ScopeContext:
    return ScopeContext(
        account_id=account_id,
        principal_type="viewer",
        auth_source="local",
        actor_id=user_id,
        user_id=user_id,
    )


def _count(conn: Any, where: str, params: tuple[Any, ...]) -> int:
    row = conn.execute(
        f"SELECT COUNT(*) FROM notification_delivery_logs WHERE {where}",  # nosec B608 - test literal
        params,
    ).fetchone()
    return int(row[0])


@pytest.fixture
def world(disposable_db_conn) -> Iterator[dict[str, Any]]:
    conn = disposable_db_conn
    with conn.transaction(force_rollback=True):
        a = _account(conn, "Company A")
        b = _account(conn, "Company B")
        store = DBUserNotificationStore(conn)
        yield {
            "conn": conn,
            "a": a,
            "b": b,
            "ann": _person(conn, "Ann", a),
            "ben": _person(conn, "Ben", a),
            "service": UserNotificationService(get_store=lambda: store),
        }


def test_notify_writes_one_row_per_person(world) -> None:
    conn, a = world["conn"], world["a"]

    written = notify(
        conn,
        user_ids=[world["ann"], world["ben"], world["ann"]],
        account_id=a,
        kind="extension_install_request_approved",
        title="CRM sync is now available in your company.",
        link="/extensions/acme.crm-sync",
    )

    assert written == 2
    assert _count(conn, "account_id = %s", (a,)) == 2
    row = conn.execute(
        "SELECT event_type, request_jsonb ->> 'title', request_jsonb ->> 'body',"
        " request_jsonb ->> 'link', read_at, status, project_id"
        " FROM notification_delivery_logs WHERE recipient_user_id = %s",
        (world["ann"],),
    ).fetchone()
    assert row == (
        "extension_install_request_approved",
        "CRM sync is now available in your company.",
        "",
        "/extensions/acme.crm-sync",
        None,
        "delivered",
        None,
    )


def test_a_person_sees_only_their_own_notifications_of_the_current_company(world) -> None:
    conn, a, b, service = world["conn"], world["a"], world["b"], world["service"]
    notify(conn, user_ids=[world["ann"]], account_id=a, kind="k", title="Ann in A")
    notify(conn, user_ids=[world["ann"]], account_id=b, kind="k", title="Ann in B")
    notify(conn, user_ids=[world["ben"]], account_id=a, kind="k", title="Ben in A")

    ann_in_a = service.list_mine(scope=_scope(a, world["ann"]))
    ann_in_b = service.list_mine(scope=_scope(b, world["ann"]))
    ben_in_a = service.list_mine(scope=_scope(a, world["ben"]))

    assert [item["title"] for item in ann_in_a["items"]] == ["Ann in A"]
    assert ann_in_a["unread_count"] == 1
    assert [item["title"] for item in ann_in_b["items"]] == ["Ann in B"]
    assert [item["title"] for item in ben_in_a["items"]] == ["Ben in A"]


def test_marking_read_reaches_only_the_callers_own_rows(world) -> None:
    conn, a, b, service = world["conn"], world["a"], world["b"], world["service"]
    notify(conn, user_ids=[world["ann"]], account_id=a, kind="k", title="Ann in A")
    notify(conn, user_ids=[world["ann"]], account_id=b, kind="k", title="Ann in B")
    notify(conn, user_ids=[world["ben"]], account_id=a, kind="k", title="Ben in A")
    ann_a = service.list_mine(scope=_scope(a, world["ann"]))["items"][0]["id"]
    ann_b = service.list_mine(scope=_scope(b, world["ann"]))["items"][0]["id"]

    with pytest.raises(ServiceNotFoundError):
        service.mark_read(ann_a, scope=_scope(a, world["ben"]))
    with pytest.raises(ServiceNotFoundError):
        service.mark_read(ann_b, scope=_scope(a, world["ann"]))
    read = service.mark_read(ann_a, scope=_scope(a, world["ann"]))

    assert read["read_at"] is not None
    assert service.unread_count(scope=_scope(a, world["ann"])) == 0
    assert service.unread_count(scope=_scope(b, world["ann"])) == 1
    assert service.unread_count(scope=_scope(a, world["ben"])) == 1
    assert service.mark_all_read(scope=_scope(a, world["ben"])) == {"updated": 1}
    assert service.unread_count(scope=_scope(b, world["ann"])) == 1
    unread = service.list_mine(scope=_scope(a, world["ann"]), unread_only=True)
    assert unread == {"items": [], "unread_count": 0}


def test_deleting_the_person_or_the_company_deletes_their_notifications(world) -> None:
    conn, a, b = world["conn"], world["a"], world["b"]
    notify(conn, user_ids=[world["ann"], world["ben"]], account_id=a, kind="k", title="A")
    notify(conn, user_ids=[world["ann"]], account_id=b, kind="k", title="B")

    conn.execute("DELETE FROM users WHERE id = %s", (world["ben"],))
    assert _count(conn, "recipient_user_id = %s", (world["ben"],)) == 0
    assert _count(conn, "recipient_user_id = %s", (world["ann"],)) == 2

    conn.execute("DELETE FROM accounts WHERE id = %s", (b,))
    assert _count(conn, "account_id = %s", (b,)) == 0
    assert _count(conn, "recipient_user_id = %s", (world["ann"],)) == 1


def test_a_delivery_names_a_project_or_a_recipient_and_account(world) -> None:
    conn, a = world["conn"], world["a"]
    for recipient, account in ((None, None), (world["ann"], None), (None, a)):
        with (
            pytest.raises(Exception, match="notification_delivery_logs_target_check"),
            conn.transaction(),
        ):
            conn.execute(
                """INSERT INTO notification_delivery_logs
                       (recipient_user_id, account_id, event_type, status)
                   VALUES (%s, %s, 'k', 'delivered')""",
                (recipient, account),
            )


def test_retention_deletes_old_read_and_very_old_notifications(world) -> None:
    conn, a = world["conn"], world["a"]
    ages = {
        "fresh unread": ("1 day", False),
        "old unread": ("100 days", False),
        "old read": ("100 days", True),
        "recent read": ("10 days", True),
        "ancient unread": ("400 days", False),
    }
    for title, (age, read) in ages.items():
        conn.execute(
            """INSERT INTO notification_delivery_logs
                   (recipient_user_id, account_id, event_type, status, request_jsonb,
                    created_at, read_at)
               VALUES (%s, %s, 'k', 'delivered', jsonb_build_object('title', %s::text),
                       now() - %s::interval, CASE WHEN %s THEN now() ELSE NULL END)""",
            (world["ann"], a, title, age, read),
        )

    with conn.cursor() as cur:
        assert _delete_or_count_in_app_notifications(cur, cache={}, dry_run=True) == 2
        assert _delete_or_count_in_app_notifications(cur, cache={}, dry_run=False) == 2

    titles = {
        row[0]
        for row in conn.execute(
            "SELECT request_jsonb ->> 'title' FROM notification_delivery_logs"
            " WHERE account_id = %s",
            (a,),
        ).fetchall()
    }
    assert titles == {"fresh unread", "old unread", "recent read"}
