"""Requests to install an extension, from a person to their own company (ADR 0084).

The administrator of each account installs catalog extensions for that account
(``extension_catalog_install``). A person whose role holds ``extensions.request`` in one
of the account's places (ADR 0076 section 8c) asks here instead: one pending request per
account and extension, which they may cancel, and whose outcome they see.

The administrator of the same account lists the account's requests and either installs the
extension for the account through the catalog install call and approves, or declines with
an optional reason. No other account's administrator takes part, the installation's
included. :meth:`approve` checks that the account's own install exists and records the
decision, so a failed install leaves the request pending.

The administrators are told of a new request and the person who asked is told the
decision (``install_request_notifications``); a failure to tell them undoes nothing.

Every change is written to the action audit trail. Authorization fails closed: a caller
without an account or without the right is refused, and another account's request is
answered as missing.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from threading import RLock
from typing import Any

from core.application.auth.principal import principal_type_has_minimum_role
from core.application.extensions.install import InstallState
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceUnavailableError,
    ServiceValidationError,
)
from core.application.management.guards import holds_in_some_place
from core.application.management.scope import ScopeContext
from core.infrastructure.db.db_pool import transaction_connection
from core.infrastructure.extension_runtime.package_identity import CANONICAL_EXTENSION_ID_RE

logger = logging.getLogger(__name__)

PENDING = "pending"
APPROVED = "approved"
DECLINED = "declined"
CANCELLED = "cancelled"
STATUSES = (PENDING, APPROVED, DECLINED, CANCELLED)

MAX_NOTE_CHARS = 500
MAX_REASON_CHARS = 500
MAX_NAME_CHARS = 200
#: How many of its own requests an account sees: the latest ones, newest first.
ACCOUNT_LIST_LIMIT = 200

ALREADY_INSTALLED_CODE = "extension_already_installed"
ALREADY_REQUESTED_CODE = "extension_install_already_requested"
NOT_INSTALLED_CODE = "extension_not_installed"
NOT_PENDING_CODE = "extension_install_request_not_pending"
INSTALLS_DIRECTLY_CODE = "extension_install_request_administrator"

#: The place-level permission that lets a role ask (ADR 0076 section 8c).
REQUEST_PERMISSION = "extensions.request"

_AUDIT_TASK = "extension_install_requests"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return _text(value)


def _uuid_or_none(value: Any) -> str | None:
    """A ``users.id`` the database can hold, or ``None`` (a service account, a test)."""
    text = _text(value)
    try:
        return str(uuid.UUID(text)) if text else None
    except ValueError:
        return None


@dataclass(frozen=True)
class ExtensionInstallRequest:
    request_id: str
    account_id: str
    extension_id: str
    extension_name: str = ""
    requested_by: str = ""
    note: str = ""
    status: str = PENDING
    decided_by: str = ""
    decided_at: str = ""
    decline_reason: str = ""
    created_at: str = ""
    #: Display names joined for the installation administrator's list; never stored.
    account_name: str = ""
    requested_by_name: str = ""

    def view(self) -> dict[str, Any]:
        return {
            "id": self.request_id,
            "account_id": self.account_id,
            "account_name": self.account_name,
            "extension_id": self.extension_id,
            "extension_name": self.extension_name or self.extension_id,
            "requested_by": self.requested_by,
            "requested_by_name": self.requested_by_name,
            "note": self.note,
            "status": self.status,
            "decided_at": self.decided_at,
            "decline_reason": self.decline_reason,
            "created_at": self.created_at,
        }


def _row_to_request(row: Mapping[str, Any]) -> ExtensionInstallRequest:
    return ExtensionInstallRequest(
        request_id=_text(row.get("id")),
        account_id=_text(row.get("account_id")),
        extension_id=_text(row.get("extension_id")),
        extension_name=_text(row.get("extension_name")),
        requested_by=_text(row.get("requested_by")),
        note=_text(row.get("note")),
        status=_text(row.get("status")) or PENDING,
        decided_by=_text(row.get("decided_by")),
        decided_at=_iso(row.get("decided_at")),
        decline_reason=_text(row.get("decline_reason")),
        created_at=_iso(row.get("created_at")),
        account_name=_text(row.get("account_name")),
        requested_by_name=_text(row.get("requested_by_name")),
    )


_COLUMNS = (
    "r.id::text AS id, r.account_id::text AS account_id, r.extension_id, r.extension_name,"
    " r.requested_by::text AS requested_by, r.note, r.status,"
    " r.decided_by::text AS decided_by, r.decided_at, r.decline_reason, r.created_at"
)
_NAMES = (
    "COALESCE(NULLIF(a.display_name, ''), a.account_key, '') AS account_name,"
    " COALESCE(NULLIF(u.display_name, ''), u.username, '') AS requested_by_name"
)
_JOINS = (
    " FROM extension_install_requests r"
    " LEFT JOIN accounts a ON a.id = r.account_id"
    " LEFT JOIN users u ON u.id = r.requested_by"
)


class DBExtensionInstallRequestStore:
    """PostgreSQL store of ``extension_install_requests`` (owned by ``db/schema``)."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def _rows(self, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        with self._conn.cursor() as cur:
            cur.execute(sql, params)
            names = [column[0] for column in cur.description or ()]
            return [dict(zip(names, row, strict=False)) for row in cur.fetchall()]

    def create(
        self,
        *,
        account_id: str,
        extension_id: str,
        extension_name: str,
        requested_by: str | None,
        note: str,
    ) -> ExtensionInstallRequest | None:
        """The new pending request, or ``None`` when one is already pending."""
        rows = self._rows(
            f"""
            WITH r AS (
                INSERT INTO extension_install_requests (
                    account_id, extension_id, extension_name, requested_by, note
                ) VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (account_id, extension_id) WHERE status = 'pending' DO NOTHING
                RETURNING *
            )
            SELECT {_COLUMNS}, {_NAMES}
            FROM r
            LEFT JOIN accounts a ON a.id = r.account_id
            LEFT JOIN users u ON u.id = r.requested_by
            """,  # nosec B608 - constant column and join lists; values are bound parameters
            (account_id, extension_id, extension_name, requested_by, note),
        )
        return _row_to_request(rows[0]) if rows else None

    def get(self, request_id: str) -> ExtensionInstallRequest | None:
        if _uuid_or_none(request_id) is None:
            return None
        rows = self._rows(f"SELECT {_COLUMNS}, {_NAMES}{_JOINS} WHERE r.id = %s", (request_id,))
        return _row_to_request(rows[0]) if rows else None

    def pending_for(self, *, account_id: str, extension_id: str) -> ExtensionInstallRequest | None:
        rows = self._rows(
            f"SELECT {_COLUMNS}, {_NAMES}{_JOINS}"
            " WHERE r.account_id = %s AND r.extension_id = %s AND r.status = 'pending'",
            (account_id, extension_id),
        )
        return _row_to_request(rows[0]) if rows else None

    def list_for_account(self, account_id: str) -> list[ExtensionInstallRequest]:
        rows = self._rows(
            f"SELECT {_COLUMNS}, {_NAMES}{_JOINS}"
            " WHERE r.account_id = %s ORDER BY r.created_at DESC, r.id LIMIT %s",
            (account_id, ACCOUNT_LIST_LIMIT),
        )
        return [_row_to_request(row) for row in rows]

    def decide(
        self,
        request_id: str,
        *,
        status: str,
        decided_by: str | None,
        decline_reason: str = "",
    ) -> ExtensionInstallRequest | None:
        """Close a pending request; ``None`` when it is not pending any more."""
        rows = self._rows(
            f"""
            WITH r AS (
                UPDATE extension_install_requests
                   SET status = %s, decided_by = %s, decided_at = now(), decline_reason = %s
                 WHERE id = %s AND status = 'pending'
                RETURNING *
            )
            SELECT {_COLUMNS}, {_NAMES}
            FROM r
            LEFT JOIN accounts a ON a.id = r.account_id
            LEFT JOIN users u ON u.id = r.requested_by
            """,  # nosec B608 - constant column and join lists; values are bound parameters
            (status, decided_by, decline_reason, request_id),
        )
        return _row_to_request(rows[0]) if rows else None

    def approve(
        self,
        request_id: str,
        *,
        decided_by: str | None,
        enable: Callable[[ExtensionInstallRequest], None],
    ) -> ExtensionInstallRequest | None:
        """Claim the pending request and roll back the claim if enablement fails."""
        if _uuid_or_none(request_id) is None:
            return None
        with transaction_connection(self._conn):
            approved = self.decide(request_id, status=APPROVED, decided_by=decided_by)
            if approved is not None:
                enable(approved)
        return approved


