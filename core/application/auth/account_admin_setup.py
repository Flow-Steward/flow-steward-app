"""A company's administrator created by the installation administrator (ADR 0082 s. 8).

The installation administrator is not a member of a company they create, and Core's
user and invitation routes act only in the caller's own company, so a new company has
nobody who could invite its first person. :meth:`AccountsPort.create_account_admin
<core.application.auth.account_lifecycle.AccountsPort.create_account_admin>` closes
that gap without anyone setting a password for someone else:

- the person is created in the company with the ``admin`` role and no usable password
  (:data:`~core.application.auth.external_sign_in_repository.UNUSABLE_PASSWORD_MARKER`,
  a hash that never verifies);
- a single-use password-setup token is stored the way a password reset is
  (``auth_password_resets``: only its SHA-256, with an expiry), so the link
  ``/reset-password?token=...`` opens Core's password page, where the person chooses
  their password under the installation's password rules
  (``/api/auth/password-reset/confirm``). Using it closes it; a later password reset
  replaces it.

The link is returned once to the installation administrator to deliver, and is also
sent by system email when the installation can send email. An address that already
belongs to someone is refused: the link sets a password, so it is only ever made for a
person created by the same call.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from core.application.auth.external_sign_in_repository import UNUSABLE_PASSWORD_MARKER
from core.application.auth.password import password_reset_token_hash
from core.application.auth.permissions import ADMIN_ROLE
from core.application.auth.user_lifecycle_lock import lock_user_lifecycle

#: Days a password-setup link stays usable (the lifetime of an invitation link).
ACCOUNT_ADMIN_SETUP_LIFETIME_DAYS = 14
#: ``auth_password_resets.metadata_jsonb.flow`` of a setup link.
ACCOUNT_ADMIN_SETUP_FLOW = "account_admin_setup"
#: Bytes of randomness in a setup token (the same as a password reset token).
_TOKEN_BYTES = 48
#: Where the person chooses their password.
PASSWORD_SETUP_PATH = "/reset-password"


class AccountAdminExistsError(ValueError):
    """The address already belongs to a person (the message says "already exists")."""


ACCOUNT_ADMIN_EXISTS_MESSAGE = "A person with this email already exists"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _value(row: Any, key: str, index: int) -> Any:
    if row is None:
        return None
    if isinstance(row, Mapping):
        return row.get(key)
    return row[index]


def _iso(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else _text(value)


def new_setup_token() -> str:
    """A fresh, unguessable setup token (URL-safe)."""
    return secrets.token_urlsafe(_TOKEN_BYTES)


def setup_token_hash(token: str) -> str:
    """The stored form of a setup token: the same SHA-256 a password reset token uses."""
    return password_reset_token_hash(_text(token))


def password_setup_link(base_url: str, token: str) -> str:
    """The link to the password page; relative when no public URL is configured."""
    return f"{_text(base_url).rstrip('/')}{PASSWORD_SETUP_PATH}?token={quote(_text(token))}"


def insert_account_admin(
    cur: Any,
    *,
    account_id: str,
    email: str,
    token_hash: str,
    requested_by: str,
    lifetime_days: int = ACCOUNT_ADMIN_SETUP_LIFETIME_DAYS,
) -> dict[str, str]:
    """Create the administrator of ``account_id`` and their setup token, on ``cur``.

    The caller holds the transaction. Under the user-lifecycle lock: refused with
    :class:`AccountAdminExistsError` when any person (deleted ones included, the
    username stays taken) has the address; otherwise the person is inserted without a
    usable password, with ``account_id`` as their home and only membership holding the
    ``admin`` role, and the setup token is stored. Returns ``user_id`` and the token's
    ``expires_at``.
    """
    address = _text(email).lower()
    lock_user_lifecycle(cur)
    cur.execute("SELECT 1 FROM users WHERE lower(username) = %s LIMIT 1", (address,))
    if cur.fetchone() is not None:
        raise AccountAdminExistsError(ACCOUNT_ADMIN_EXISTS_MESSAGE)
    cur.execute(
        """
        INSERT INTO users
            (username, password_hash, display_name, is_active, must_change_password, account_id)
        VALUES (%s, %s, %s, true, false, %s)
        RETURNING id::text AS id
        """,
        (address, UNUSABLE_PASSWORD_MARKER, address, _text(account_id)),
    )
    user_id = _text(_value(cur.fetchone(), "id", 0))
    if not user_id:
        raise RuntimeError("the administrator could not be created")
    cur.execute(
        """
        INSERT INTO user_account_memberships (user_id, account_id, is_default, role_id)
        VALUES (%s, %s, true, (SELECT r.id FROM roles AS r WHERE r.key = %s))
        RETURNING role_id
        """,
        (user_id, _text(account_id), ADMIN_ROLE),
    )
    if _value(cur.fetchone(), "role_id", 0) is None:
        # Without the role the person could sign in to nothing: undo it all.
        raise RuntimeError("the admin role is not available")
    cur.execute(
        """
        INSERT INTO auth_password_resets
            (user_id, token_hash, expires_at, requested_by, metadata_jsonb)
        VALUES (%s, %s, now() + make_interval(days => %s), %s, %s)
        RETURNING expires_at AS expires_at
        """,
        (
            user_id,
            _text(token_hash),
            int(lifetime_days),
            _text(requested_by),
            json.dumps({"flow": ACCOUNT_ADMIN_SETUP_FLOW, "account_id": _text(account_id)}),
        ),
    )
    expires_at = _iso(_value(cur.fetchone(), "expires_at", 0))
    return {"user_id": user_id, "expires_at": expires_at}


__all__ = [
    "ACCOUNT_ADMIN_EXISTS_MESSAGE",
    "ACCOUNT_ADMIN_SETUP_FLOW",
    "ACCOUNT_ADMIN_SETUP_LIFETIME_DAYS",
    "PASSWORD_SETUP_PATH",
    "AccountAdminExistsError",
    "insert_account_admin",
    "new_setup_token",
    "password_setup_link",
    "setup_token_hash",
]
