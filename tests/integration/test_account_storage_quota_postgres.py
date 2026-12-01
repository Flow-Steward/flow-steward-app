"""Storage accounting remains atomic across concurrent Postgres sessions."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from uuid import uuid4

import pytest

from core.application.settings.account_storage_quota import (
    AccountStorageQuota,
    StorageQuotaExceededError,
    StorageQuotaIdentityConflictError,
    StorageQuotaInventoryRequiredError,
    StorageReservation,
    initialize_empty_storage_account,
)
from core.infrastructure.db import psycopg_runtime

pytestmark = pytest.mark.integration


@pytest.fixture
def storage_accounts(disposable_db):
    accounts = [str(uuid4()), str(uuid4())]
    with closing(psycopg_runtime.connect(disposable_db.dsn)) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO accounts (id, account_key, display_name) VALUES (%s, %s, %s)",
                [(account, account, account) for account in accounts],
            )
        conn.commit()
    return disposable_db.dsn, accounts


def test_storage_reservations_serialize_within_one_account(storage_accounts):
    dsn, (account_a, account_b) = storage_accounts
    barrier = Barrier(2)

    def reserve(key):
        with closing(psycopg_runtime.connect(dsn)) as conn:
            conn.autocommit = True
            quota = AccountStorageQuota(conn)
            barrier.wait(timeout=10)
            try:
                return key, quota.reserve(account_a, key, 9, 10)
            except StorageQuotaExceededError:
                return key, None

    with closing(psycopg_runtime.connect(dsn)) as conn:
        conn.autocommit = True
        quota = AccountStorageQuota(conn)
        quota.mark_inventory_ready(account_a, {})
        quota.mark_inventory_ready(account_b, {})
        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(reserve, key) for key in ("one", "two")]
            outcomes = [future.result(timeout=15) for future in futures]

        [winner] = [key for key, state in outcomes if state is StorageReservation.ACQUIRED]
        assert sum(state is None for _, state in outcomes) == 1
        with pytest.raises(StorageQuotaIdentityConflictError) as conflict:
            quota.reserve(account_b, winner, 10, 10)
        assert account_a not in str(conflict.value.payload)
        assert quota.reserve(account_b, "independent", 10, 10) is StorageReservation.ACQUIRED
        assert quota.reserve(account_a, winner, 9, 10) is StorageReservation.RESERVED
        assert quota.snapshot(account_a).reserved_bytes == 9
        with pytest.raises(ValueError, match="reservation"):
            quota.commit(account_a, winner, 10)
        assert quota.commit(account_a, winner, 5)
        assert quota.commit(account_a, winner, 5)
        assert quota.reserve(account_a, winner, 9, 10) is StorageReservation.COMMITTED
        assert quota.snapshot(account_a).used_bytes == 5
        assert quota.snapshot(account_a).reserved_bytes == 0

        assert quota.release(account_a, winner)
        assert not quota.release(account_a, winner)
        assert not quota.commit(account_a, winner, 5)
        assert quota.reserve(account_a, winner, 9, 10) is StorageReservation.CLOSED
        assert quota.snapshot(account_b).reserved_bytes == 10


def test_quota_requires_inventory_and_retains_history(storage_accounts):
    dsn, (account_a, account_b) = storage_accounts
    with closing(psycopg_runtime.connect(dsn)) as conn:
        conn.autocommit = True
        quota = AccountStorageQuota(conn)
        assert not quota.snapshot(account_a).inventory_ready
        with pytest.raises(StorageQuotaInventoryRequiredError):
            quota.reserve(account_a, "new", 1, 10)

        assert quota.reserve(account_a, "unlimited", 2, None) is StorageReservation.ACQUIRED
        assert quota.commit(account_a, "unlimited")
        with pytest.raises(ValueError, match="conflicts"):
            quota.mark_inventory_ready(account_a, {"unlimited": 3})
        assert not quota.snapshot(account_a).inventory_ready
        quota.mark_inventory_ready(account_a, {"legacy": 7, "unlimited": 2})
        quota.mark_inventory_ready(account_a, {})
        assert quota.snapshot(account_a).used_bytes == 9
        assert quota.snapshot(account_a).inventory_ready
        assert not quota.snapshot(account_b).inventory_ready

        with pytest.raises(StorageQuotaExceededError):
            quota.reserve(account_a, "new", 2, 10)
        assert quota.reserve(account_a, "new", 1, 10) is StorageReservation.ACQUIRED
        assert quota.abort(account_a, "new")
        assert not quota.abort(account_a, "new")
        assert quota.reserve(account_a, "new", 1, 10) is StorageReservation.CLOSED
        with pytest.raises(StorageQuotaExceededError):
            quota.reserve(account_a, "disabled", 1, 0)

        assert quota.release(account_a, "legacy")
        assert quota.snapshot(account_a).used_bytes == 2


def test_empty_account_marker_shares_the_account_transaction(storage_accounts):
    dsn, (account, _) = storage_accounts
    with closing(psycopg_runtime.connect(dsn)) as conn:
        conn.autocommit = True
        with pytest.raises(RuntimeError, match="active account transaction"):
            initialize_empty_storage_account(conn, account)
        with pytest.raises(ValueError, match="roll back"), conn.transaction():
            initialize_empty_storage_account(conn, account)
            raise ValueError("roll back")
        quota = AccountStorageQuota(conn)
        assert not quota.snapshot(account).inventory_ready
        with conn.transaction():
            initialize_empty_storage_account(conn, account)
        assert quota.snapshot(account).inventory_ready