class InMemoryExtensionInstallRequestStore:
    """The same contract in memory, for tests and offline tools."""

    def __init__(self, *, account_names: Mapping[str, str] | None = None) -> None:
        self._rows: dict[str, ExtensionInstallRequest] = {}
        self._order: list[str] = []
        self._account_names = dict(account_names or {})
        self._decision_lock = RLock()

    def _named(self, row: ExtensionInstallRequest) -> ExtensionInstallRequest:
        return replace(row, account_name=self._account_names.get(row.account_id, ""))

    def create(
        self,
        *,
        account_id: str,
        extension_id: str,
        extension_name: str,
        requested_by: str | None,
        note: str,
    ) -> ExtensionInstallRequest | None:
        if self.pending_for(account_id=account_id, extension_id=extension_id) is not None:
            return None
        row = ExtensionInstallRequest(
            request_id=str(uuid.uuid4()),
            account_id=account_id,
            extension_id=extension_id,
            extension_name=extension_name,
            requested_by=requested_by or "",
            note=note,
            created_at=datetime.now(UTC).isoformat(),
        )
        self._rows[row.request_id] = row
        self._order.append(row.request_id)
        return self._named(row)

    def get(self, request_id: str) -> ExtensionInstallRequest | None:
        row = self._rows.get(_text(request_id))
        return self._named(row) if row is not None else None

    def pending_for(self, *, account_id: str, extension_id: str) -> ExtensionInstallRequest | None:
        for row in self._rows.values():
            if (
                row.account_id == account_id
                and row.extension_id == extension_id
                and row.status == PENDING
            ):
                return self._named(row)
        return None

    def list_for_account(self, account_id: str) -> list[ExtensionInstallRequest]:
        rows = [self._rows[key] for key in reversed(self._order)]
        return [self._named(row) for row in rows if row.account_id == account_id][
            :ACCOUNT_LIST_LIMIT
        ]

    def decide(
        self,
        request_id: str,
        *,
        status: str,
        decided_by: str | None,
        decline_reason: str = "",
    ) -> ExtensionInstallRequest | None:
        with self._decision_lock:
            row = self._rows.get(_text(request_id))
            if row is None or row.status != PENDING:
                return None
            decided = replace(
                row,
                status=status,
                decided_by=decided_by or "",
                decided_at=datetime.now(UTC).isoformat(),
                decline_reason=decline_reason,
            )
            self._rows[row.request_id] = decided
            return self._named(decided)

    def approve(
        self,
        request_id: str,
        *,
        decided_by: str | None,
        enable: Callable[[ExtensionInstallRequest], None],
    ) -> ExtensionInstallRequest | None:
        with self._decision_lock:
            row = self.get(request_id)
            if row is None or row.status != PENDING:
                return None
            enable(row)
            return self.decide(request_id, status=APPROVED, decided_by=decided_by)


