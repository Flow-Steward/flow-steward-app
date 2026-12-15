"""Keeping the active accounts within a lowered ``accounts`` limit (ADR 0082 section 13).

The entitlement source may lower the limit below the number of active accounts
(for example a new grant that allows fewer accounts). Two things then hold:

- :func:`disable_accounts_over_limit` disables the accounts the limit leaves no
  place for: the installation account always stays active, then the oldest other
  active accounts up to the limit; the rest are disabled exactly as an
  administrator disables one (data kept, external sign-in grants revoked, nobody
  can work there) and each is audited as ``account_disable`` with the actor
  :data:`ACCOUNT_LIMIT_ACTOR` and the reason :data:`ACCOUNT_LIMIT_DISABLE_REASON`.
  It runs when a module tells Core the source changed (``container.accounts``) and
  on the control role's periodic pass, so a change that arrives any other way is
  enforced as well. Nothing is ever deleted, and a higher limit later enables
  nothing: an installation administrator enables the accounts they want.
- :func:`account_within_limit` answers, per request, whether an active account
  still has a place, so an account that is active but over the limit (enabled
  directly in the database, or before the pass ran) is refused like a disabled one.

Only a limit a source **defines** counts (:func:`defined_account_limit`). When no
source defines it (an ended grant, no source installed) or it cannot be read,
nothing is disabled and every active account keeps working.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from core.application.auth.account_lifecycle import (
    ACCOUNT_COUNT_PAGE,
    _lifecycle,
    _revoke_external_sign_in,
)
from core.application.auth.account_limit import (
    accounts_over_limit,
    defined_account_limit,
)
from core.application.auth.audit import log_auth_audit_event
from core.application.auth.installation_admin import INSTALLATION_ACCOUNT_ID

_LOG = logging.getLogger(__name__)

#: Who disables an account the limit leaves no place for.
ACCOUNT_LIMIT_ACTOR = "system"
#: The audit reason of such a disable.
ACCOUNT_LIMIT_DISABLE_REASON = "account_limit_exceeded"
#: How often the control role checks the active accounts against the limit; the
#: first check runs when the role starts.
ACCOUNT_LIMIT_SCAN_INTERVAL_SECONDS = 300.0


def _text(value: Any) -> str:
    return str(value or "").strip()


def _active_accounts(store: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = store.list_accounts(
            include_inactive=False, search="", limit=ACCOUNT_COUNT_PAGE, offset=offset
        )
        if not isinstance(page, list):
            raise RuntimeError("accounts cannot be listed")
        rows.extend(dict(row) for row in page if isinstance(row, Mapping))
        if len(page) < ACCOUNT_COUNT_PAGE:
            return [row for row in rows if bool(row.get("is_active", True))]
        offset += ACCOUNT_COUNT_PAGE


def disable_accounts_over_limit(
    store: Any, entitlement_service: Any, *, trigger: str = ""
) -> list[dict[str, Any]]:
    """Disable the active accounts a defined ``accounts`` limit leaves no place for.

    Returns the disabled accounts (empty when the limit is not defined, cannot be
    read, or leaves a place for every active account). Listing and disabling run in
    one account lifecycle transaction, so no create or enable slips in between.
    ``trigger`` names what asked for the pass in the audit entries.
    """
    limit = defined_account_limit(entitlement_service)
    if limit is None:
        return []
    disabled: list[dict[str, Any]] = []
    with _lifecycle(store):
        for row in accounts_over_limit(_active_accounts(store), limit):
            account_id = _text(row.get("account_id"))
            if not account_id or account_id == INSTALLATION_ACCOUNT_ID:
                continue
            account = store.set_account_active(account_id, is_active=False)
            if not account:
                continue
            account = dict(account)
            _revoke_external_sign_in(store, account.get("account_id") or account_id)
            log_auth_audit_event(
                store,
                action="account_disable",
                username=account_id,
                actor=ACCOUNT_LIMIT_ACTOR,
                detail={
                    "account_id": _text(account.get("account_id")) or account_id,
                    "reason": ACCOUNT_LIMIT_DISABLE_REASON,
                    "limit": limit,
                    "trigger": _text(trigger),
                },
            )
            disabled.append(account)
    if disabled:
        _LOG.warning("disabled %d account(s) over the account limit of %d", len(disabled), limit)
    return disabled


def account_within_limit(store: Any, entitlement_service: Any, account_id: str) -> bool:
    """Whether the active ``account_id`` still has a place under a defined limit.

    ``True`` for the installation account, when no limit is defined or readable,
    when the store cannot answer, and for an account that is not active (the
    disabled-account check refuses that one). ``False`` only when the limit is known
    and at least ``limit - 1`` older active accounts besides the installation
    account hold the places.
    """
    account = _text(account_id)
    if not account or account == INSTALLATION_ACCOUNT_ID:
        return True
    limit = defined_account_limit(entitlement_service)
    if limit is None:
        return True
    count_older = getattr(store, "count_older_active_accounts", None)
    if not callable(count_older):
        return True
    try:
        older = count_older(account, excluded_account_id=INSTALLATION_ACCOUNT_ID)
    except Exception as exc:
        _LOG.warning("checking the account limit of a request failed (%s)", type(exc).__name__)
        return True
    if isinstance(older, bool) or not isinstance(older, int):
        return True
    return older < max(limit, 1) - 1


__all__ = [
    "ACCOUNT_LIMIT_ACTOR",
    "ACCOUNT_LIMIT_DISABLE_REASON",
    "ACCOUNT_LIMIT_SCAN_INTERVAL_SECONDS",
    "account_within_limit",
    "disable_accounts_over_limit",
]
