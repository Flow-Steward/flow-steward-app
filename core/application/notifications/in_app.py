"""In-app delivery: the bell, one more channel of the notification model.

Every notification is a delivery recorded in ``notification_delivery_logs``: a
project's routes deliver through notification extensions, and this channel delivers
to people in the product. An in-app delivery is a row that names its recipient
(``recipient_user_id``) and company (``account_id``) and has no project;
``event_type`` names what happened, ``request_jsonb`` holds the title, body and
same-origin link shown, ``status`` is ``delivered`` and ``read_at`` is set when the
person reads it. The partial index ``idx_notification_delivery_logs_recipient``
holds only these rows, so the bell never reads project deliveries.

A producer calls :func:`notify` to deliver the same message to several people of
one account. A person reads their own deliveries through
:class:`UserNotificationService`: every read and every write is filtered by both the
caller's ``users.id`` and the account the caller works in now, so a person never
sees another person's messages, nor their own messages of another company.

:func:`notify` never raises: it is a side effect of the producer's main action. It
checks its input, logs what it refuses or fails to write, and returns how many rows
it wrote. The retention pass deletes read in-app rows after
:data:`READ_RETENTION_DAYS` and every in-app row after :data:`RETENTION_DAYS`.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable, Iterable
from contextlib import nullcontext, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote

from core.application.management.errors import (
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceUnavailableError,
)
from core.application.management.scope import ScopeContext

logger = logging.getLogger(__name__)

MAX_KIND_CHARS = 100
MAX_TITLE_CHARS = 300
MAX_BODY_CHARS = 2000
MAX_LINK_CHARS = 2000
#: How many people one call may notify.
MAX_RECIPIENTS = 500
DEFAULT_LIST_LIMIT = 20
MAX_LIST_LIMIT = 100
#: Read messages are deleted this many days after they were written.
READ_RETENTION_DAYS = 90
#: Every message is deleted this many days after it was written.
RETENTION_DAYS = 365

_KIND_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")
_PATH_RE = re.compile(r"^/[\w./~-]*$")
_BROKEN_ESCAPE_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_ELLIPSIS = "…"
_NOT_FOUND = "Notification not found"

_TABLE = "notification_delivery_logs"
#: The bell's view of an in-app delivery row.
_COLUMNS = (
    "id, event_type AS kind, request_jsonb ->> 'title' AS title,"
    " COALESCE(request_jsonb ->> 'body', '') AS body, request_jsonb ->> 'link' AS link,"
    " created_at, read_at"
)
#: The rows of one person in one account; served by idx_notification_delivery_logs_recipient.
_MINE = "recipient_user_id = %s AND account_id = %s"
_INSERT_SQL = """
    INSERT INTO notification_delivery_logs
        (account_id, recipient_user_id, event_type, severity, status, request_jsonb)
    SELECT %s::uuid, recipient, %s, 'info', 'delivered', %s::jsonb
      FROM unnest(%s::uuid[]) AS recipient
