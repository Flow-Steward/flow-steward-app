"""Telling a company that its extension install request was decided (ADR 0084).

When the installation administrator approves or declines a request, every active
administrator of the account that asked gets the outcome as an in-app notification
and by system email: an approval names the extension that is now available, with a
link to its page; a decline carries the reason when one was given. No other account
is told.

The in-app notification is written whether or not system email is configured.
Without a confirmed system email sender no email is sent. A failure to tell anyone is
logged and never undoes or fails the decision.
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

_ADMINS_SQL = f"""
    SELECT u.username, u.display_name, u.locale, u.id
      FROM users AS u
     WHERE u.deleted_at IS NULL
       AND u.is_active
       AND {ACCOUNT_ADMIN_PREDICATE}
     ORDER BY u.username
"""  # nosec B608 - a constant predicate.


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
        title = f"{name} is now available in your company."
        kind = APPROVED_KIND
    else:
        title = f"Your request for {name} was declined."
        kind = DECLINED_KIND
    return {
        "kind": kind,
        "title": title,
        "body": f"Reason: {_text(reason)}" if _text(reason) else "",
        "link": extension_page_path(extension_id),
    }


@dataclass
class InstallRequestDecisionNotifier:
    """Tell the asking account's administrators about one decided request.

    ``write_in_app`` leaves the in-app notification (``notify``'s keyword arguments);
    without it only email is sent.
    """

    list_admins: Callable[[str], list[AccountAdmin]]
    send_email: Callable[..., Mapping[str, Any]] = _default_send
    email_available: Callable[[], bool] = _default_email_available
    extension_url: Callable[[str], str] = extension_page_url
    write_in_app: Callable[..., int] | None = None

    def __call__(
        self,
        *,
        account_id: str,
        extension_id: str,
        extension_name: str,
        approved: bool,
        reason: str = "",
    ) -> dict[str, int]:
        summary = {"recipients": 0, "sent": 0, "failed": 0, "in_app": 0}
        email_available = self.email_available()
        if not email_available and self.write_in_app is None:
            return summary
        admins = self.list_admins(account_id)
        summary["recipients"] = len(admins)
        if not admins:
            return summary
        summary["in_app"] = self._write_in_app(
            admins,
            account_id=account_id,
            extension_id=extension_id,
            extension_name=extension_name,
            approved=approved,
            reason=reason,
        )
        if not email_available:
            return summary
        url = self.extension_url(extension_id) if approved else ""
        name = _text(extension_name) or _text(extension_id)
        for admin in admins:
            try:
                result = self.send_email(
                    recipient=admin.email,
                    approved=approved,
                    extension=name,
                    extension_url=url,
                    reason=_text(reason),
                    display_name=admin.display_name or admin.email,
                    locale=admin.locale,
                )
            except Exception as exc:
                logger.warning(
                    "Extension install request outcome email failed: %s", type(exc).__name__
                )
                summary["failed"] += 1
                continue
            if result.get("ok"):
                summary["sent"] += 1
            else:
                logger.warning(
                    "Extension install request outcome email was not sent: %s",
                    _text(result.get("reason")) or "unknown",
                )
                summary["failed"] += 1
        return summary

    def _write_in_app(
        self,
        admins: list[AccountAdmin],
        *,
        account_id: str,
        extension_id: str,
        extension_name: str,
        approved: bool,
        reason: str,
    ) -> int:
        """The in-app rows written; a failure is logged and leaves the email."""
        if self.write_in_app is None:
            return 0
        user_ids = [admin.user_id for admin in admins if admin.user_id]
        if not user_ids:
            return 0
        try:
            return int(
                self.write_in_app(
                    user_ids=user_ids,
                    account_id=account_id,
                    **in_app_decision_message(
                        extension_id=extension_id,
                        extension_name=extension_name,
                        approved=approved,
                        reason=reason,
                    ),
                )
                or 0
            )
        except Exception as exc:
            logger.warning(
                "Extension install request in-app notification failed: %s", type(exc).__name__
            )
            return 0


def build_decision_notifier(get_logger: Callable[[], Any]) -> InstallRequestDecisionNotifier:
    """The notifier on the platform database, as the API composes it."""

    def _admins(account_id: str) -> list[AccountAdmin]:
        conn = getattr(get_logger(), "conn", None)
        if conn is None:
            return []
        return account_admins(conn, account_id)

    def _in_app(**values: Any) -> int:
        from core.application.notifications.user_notifications import notify

        conn = getattr(get_logger(), "conn", None)
        if conn is None:
            return 0
        return notify(conn, **values)

    return InstallRequestDecisionNotifier(list_admins=_admins, write_in_app=_in_app)


__all__ = [
    "APPROVED_KIND",
    "DECLINED_KIND",
    "EXTENSION_PAGE_PATH",
    "AccountAdmin",
    "InstallRequestDecisionNotifier",
    "account_admins",
    "build_decision_notifier",
    "extension_page_path",
    "extension_page_url",
    "in_app_decision_message",
]
