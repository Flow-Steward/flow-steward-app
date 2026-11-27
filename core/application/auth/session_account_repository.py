"""Persistence for changing the acting account of an existing auth session."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

_SWITCH_SESSION_ACCOUNT_SQL = """
UPDATE auth_sessions
SET account_id = %s,
    last_seen_at = now(),
    updated_at = now()
WHERE session_token_hash = %s
  AND user_id = %s
  AND revoked = false
  AND expires_at > now()
"""
#: The same, where sessions record their method: only a local session moves (ADR 0083).
_SWITCH_LOCAL_SESSION_ACCOUNT_SQL = """
UPDATE auth_sessions
SET account_id = %s,
    last_seen_at = now(),
    updated_at = now()
WHERE session_token_hash = %s
  AND user_id = %s
  AND revoked = false
  AND expires_at > now()
  AND auth_method = 'local'
"""
#: A session of an installation-wide sign-in method moves too (ADR 0083 amendment of
#: 2026-11-27): it is the person's own sign-in, not one company's.
_SWITCH_INSTALLATION_WIDE_SESSION_ACCOUNT_SQL = """
UPDATE auth_sessions s
SET account_id = %s,
    last_seen_at = now(),
    updated_at = now()
WHERE s.session_token_hash = %s
  AND s.user_id = %s
  AND s.revoked = false
  AND s.expires_at > now()
  AND s.auth_method = 'external'
  AND EXISTS (
      SELECT 1 FROM external_identities ei
       WHERE ei.id = s.external_identity_id AND ei.method = ANY(%s))
"""


def switch_session_account(
    cursor: Any,
    *,
    account_id: str,
    token_hash: str,
    user_id: str,
    installation_wide_methods: Sequence[str] | None,
    records_auth_method: bool,
) -> bool:
    """Update the live session in the caller's transaction if its method permits it."""
    parameters = (account_id, token_hash, user_id)
    if installation_wide_methods is not None:
        cursor.execute(
            _SWITCH_INSTALLATION_WIDE_SESSION_ACCOUNT_SQL,
            (*parameters, list(installation_wide_methods)),
        )
    else:
        cursor.execute(
            _SWITCH_LOCAL_SESSION_ACCOUNT_SQL
            if records_auth_method
            else _SWITCH_SESSION_ACCOUNT_SQL,
            parameters,
        )
    return int(getattr(cursor, "rowcount", 0) or 0) > 0