"""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _uuid_or_none(value: Any) -> str | None:
    text = _text(value)
    try:
        return str(uuid.UUID(text)) if text else None
    except ValueError:
        return None


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return _text(value) or None


def _bounded(value: Any, limit: int) -> str:
    text = _text(value)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + _ELLIPSIS


def _has_control_characters(text: str) -> bool:
    return any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in text)


def safe_link(link: Any) -> str | None:
    """``link`` when it is a same-origin path in the product, otherwise ``None``.

    The same rule as the bell's check: an absolute path, optionally with a query; no
    scheme, host, fragment, backslash, control character, dot segment, empty segment
    or encoded slash, and never an ``/api`` path.
    """
    text = str(link or "")
    if not text or text != text.strip() or len(text) > MAX_LINK_CHARS:
        return None
    if "\\" in text or "#" in text or _BROKEN_ESCAPE_RE.search(text):
        return None
    path = text.split("?", 1)[0]
    try:
        decoded_path = unquote(path, errors="strict")
        decoded = unquote(text, errors="strict")
    except UnicodeDecodeError:
        return None
    if (
        not _PATH_RE.match(decoded_path)
        or "%2f" in path.lower()
        or "//" in decoded_path
        or any(segment in {".", ".."} for segment in decoded_path.split("/"))
        or re.match(r"^/api(?:/|$)", decoded_path, re.IGNORECASE)
        or "\\" in decoded
        or _has_control_characters(decoded)
    ):
        return None
    return text


def _recipients(user_ids: Iterable[Any]) -> list[str]:
    recipients: list[str] = []
    for value in user_ids or ():
        user_id = _uuid_or_none(value)
        if user_id is not None and user_id not in recipients:
            recipients.append(user_id)
    return recipients


def _connection(conn_or_store: Any) -> Any:
    """The database connection of a connection, a logger or a store."""
    if callable(getattr(conn_or_store, "cursor", None)):
        return conn_or_store
    for name in ("conn", "_conn"):
        candidate = getattr(conn_or_store, name, None)
        if callable(getattr(candidate, "cursor", None)):
            return candidate
    return None


def notify(
    conn_or_store: Any,
    *,
    user_ids: Iterable[Any],
    account_id: Any,
    kind: str,
    title: str,
    body: str = "",
    link: str | None = None,
) -> int:
    """Leave one message for each of ``user_ids`` about ``account_id``.

    Returns how many messages were written. Never raises: refused input and a failed
    write are logged and answer ``0``.
    """
    try:
        return _notify(
            conn_or_store,
            user_ids=user_ids,
            account_id=account_id,
            kind=kind,
            title=title,
            body=body,
            link=link,
        )
    except Exception as exc:
        logger.warning("In-app notification %r was not written: %s", kind, type(exc).__name__)
        return 0


class _OpenCursor:
    """The caller's cursor as a connection whose ``cursor()`` never closes it."""

    def __init__(self, cur: Any) -> None:
        self._cur = cur

    def cursor(self) -> Any:
        return nullcontext(self._cur)


def notify_in_transaction(
    cur: Any,
    *,
    user_ids: Iterable[Any],
    account_id: Any,
    kind: str,
    title: str,
    body: str = "",
    link: str | None = None,
) -> int:
    """:func:`notify` inside the caller's open transaction, on its cursor.

    The write runs under a savepoint, so a failed message is rolled back alone and
    never aborts the caller's change. Never raises.
    """
    try:
        cur.execute("SAVEPOINT fs_in_app_notify")
    except Exception as exc:
        logger.warning("In-app notification %r was not written: %s", kind, type(exc).__name__)
        return 0
    try:
        written = _notify(
            _OpenCursor(cur),
            user_ids=user_ids,
            account_id=account_id,
            kind=kind,
            title=title,
            body=body,
            link=link,
        )
        cur.execute("RELEASE SAVEPOINT fs_in_app_notify")
        return written
    except Exception as exc:
        logger.warning("In-app notification %r was not written: %s", kind, type(exc).__name__)
        # The caller's transaction reports its own failure, if any.
        with suppress(Exception):
            cur.execute("ROLLBACK TO SAVEPOINT fs_in_app_notify")
        return 0


def _notify(
    conn_or_store: Any,
    *,
    user_ids: Iterable[Any],
    account_id: Any,
    kind: str,
    title: str,
    body: str,
    link: str | None,
) -> int:
    normalized_kind = _text(kind)
    if not _KIND_RE.match(normalized_kind) or len(normalized_kind) > MAX_KIND_CHARS:
        logger.warning("In-app notification refused: invalid kind")
        return 0
    normalized_account = _uuid_or_none(account_id)
    normalized_title = _bounded(title, MAX_TITLE_CHARS)
    if normalized_account is None or not normalized_title:
        logger.warning("In-app notification %s refused: no account or title", normalized_kind)
        return 0
    recipients = _recipients(user_ids)
    if not recipients:
        return 0
    if len(recipients) > MAX_RECIPIENTS:
        logger.warning(
            "In-app notification %s refused: %d recipients", normalized_kind, len(recipients)
        )
        return 0
    checked_link = safe_link(link) if link else None
    if link and checked_link is None:
        logger.warning("In-app notification %s written without its unsafe link", normalized_kind)
    if isinstance(conn_or_store, InMemoryUserNotificationStore):
        return conn_or_store.add(
            user_ids=recipients,
            account_id=normalized_account,
            kind=normalized_kind,
            title=normalized_title,
            body=_bounded(body, MAX_BODY_CHARS),
            link=checked_link,
        )
    conn = _connection(conn_or_store)
    if conn is None:
        logger.warning("In-app notification %s refused: no database", normalized_kind)
        return 0
    with conn.cursor() as cur:
        cur.execute(
            _INSERT_SQL,
            (
                normalized_account,
                normalized_kind,
                json.dumps(
                    {
                        "title": normalized_title,
                        "body": _bounded(body, MAX_BODY_CHARS),
                        "link": checked_link,
                    }
                ),
                recipients,
            ),
        )
        return int(cur.rowcount or 0)


