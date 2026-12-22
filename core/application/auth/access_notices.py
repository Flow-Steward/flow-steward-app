"""In-app messages about a person's own access to a company (ADR 0085 §4).

When a person is given a role in a company, or loses their membership there, they
are told in the bell (:mod:`core.application.notifications.in_app`), in their own
language (``users.locale``):

* granted: "You now have access to <Company> as <Role>." in that company;
* removed: "Your access to <Company> was removed. If this is a mistake, contact your
  administrator." in the company their session moved to (the bell shows a company's
  own messages only), or in the company itself when the person keeps a membership
  there without a role.

Both are written on the caller's cursor, inside the change's transaction, and never
fail the change (:func:`~core.application.notifications.in_app.notify_in_transaction`).
"""

from __future__ import annotations

from typing import Any

from core.application.notifications.in_app import notify_in_transaction

#: ``event_type`` of the messages; the app shell shows a removal once as a banner.
ACCESS_GRANTED_KIND = "account.access_granted"
ACCESS_REMOVED_KIND = "account.access_removed"

GRANTED_KEY = "notifications.account_access_granted"
GRANTED_DEFAULT = "You now have access to {company} as {role}."
REMOVED_KEY = "notifications.account_access_removed"
REMOVED_DEFAULT = (
    "Your access to {company} was removed. If this is a mistake, contact your administrator."
)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _first(row: Any, key: str) -> Any:
    if row is None:
        return None
    if isinstance(row, dict):
        return row.get(key)
    return row[0]


def _company_name(cur: Any, account_id: str) -> str:
    cur.execute(
        "SELECT display_name FROM accounts WHERE id::text = %s",
        (account_id,),
    )
    return _text(_first(cur.fetchone(), "display_name")) or account_id


def _locale(cur: Any, user_id: str) -> str:
    cur.execute("SELECT locale FROM users WHERE id::text = %s", (user_id,))
    return _text(_first(cur.fetchone(), "locale"))


def _say(key: str, default: str, locale: str, **params: str) -> str:
    from core.application.settings.ui_i18n import translate_ui_text

    return translate_ui_text(key, locale=locale or "en", default=default, params=params)


def role_label(role: str, locale: str = "") -> str:
    """A system role's name in the reader's language; any other label as given."""
    key = _text(role)
    if key.lower() in {"viewer", "operator", "admin"}:
        defaults = {"viewer": "Viewer", "operator": "Operator", "admin": "Admin"}
        return _say(f"users.role.{key.lower()}", defaults[key.lower()], locale)
    return key


def notify_access_granted(cur: Any, *, user_id: str, account_id: str, role: str) -> int:
    """Tell ``user_id`` that they now work in ``account_id`` as ``role``."""
    user, account = _text(user_id), _text(account_id)
    if not user or not account or not _text(role):
        return 0
    locale = _locale(cur, user)
    title = _say(
        GRANTED_KEY,
        GRANTED_DEFAULT,
        locale,
        company=_company_name(cur, account),
        role=role_label(role, locale),
    )
    return notify_in_transaction(
        cur, user_ids=[user], account_id=account, kind=ACCESS_GRANTED_KIND, title=title
    )


def notify_access_removed(
    cur: Any, *, user_id: str, removed_account_id: str, deliver_in_account_id: str
) -> int:
    """Tell ``user_id`` that ``removed_account_id`` was taken away, in the bell of
    ``deliver_in_account_id`` (the company they work in now)."""
    user, removed = _text(user_id), _text(removed_account_id)
    deliver = _text(deliver_in_account_id)
    if not user or not removed or not deliver:
        return 0
    title = _say(
        REMOVED_KEY, REMOVED_DEFAULT, _locale(cur, user), company=_company_name(cur, removed)
    )
    return notify_in_transaction(
        cur, user_ids=[user], account_id=deliver, kind=ACCESS_REMOVED_KIND, title=title
    )


__all__ = [
    "ACCESS_GRANTED_KIND",
    "ACCESS_REMOVED_KIND",
    "notify_access_granted",
    "notify_access_removed",
    "role_label",
]