def _admin_scope(scope: Any) -> bool:
    """An administrator by principal type; a token also needs ``admin:all``."""
    if scope is None:
        return False
    if not principal_type_has_minimum_role(_text(getattr(scope, "principal_type", "")), "admin"):
        return False
    token_scopes = frozenset(getattr(scope, "token_scopes", frozenset()) or frozenset())
    return not token_scopes or "admin:all" in token_scopes


def can_request_extension_installs(scope: Any) -> bool:
    """Whether the caller asks for an install instead of installing.

    A person whose role holds ``extensions.request`` in one of the account's places; an
    administrator installs directly for the account they act in.
    """
    account_id = _text(getattr(scope, "account_id", "")) if scope is not None else ""
    if not account_id:
        return False
    if _admin_scope(scope):
        return False
    return holds_in_some_place(scope, REQUEST_PERMISSION)


def can_install_from_catalog(scope: Any) -> bool:
    """Whether the caller installs catalog extensions for the account they act in."""
    return bool(_text(getattr(scope, "account_id", ""))) and _admin_scope(scope)


def _bounded(value: Any, *, limit: int, label: str) -> str:
    text = _text(value)
    if len(text) > limit:
        raise ServiceValidationError(f"{label} must be at most {limit} characters")
    return text


def record_install_request_audit(
    get_logger: Callable[[], Any] | None,
    *,
    action: str,
    actor: str,
    row: ExtensionInstallRequest,
) -> None:
    """Write one request change to the action audit trail; a failed write is logged."""
    if get_logger is None:
        return
    try:
        bl = get_logger()
        log_action = getattr(bl, "log_action", None)
        if not callable(log_action):
            return
        log_action(
            project_id=None,
            job_id=None,
            task_id=_AUDIT_TASK,
            task_summary=f"Extension install request {action}",
            agent=_text(actor) or "system",
            action_type=f"extension_install_request_{action}",
            status="ok",
            payload={
                "request_id": row.request_id,
                "account_id": row.account_id,
                "extension_id": row.extension_id,
            },
            result={"status": row.status, "decline_reason": row.decline_reason},
            meta={"audit_category": "extensions", "account_id": row.account_id},
        )
    except Exception as exc:  # the decision stands; a missing audit row is reported
        logger.warning(
            "Extension install request audit write failed for %s: %s", action, type(exc).__name__
        )


