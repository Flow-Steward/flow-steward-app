"""Who may receive a personal access token, decided inside the issuing transaction.

The token store owns the row it inserts; this policy owns the eligibility rule
that guards it: an active membership in an active account, an account role, and
an issuing session or token that is still valid. It runs on the store's own
cursor after the user-lifecycle lock, so a concurrent membership removal or role
change cannot slip between the check and the insert.
"""

from __future__ import annotations

from typing import Any

from core.application.auth.principal import PatIssuanceForbiddenError
from core.application.auth.user_lifecycle_lock import lock_user_lifecycle
from core.infrastructure.db.membership_role_reader import MEMBERSHIP_ROLE_SQL


def _require_active_pat_membership(cur: Any, user_id: str, account_id: str) -> None:
    cur.execute(
        """
        SELECT 1 FROM user_account_memberships AS m
        JOIN users AS u ON u.id = m.user_id AND u.is_active
        JOIN accounts AS a ON a.id = m.account_id AND a.is_active
        WHERE m.user_id = %s AND m.account_id = %s
        """,
        (user_id, account_id),
    )
    if cur.fetchone() is None:
        raise PatIssuanceForbiddenError("An active membership is required to issue a token")


_ACTIVE_SESSION_ISSUER = """
    SELECT 1 FROM auth_sessions
    WHERE id = %s AND user_id = %s AND account_id = %s
      AND NOT revoked AND expires_at > now()
    FOR SHARE
"""
_ACTIVE_PAT_ISSUER = """
    SELECT 1 FROM personal_access_tokens
    WHERE id = %s AND user_id = %s AND account_id = %s
      AND NOT revoked AND (expires_at IS NULL OR expires_at > now())
    FOR SHARE
"""


def _require_active_pat_issuer(
    cur: Any, user_id: str, account_id: str, session_id: str, pat_id: str
) -> None:
    for statement, credential_id in (
        (_ACTIVE_SESSION_ISSUER, session_id),
        (_ACTIVE_PAT_ISSUER, pat_id),
    ):
        if not credential_id:
            continue
        cur.execute(statement, (credential_id, user_id, account_id))
        if cur.fetchone() is None:
            raise PatIssuanceForbiddenError("The issuing credential is no longer valid")


class PatIssuancePolicyMixin:
    """Compose onto a store that has ``create_pat`` and the schema probes.

    ``PlatformLoggerPersonalAccessTokensMixin.create_pat`` calls
    ``_authorize_pat_issuance`` inside its transaction and refuses to issue a
    token on a store that was composed without this policy.
    """

    def _authorize_pat_issuance(
        self,
        cur: Any,
        *,
        user_id: str,
        account_id: str,
        issuer_session_id: str,
        issuer_pat_id: str,
    ) -> None:
        # Membership removal and role changes take this same transaction lock.
        lock_user_lifecycle(cur)
        if self._table_exists("user_account_memberships"):  # type: ignore[attr-defined]
            _require_active_pat_membership(cur, user_id, account_id)
            if self._column_exists("user_account_memberships", "role_id"):  # type: ignore[attr-defined]
                cur.execute(MEMBERSHIP_ROLE_SQL, (user_id, account_id))
                if cur.fetchone() is None:
                    raise PatIssuanceForbiddenError("An account role is required to issue a token")
        _require_active_pat_issuer(cur, user_id, account_id, issuer_session_id, issuer_pat_id)


__all__ = ["PatIssuancePolicyMixin"]
