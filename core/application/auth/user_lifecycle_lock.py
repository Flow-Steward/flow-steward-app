"""The transaction lock every user, membership and role lifecycle change takes.

Membership removal, role changes, invitations, ownership transfers, external
sign-in provisioning and personal-token issuance all serialize on this one key,
so "last administrator" and "still a member" checks never race each other.
"""

from __future__ import annotations

from typing import Any

USER_LIFECYCLE_LOCK_KEY = "flow-steward:user-lifecycle"
_LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext(%s))"


def lock_user_lifecycle(cur: Any) -> None:
    """Hold the user-lifecycle lock until the cursor's transaction ends."""
    cur.execute(_LOCK_SQL, (USER_LIFECYCLE_LOCK_KEY,))
