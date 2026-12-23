"""Telling administrators about extension install requests (ADR 0084).

When a company asks for an extension, every active administrator of the installation
account (the only people who may install it) is told: in-app, in the installation
account, with a link to the requests, and by system email. When the installation
administrator approves or declines it, every active administrator of the account that
asked gets the outcome the same way, and so does the person who asked when their role, not
administration, let them ask (ADR 0076 section 8c). In the installation account, whose
administrators answer themselves, only that person is told. An approval names the
extension that is now available, with a link to its page; a decline carries the reason
when one was given.
No other account is told.

The in-app notification is written whether or not system email is configured.
Without a confirmed system email sender no email is sent. A failure to tell anyone is
logged and never undoes or fails the request or the decision.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from core.application.auth.membership_roles import ACCOUNT_ADMIN_PREDICATE
from core.infrastructure.db.db_pool import transaction_connection

logger = logging.getLogger(__name__)

#: The page of one extension in the product.
EXTENSION_PAGE_PATH = "/extensions/{extension_id}"
#: In-app notification kinds of a decided request.
APPROVED_KIND = "extension_install_request_approved"
DECLINED_KIND = "extension_install_request_declined"
REQUESTED_KIND = "extension_install_requested"

_ADMINS_SQL = f"""
    SELECT u.username, u.display_name, u.locale, u.id
      FROM users AS u
     WHERE u.deleted_at IS NULL
       AND u.is_active
       AND {ACCOUNT_ADMIN_PREDICATE}
     ORDER BY u.username
"""  # nosec B608 - a constant predicate.
#: The person who asked, while they are active and still belong to the account.
_REQUESTER_SQL = """
    SELECT u.username, u.display_name, u.locale, u.id
      FROM users AS u
     WHERE CAST(u.id AS TEXT) = %s
       AND u.deleted_at IS NULL
       AND u.is_active
       AND EXISTS (
           SELECT 1
             FROM user_account_memberships AS m
            WHERE m.user_id = u.id
              AND CAST(m.account_id AS TEXT) = %s)
"""


def _text(value: Any) -> str:
    return str(value or "").strip()


@dataclass(frozen=True)
class AccountAdmin:
    """One administrator of the asking account, as an email and in-app recipient."""

    email: str
    display_name: str = ""
    locale: str = ""
    user_id: str = ""


def _row_value(row: Any, index: int, key: str) -> Any:
    return row.get(key) if isinstance(row, Mapping) else row[index]


def account_admins(conn: Any, account_id: str) -> list[AccountAdmin]:
    """Active administrators of ``account_id``; nobody from any other account."""
    if not _text(account_id):
        return []
    with transaction_connection(conn) as tx, tx.cursor() as cur:
        cur.execute(_ADMINS_SQL, (_text(account_id),))
        rows = cur.fetchall() or ()
    return _recipients(rows)


def account_requester(conn: Any, account_id: str, user_id: str) -> list[AccountAdmin]:
    """The person who asked, or nobody when they left the account."""
    if not _text(account_id) or not _text(user_id):
        return []
    with transaction_connection(conn) as tx, tx.cursor() as cur:
        cur.execute(_REQUESTER_SQL, (_text(user_id), _text(account_id)))
        rows = cur.fetchall() or ()
    return _recipients(rows)


def _recipients(rows: Any) -> list[AccountAdmin]:
    admins = []
    for row in rows:
        email = _text(_row_value(row, 0, "username"))
        if email:
            admins.append(
                AccountAdmin(
                    email=email,
                    display_name=_text(_row_value(row, 1, "display_name")),
                    locale=_text(_row_value(row, 2, "locale")),
                    user_id=_text(_row_value(row, 3, "id")),
                )
            )
    return admins


def extension_page_path(extension_id: str) -> str:
    """The extension's page in the product, as a same-origin path."""
    return EXTENSION_PAGE_PATH.format(extension_id=quote(_text(extension_id), safe=""))


def extension_page_url(extension_id: str) -> str:
    """The extension's page at the installation's public address, or the bare path."""
    from core.application.auth.inbound_oauth_policy import current_oauth_environment
    from core.infrastructure.public_identity import public_origin

    path = extension_page_path(extension_id)
    origin = public_origin(current_oauth_environment().as_identity_mapping())
    return f"{origin.rstrip('/')}{path}" if origin else path


def _default_send(**kwargs: Any) -> Mapping[str, Any]:
    from core.application.extensions.system_email import (
        send_extension_install_request_decided_email,
    )

    return send_extension_install_request_decided_email(**kwargs)


def _default_email_available() -> bool:
    from core.application.extensions.system_email import system_email_available

    return system_email_available()