@dataclass(frozen=True)
class UserNotification:
    notification_id: str
    kind: str
    title: str
    body: str = ""
    link: str | None = None
    created_at: str | None = None
    read_at: str | None = None

    def view(self) -> dict[str, Any]:
        return {
            "id": self.notification_id,
            "kind": self.kind,
            "title": self.title,
            "body": self.body,
            "link": self.link,
            "created_at": self.created_at,
            "read_at": self.read_at,
        }


def _row_to_notification(row: dict[str, Any]) -> UserNotification:
    return UserNotification(
        notification_id=_text(row.get("id")),
        kind=_text(row.get("kind")),
        title=_text(row.get("title")),
        body=_text(row.get("body")),
        link=safe_link(row.get("link")),
        created_at=_iso(row.get("created_at")),
        read_at=_iso(row.get("read_at")),
    )


class DBUserNotificationStore:
    """In-app rows of ``notification_delivery_logs`` (owned by ``db/schema``).

    Every statement names both the person and the account.
    """

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def _rows(self, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        with self._conn.cursor() as cur:
            cur.execute(sql, params)
            names = [column[0] for column in cur.description or ()]
            return [dict(zip(names, row, strict=False)) for row in cur.fetchall()]

    def list_mine(
        self, user_id: str, account_id: str, *, unread_only: bool, limit: int
    ) -> list[UserNotification]:
        unread = " AND read_at IS NULL" if unread_only else ""
        rows = self._rows(
            f"SELECT {_COLUMNS} FROM {_TABLE}"
            f" WHERE {_MINE}{unread}"
            " ORDER BY created_at DESC, id DESC LIMIT %s",  # nosec B608 - constant fragments
            (user_id, account_id, limit),
        )
        return [_row_to_notification(row) for row in rows]

    def unread_count(self, user_id: str, account_id: str) -> int:
        rows = self._rows(
            f"SELECT COUNT(*) AS unread FROM {_TABLE}"  # nosec B608 - constant fragments
            f" WHERE {_MINE} AND read_at IS NULL",
            (user_id, account_id),
        )
        return int(rows[0]["unread"] or 0) if rows else 0

    def mark_read(
        self, user_id: str, account_id: str, notification_id: str
    ) -> UserNotification | None:
        rows = self._rows(
            f"UPDATE {_TABLE} SET read_at = COALESCE(read_at, now())"
            f" WHERE id = %s AND {_MINE}"
            f" RETURNING {_COLUMNS}",  # nosec B608 - constant fragments
            (notification_id, user_id, account_id),
        )
        return _row_to_notification(rows[0]) if rows else None

    def mark_all_read(self, user_id: str, account_id: str) -> int:
        with self._conn.cursor() as cur:
            cur.execute(
                f"UPDATE {_TABLE} SET read_at = now()"  # nosec B608 - constant fragments
                f" WHERE {_MINE} AND read_at IS NULL",
                (user_id, account_id),
            )
            return int(cur.rowcount or 0)


@dataclass
class _StoredNotification:
    user_id: str
    account_id: str
    notification: UserNotification


@dataclass
class InMemoryUserNotificationStore:
    """The same contract in memory, for tests and offline tools."""

    rows: list[_StoredNotification] = field(default_factory=list)

    def add(
        self,
        *,
        user_ids: Iterable[str],
        account_id: str,
        kind: str,
        title: str,
        body: str = "",
        link: str | None = None,
    ) -> int:
        written = 0
        for user_id in user_ids:
            notification = UserNotification(
                notification_id=str(uuid.uuid4()),
                kind=kind,
                title=title,
                body=body,
                link=link,
                created_at=datetime.now(UTC).isoformat(),
            )
            self.rows.append(_StoredNotification(user_id, account_id, notification))
            written += 1
        return written

    def _mine(self, user_id: str, account_id: str) -> list[_StoredNotification]:
        return [row for row in self.rows if row.user_id == user_id and row.account_id == account_id]

    def list_mine(
        self, user_id: str, account_id: str, *, unread_only: bool, limit: int
    ) -> list[UserNotification]:
        items = [row.notification for row in reversed(self._mine(user_id, account_id))]
        if unread_only:
            items = [item for item in items if item.read_at is None]
        return items[:limit]

    def unread_count(self, user_id: str, account_id: str) -> int:
        return sum(1 for row in self._mine(user_id, account_id) if row.notification.read_at is None)

    def mark_read(
        self, user_id: str, account_id: str, notification_id: str
    ) -> UserNotification | None:
        for row in self._mine(user_id, account_id):
            if row.notification.notification_id == notification_id:
                if row.notification.read_at is None:
                    row.notification = replace(
                        row.notification, read_at=datetime.now(UTC).isoformat()
                    )
                return row.notification
        return None

    def mark_all_read(self, user_id: str, account_id: str) -> int:
        changed = 0
        for row in self._mine(user_id, account_id):
            if row.notification.read_at is None:
                row.notification = replace(row.notification, read_at=datetime.now(UTC).isoformat())
                changed += 1
        return changed


def _limit(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return DEFAULT_LIST_LIMIT
    return max(1, min(MAX_LIST_LIMIT, number))


class UserNotificationService:
    """A person's own notifications in the account they work in now."""

    def __init__(self, *, get_store: Callable[[], Any]) -> None:
        self._get_store = get_store

    @staticmethod
    def _owner(scope: ScopeContext | None) -> tuple[str, str]:
        user_id = _uuid_or_none(getattr(scope, "user_id", None))
        account_id = _uuid_or_none(getattr(scope, "account_id", None))
        if user_id is None or account_id is None:
            raise ServiceForbiddenError("Notifications belong to a signed-in person")
        return user_id, account_id

    def list_mine(
        self, *, scope: ScopeContext | None, unread_only: bool = False, limit: Any = None
    ) -> dict[str, Any]:
        user_id, account_id = self._owner(scope)
        store = self._get_store()
        items = store.list_mine(
            user_id,
            account_id,
            unread_only=bool(unread_only),
            limit=_limit(DEFAULT_LIST_LIMIT if limit is None else limit),
        )
        return {
            "items": [item.view() for item in items],
            "unread_count": store.unread_count(user_id, account_id),
        }

    def unread_count(self, *, scope: ScopeContext | None) -> int:
        user_id, account_id = self._owner(scope)
        return self._get_store().unread_count(user_id, account_id)

    def mark_read(self, notification_id: Any, *, scope: ScopeContext | None) -> dict[str, Any]:
        """Mark one of the caller's own notifications read; anything else is missing."""
        user_id, account_id = self._owner(scope)
        normalized_id = _uuid_or_none(notification_id)
        if normalized_id is None:
            raise ServiceNotFoundError(_NOT_FOUND)
        row = self._get_store().mark_read(user_id, account_id, normalized_id)
        if row is None:
            raise ServiceNotFoundError(_NOT_FOUND)
        return row.view()

    def mark_all_read(self, *, scope: ScopeContext | None) -> dict[str, Any]:
        user_id, account_id = self._owner(scope)
        return {"updated": self._get_store().mark_all_read(user_id, account_id)}


def default_user_notification_store(get_logger: Callable[[], Any]) -> DBUserNotificationStore:
    """The database store on the logger's connection; refused without a database."""
    try:
        conn = _connection(get_logger())
    except Exception as exc:
        raise ServiceUnavailableError("Notifications are unavailable") from exc
    if conn is None:
        raise ServiceUnavailableError("Notifications are unavailable")
    return DBUserNotificationStore(conn)


def build_user_notification_service(
    *, get_logger: Callable[[], Any], get_store: Callable[[], Any] | None = None
) -> UserNotificationService:
    """The service on the platform database, as the API composes it."""
    return UserNotificationService(
        get_store=get_store or (lambda: default_user_notification_store(get_logger))
    )


__all__ = [
    "DEFAULT_LIST_LIMIT",
    "MAX_BODY_CHARS",
    "MAX_KIND_CHARS",
    "MAX_LIST_LIMIT",
    "MAX_TITLE_CHARS",
    "READ_RETENTION_DAYS",
    "RETENTION_DAYS",
    "DBUserNotificationStore",
    "InMemoryUserNotificationStore",
    "UserNotification",
    "UserNotificationService",
    "build_user_notification_service",
    "default_user_notification_store",
    "notify",
    "notify_in_transaction",
    "safe_link",
]