class ExtensionInstallRequestService:
    """Request, cancel, list, approve and decline extension install requests."""

    def __init__(
        self,
        *,
        get_store: Callable[[], Any],
        get_install_store: Callable[[], Any],
        catalog_name: Callable[[str], str | None],
        get_audit_logger: Callable[[], Any] | None = None,
        notify_decision: Callable[..., Any] | None = None,
        notify_request: Callable[..., Any] | None = None,
    ) -> None:
        self._get_store = get_store
        self._get_install_store = get_install_store
        self._catalog_name = catalog_name
        self._get_audit_logger = get_audit_logger
        self._notify_decision = notify_decision
        self._notify_request = notify_request

    # --- who may do what --------------------------------------------------------------

    @staticmethod
    def _requester(scope: ScopeContext | None) -> ScopeContext:
        if scope is not None and can_request_extension_installs(scope):
            return scope
        if scope is not None and can_install_from_catalog(scope):
            message = "An administrator installs extensions directly"
            raise ServiceValidationError(
                message, payload={"error": message, "code": INSTALLS_DIRECTLY_CODE}
            )
        raise ServiceForbiddenError(
            "Only a person whose role allows asking for extensions can do this"
        )

    @staticmethod
    def _administrator(scope: ScopeContext | None) -> ScopeContext:
        if scope is None or not can_install_from_catalog(scope):
            raise ServiceForbiddenError("Only an administrator of this account can do this")
        return scope

    def _own(self, request_id: Any, scope: ScopeContext) -> ExtensionInstallRequest | None:
        """The request, or nothing when another account made it."""
        row = self._get_store().get(_text(request_id))
        return row if row is not None and row.account_id == _text(scope.account_id) else None

    @staticmethod
    def _actor(scope: ScopeContext) -> str:
        return _text(scope.actor_id) or _text(scope.user_id)

    def _audit(self, action: str, scope: ScopeContext, row: ExtensionInstallRequest) -> None:
        record_install_request_audit(
            self._get_audit_logger, action=action, actor=self._actor(scope), row=row
        )

    def _display_name(self, row: ExtensionInstallRequest) -> str:
        try:
            name = _text(self._catalog_name(row.extension_id))
        except Exception:  # an unreachable catalog keeps the stored name
            name = ""
        return name or _text(row.extension_name) or row.extension_id

    def _notify(self, row: ExtensionInstallRequest) -> None:
        """Tell the person who asked; a failure leaves the decision."""
        if self._notify_decision is None:
            return
        try:
            self._notify_decision(
                account_id=row.account_id,
                extension_id=row.extension_id,
                extension_name=self._display_name(row),
                approved=row.status == APPROVED,
                reason=row.decline_reason,
                requested_by=row.requested_by,
            )
        except Exception as exc:
            logger.warning(
                "Extension install request %s could not be told to its account: %s",
                row.status,
                type(exc).__name__,
            )

    def _notify_new(self, row: ExtensionInstallRequest) -> None:
        """Tell the account's administrators; a failure leaves the request."""
        if self._notify_request is None:
            return
        try:
            self._notify_request(
                account_id=row.account_id,
                company=row.account_name or row.account_id,
                requester=row.requested_by_name,
                extension_id=row.extension_id,
                extension_name=self._display_name(row),
                note=row.note,
            )
        except Exception as exc:
            logger.warning(
                "A new extension install request could not be told to the account's "
                "administrators: %s",
                type(exc).__name__,
            )

    def _own_install(self, extension_id: str, account_id: str) -> Any:
        """The account's own install of the extension (ADR 0084 section 12)."""
        return self._get_install_store().get(extension_id=extension_id, account_id=account_id)

    def _in_use(self, extension_id: str, account_id: str) -> bool:
        """Whether the account already has the extension installed."""
        return self._own_install(extension_id, account_id) is not None

    @staticmethod
    def _answered() -> ServiceConflictError:
        message = "This request has already been answered"
        return ServiceConflictError(message, payload={"error": message, "code": NOT_PENDING_CODE})

    def _pending(self, row: ExtensionInstallRequest | None) -> ExtensionInstallRequest:
        if row is None:
            raise ServiceNotFoundError("Installation request not found")
        if row.status != PENDING:
            raise self._answered()
        return row

    # --- the account that asks --------------------------------------------------------

    def create(
        self, extension_id: Any, *, note: Any = "", scope: ScopeContext | None
    ) -> dict[str, Any]:
        resolved = self._requester(scope)
        account_id = _text(resolved.account_id)
        normalized_id = _text(extension_id)
        if not CANONICAL_EXTENSION_ID_RE.fullmatch(normalized_id):
            raise ServiceValidationError("Choose an extension from the catalog")
        normalized_note = _bounded(note, limit=MAX_NOTE_CHARS, label="The note")
        if self._in_use(normalized_id, account_id):
            message = "This extension is already installed"
            raise ServiceConflictError(
                message, payload={"error": message, "code": ALREADY_INSTALLED_CODE}
            )
        name = self._catalog_name(normalized_id)
        if name is None:
            raise ServiceNotFoundError(f"Extension '{normalized_id}' is not in the catalog")
        store = self._get_store()
        row = store.create(
            account_id=account_id,
            extension_id=normalized_id,
            extension_name=_text(name)[:MAX_NAME_CHARS],
            requested_by=_uuid_or_none(resolved.user_id),
            note=normalized_note,
        )
        if row is None:
            message = "Installation of this extension has already been requested"
            raise ServiceConflictError(
                message, payload={"error": message, "code": ALREADY_REQUESTED_CODE}
            )
        self._audit("created", resolved, row)
        self._notify_new(row)
        return row.view()

    def cancel(self, request_id: Any, *, scope: ScopeContext | None) -> dict[str, Any]:
        resolved = self._requester(scope)
        store = self._get_store()
        self._pending(self._own(request_id, resolved))
        cancelled = store.decide(
            _text(request_id), status=CANCELLED, decided_by=_uuid_or_none(resolved.user_id)
        )
        if cancelled is None:
            raise self._answered()
        self._audit("cancelled", resolved, cancelled)
        return cancelled.view()

    def list_requests(self, *, scope: ScopeContext | None) -> dict[str, Any]:
        """The caller's own account's requests, newest first."""
        if scope is None or not can_install_from_catalog(scope):
            scope = self._requester(scope)
        rows = self._get_store().list_for_account(_text(scope.account_id))
        return {"items": [row.view() for row in rows]}

    # --- the account's administrator --------------------------------------------------

    def approve(self, request_id: Any, *, scope: ScopeContext | None) -> dict[str, Any]:
        """Approve once the account's own install exists.

        The page installs the extension for the account first, through the catalog
        install call. Without that install the request stays pending.
        """
        resolved = self._administrator(scope)
        store = self._get_store()
        normalized_id = _text(request_id)
        self._pending(self._own(normalized_id, resolved))

        def enable(row: ExtensionInstallRequest) -> None:
            install = self._own_install(row.extension_id, row.account_id)
            if install is None:
                message = "The extension is not installed yet; install it first"
                raise ServiceConflictError(
                    message, payload={"error": message, "code": NOT_INSTALLED_CODE}
                )
            if install.state != InstallState.active:
                raise ServiceValidationError(
                    "The extension is installed but turned off; turn it on first"
                )

        approved = store.approve(
            normalized_id, decided_by=_uuid_or_none(resolved.user_id), enable=enable
        )
        if approved is None:
            self._pending(store.get(normalized_id))
            raise self._answered()
        self._audit("approved", resolved, approved)
        self._notify(approved)
        return approved.view()

    def decline(
        self, request_id: Any, *, reason: Any = "", scope: ScopeContext | None
    ) -> dict[str, Any]:
        resolved = self._administrator(scope)
        normalized_reason = _bounded(reason, limit=MAX_REASON_CHARS, label="The reason")
        store = self._get_store()
        row = self._pending(self._own(request_id, resolved))
        declined = store.decide(
            row.request_id,
            status=DECLINED,
            decided_by=_uuid_or_none(resolved.user_id),
            decline_reason=normalized_reason,
        )
        if declined is None:
            raise self._answered()
        self._audit("declined", resolved, declined)
        self._notify(declined)
        return declined.view()