def in_app_decision_message(
    *, extension_id: str, extension_name: str, approved: bool, reason: str = ""
) -> dict[str, Any]:
    """The in-app notification of one decided request: kind, title, body and link."""
    name = _text(extension_name) or _text(extension_id)
    if approved:
        title = f"Your request to install {name} was approved."
        body = "The extension is ready to use."
        kind = APPROVED_KIND
    else:
        title = f"Your request for {name} was declined."
        body = f"Reason: {_text(reason)}" if _text(reason) else ""
        kind = DECLINED_KIND
    return {
        "kind": kind,
        "title": title,
        "body": body,
        "link": extension_page_path(extension_id),
    }


@dataclass
class _AdminNotifier:
    """Tell the administrators of one account: in-app and, when it can be sent, by email.

    ``write_in_app`` leaves the in-app notification (``notify``'s keyword arguments);
    without it only email is sent. A failure to tell anyone is logged and returned in
    the summary, never raised.
    """

    list_admins: Callable[[str], list[AccountAdmin]]
    email_available: Callable[[], bool] = _default_email_available
    write_in_app: Callable[..., int] | None = None

    def _deliver(
        self,
        account_id: str,
        *,
        in_app: Mapping[str, Any],
        send_one: Callable[[AccountAdmin], Mapping[str, Any]],
        what: str,
        told: Callable[[], list[AccountAdmin]] | None = None,
    ) -> dict[str, int]:
        summary = {"recipients": 0, "sent": 0, "failed": 0, "in_app": 0}
        email_available = self.email_available()
        if not email_available and self.write_in_app is None:
            return summary
        admins = self.list_admins(account_id) if told is None else told()
        summary["recipients"] = len(admins)
        if not admins:
            return summary
        summary["in_app"] = self._write_in_app(admins, account_id, in_app, what)
        if not email_available:
            return summary
        for admin in admins:
            try:
                result = send_one(admin)
            except Exception as exc:
                logger.warning("%s email failed: %s", what, type(exc).__name__)
                summary["failed"] += 1
                continue
            if result.get("ok"):
                summary["sent"] += 1
            else:
                logger.warning(
                    "%s email was not sent: %s", what, _text(result.get("reason")) or "unknown"
                )
                summary["failed"] += 1
        return summary

    def _write_in_app(
        self,
        admins: list[AccountAdmin],
        account_id: str,
        message: Mapping[str, Any],
        what: str,
    ) -> int:
        """The in-app rows written; a failure is logged and leaves the email."""
        if self.write_in_app is None:
            return 0
        user_ids = [admin.user_id for admin in admins if admin.user_id]
        if not user_ids:
            return 0
        try:
            return int(self.write_in_app(user_ids=user_ids, account_id=account_id, **message) or 0)
        except Exception as exc:
            logger.warning("%s in-app notification failed: %s", what, type(exc).__name__)
            return 0


@dataclass
class InstallRequestDecisionNotifier(_AdminNotifier):
    """Tell the asking account's administrators, and who asked, about one decided request."""

    find_requester: Callable[[str, str], list[AccountAdmin]] | None = None

    send_email: Callable[..., Mapping[str, Any]] = _default_send
    extension_url: Callable[[str], str] = extension_page_url

    def __call__(
        self,
        *,
        account_id: str,
        extension_id: str,
        extension_name: str,
        approved: bool,
        reason: str = "",
        requested_by: str = "",
    ) -> dict[str, int]:
        name = _text(extension_name) or _text(extension_id)

        def send_one(admin: AccountAdmin) -> Mapping[str, Any]:
            return self.send_email(
                recipient=admin.email,
                approved=approved,
                extension=name,
                extension_url=self.extension_url(extension_id) if approved else "",
                reason=_text(reason),
                display_name=admin.display_name or admin.email,
                locale=admin.locale,
            )

        return self._deliver(
            account_id,
            in_app=in_app_decision_message(
                extension_id=extension_id,
                extension_name=extension_name,
                approved=approved,
                reason=reason,
            ),
            send_one=send_one,
            what="Extension install request outcome",
            told=lambda: self._told(account_id, requested_by),
        )

    def _told(self, account_id: str, requested_by: str) -> list[AccountAdmin]:
        from core.application.auth.installation_admin import is_installation_account

        admins = [] if is_installation_account(account_id) else self.list_admins(account_id)
        if self.find_requester is None or not _text(requested_by):
            return admins
        known = {admin.user_id for admin in admins if admin.user_id}
        if _text(requested_by) in known:
            return admins
        return [*admins, *self.find_requester(account_id, requested_by)]


