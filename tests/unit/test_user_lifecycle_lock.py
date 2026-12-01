"""Every user lifecycle change serializes on one lock, defined once."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from core.application.auth.user_lifecycle_lock import USER_LIFECYCLE_LOCK_KEY, lock_user_lifecycle

ROOT = Path(__file__).resolve().parents[2]


def test_the_lock_takes_the_transaction_advisory_lock_on_the_shared_key() -> None:
    cur = MagicMock()

    lock_user_lifecycle(cur)

    cur.execute.assert_called_once_with(
        "SELECT pg_advisory_xact_lock(hashtext(%s))", ("flow-steward:user-lifecycle",)
    )
    assert USER_LIFECYCLE_LOCK_KEY == "flow-steward:user-lifecycle"


def test_no_module_keeps_its_own_copy_of_the_lock_key() -> None:
    owner = ROOT / "core/application/auth/user_lifecycle_lock.py"
    copies = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "core").rglob("*.py")
        if path != owner and USER_LIFECYCLE_LOCK_KEY in path.read_text(encoding="utf-8")
    ]

    assert copies == []