def default_install_request_store(get_logger: Callable[[], Any]) -> DBExtensionInstallRequestStore:
    """The database store on the logger's connection; refused without a database."""
    try:
        bl = get_logger()
    except Exception as exc:
        raise ServiceUnavailableError("Extension install requests are unavailable") from exc
    conn = getattr(bl, "conn", None) if bl is not None else None
    if conn is None:
        raise ServiceUnavailableError("Extension install requests are unavailable")
    return DBExtensionInstallRequestStore(conn)


def catalog_extension_name(extension_id: str) -> str | None:
    """The catalog's name of ``extension_id``; ``None`` when the catalog does not list it."""
    from core.application.extensions.extension_catalog import (
        ExtensionCatalogError,
        load_extension_catalog,
    )

    try:
        index = load_extension_catalog()
    except ExtensionCatalogError as exc:
        raise ServiceUnavailableError("The extension catalog cannot be reached now") from exc
    item = index.item(extension_id)
    return None if item is None else (_text(item.name) or extension_id)


def build_install_request_service(
    *,
    get_logger: Callable[[], Any],
    get_install_store: Callable[[], Any],
    catalog_name: Callable[[str], str | None] = catalog_extension_name,
    get_store: Callable[[], Any] | None = None,
) -> ExtensionInstallRequestService:
    """The service on the platform stores, as the API composes it."""
    from core.application.extensions.install_request_notifications import (
        build_decision_notifier,
        build_request_notifier,
    )

    return ExtensionInstallRequestService(
        get_store=get_store or (lambda: default_install_request_store(get_logger)),
        get_install_store=get_install_store,
        catalog_name=catalog_name,
        get_audit_logger=get_logger,
        notify_decision=build_decision_notifier(get_logger),
        notify_request=build_request_notifier(get_logger),
    )


__all__ = [
    "APPROVED",
    "CANCELLED",
    "DECLINED",
    "MAX_NOTE_CHARS",
    "MAX_REASON_CHARS",
    "PENDING",
    "DBExtensionInstallRequestStore",
    "ExtensionInstallRequest",
    "ExtensionInstallRequestService",
    "InMemoryExtensionInstallRequestStore",
    "build_install_request_service",
    "can_request_extension_installs",
    "catalog_extension_name",
    "default_install_request_store",
    "record_install_request_audit",
]