#: Where the installation administrator answers install requests.
REQUESTS_PAGE_PATH = "/extensions"


def _default_send_requested(**kwargs: Any) -> Mapping[str, Any]:
    from core.application.extensions.system_email import send_extension_install_requested_email

    return send_extension_install_requested_email(**kwargs)


def requests_page_url() -> str:
    """The install requests page at the installation's public address, or the bare path."""
    from core.application.auth.inbound_oauth_policy import current_oauth_environment
    from core.infrastructure.public_identity import public_origin

    origin = public_origin(current_oauth_environment().as_identity_mapping())
    return f"{origin.rstrip('/')}{REQUESTS_PAGE_PATH}" if origin else REQUESTS_PAGE_PATH


def in_app_request_message(
    *, company: str, extension_id: str, extension_name: str, note: str = ""
) -> dict[str, Any]:
    """The in-app notification of one new request: kind, title, body and link."""
    name = _text(extension_name) or _text(extension_id)
    who = _text(company) or "A company"
    return {
        "kind": REQUESTED_KIND,
        "title": f"{who} asks to install {name}.",
        "body": f"Note: {_text(note)}" if _text(note) else "",
        "link": REQUESTS_PAGE_PATH,
    }


@dataclass
class InstallRequestCreatedNotifier(_AdminNotifier):
    """Tell the installation administrators that a company asks for an extension.

    They are the administrators of the installation account, the only people who may
    install it; the message is theirs in that account.
    """

    send_email: Callable[..., Mapping[str, Any]] = _default_send_requested
    requests_url: Callable[[], str] = requests_page_url

    def __call__(
        self,
        *,
        company: str,
        requester: str,
        extension_id: str,
        extension_name: str,
        note: str = "",
    ) -> dict[str, int]:
        from core.application.auth.installation_admin import INSTALLATION_ACCOUNT_ID

        name = _text(extension_name) or _text(extension_id)

        def send_one(admin: AccountAdmin) -> Mapping[str, Any]:
            return self.send_email(
                recipient=admin.email,
                company=_text(company),
                requester=_text(requester) or _text(company),
                extension=name,
                requests_url=self.requests_url(),
                note=_text(note),
                display_name=admin.display_name or admin.email,
                locale=admin.locale,
            )

        return self._deliver(
            INSTALLATION_ACCOUNT_ID,
            in_app=in_app_request_message(
                company=company, extension_id=extension_id, extension_name=extension_name, note=note
            ),
            send_one=send_one,
            what="Extension install request",
        )


def _platform_admins(get_logger: Callable[[], Any]) -> Callable[[str], list[AccountAdmin]]:
    def _admins(account_id: str) -> list[AccountAdmin]:
        conn = getattr(get_logger(), "conn", None)
        if conn is None:
            return []
        return account_admins(conn, account_id)

    return _admins


def _platform_requester(
    get_logger: Callable[[], Any],
) -> Callable[[str, str], list[AccountAdmin]]:
    def _requester(account_id: str, user_id: str) -> list[AccountAdmin]:
        conn = getattr(get_logger(), "conn", None)
        return [] if conn is None else account_requester(conn, account_id, user_id)

    return _requester


def _platform_in_app(get_logger: Callable[[], Any]) -> Callable[..., int]:
    def _in_app(**values: Any) -> int:
        from core.application.notifications.in_app import notify

        conn = getattr(get_logger(), "conn", None)
        if conn is None:
            return 0
        return notify(conn, **values)

    return _in_app


def build_decision_notifier(get_logger: Callable[[], Any]) -> InstallRequestDecisionNotifier:
    """The decision notifier on the platform database, as the API composes it."""
    return InstallRequestDecisionNotifier(
        list_admins=_platform_admins(get_logger),
        write_in_app=_platform_in_app(get_logger),
        find_requester=_platform_requester(get_logger),
    )


def build_request_notifier(get_logger: Callable[[], Any]) -> InstallRequestCreatedNotifier:
    """The new-request notifier on the platform database, as the API composes it."""
    return InstallRequestCreatedNotifier(
        list_admins=_platform_admins(get_logger), write_in_app=_platform_in_app(get_logger)
    )


__all__ = [
    "APPROVED_KIND",
    "DECLINED_KIND",
    "EXTENSION_PAGE_PATH",
    "REQUESTED_KIND",
    "REQUESTS_PAGE_PATH",
    "AccountAdmin",
    "InstallRequestCreatedNotifier",
    "InstallRequestDecisionNotifier",
    "account_admins",
    "account_requester",
    "build_decision_notifier",
    "build_request_notifier",
    "extension_page_path",
    "extension_page_url",
    "in_app_decision_message",
    "in_app_request_message",
]
