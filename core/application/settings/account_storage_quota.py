"""Durable, account-scoped accounting for immutable storage objects."""

from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from core.application.management.errors import (
    ServiceConflictError,
    ServiceError,
    ServiceUnavailableError,
)
from core.application.settings.platform_contracts import CoreEntitlementService
from core.infrastructure.db.db_pool import active_transaction_connection, transaction_connection

_MAX_BYTES = (1 << 63) - 1


class StorageReservation(StrEnum):
    ACQUIRED = "acquired"
    RESERVED = "reserved"
    COMMITTED = "committed"
    CLOSED = "closed"


class StorageQuotaExceededError(ServiceError):
    status_code = 413

    def __init__(self) -> None:
        message = "Account storage quota exceeded"
        super().__init__(
            message, payload={"error": message, "code": "account_storage_quota_exceeded"}
        )


class StorageQuotaIdentityConflictError(ServiceConflictError):
    def __init__(self) -> None:
        message = "Storage object key is unavailable"
        super().__init__(
            message, payload={"error": message, "code": "account_storage_identity_conflict"}
        )


class StorageQuotaInventoryRequiredError(ServiceUnavailableError):
    def __init__(self) -> None:
        message = "Account storage inventory is required before applying the quota"
        super().__init__(
            message, payload={"error": message, "code": "account_storage_inventory_required"}
        )


@dataclass(frozen=True, slots=True)
class StorageQuotaSnapshot:
    used_bytes: int
    reserved_bytes: int
    inventory_ready: bool


def _validate_size(size_bytes: int) -> None:
    if type(size_bytes) is not int or not 0 <= size_bytes <= _MAX_BYTES:
        raise ValueError("Storage size must be a nonnegative signed 64-bit integer")


def _validate_key(storage_key: str) -> None:
    if not 1 <= len(storage_key.encode("utf-8")) <= 1024 or "\0" in storage_key:
        raise ValueError("Storage key must be between 1 and 1024 UTF-8 bytes without NUL")


def account_storage_purge_state(conn: Any, account_id: str) -> tuple[bool, bool]:
    """Read whether inventory is ready and whether any objects have been accounted."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT EXISTS (SELECT 1 FROM account_storage_inventory WHERE account_id = %s),
                   EXISTS (SELECT 1 FROM account_storage_objects WHERE account_id = %s)
            """,
            (account_id, account_id),
        )
        row = cur.fetchone()
    return bool(row and row[0] is True), bool(row and len(row) > 1 and row[1] is True)


def _snapshot(cur: Any, account_id: str) -> StorageQuotaSnapshot:
    cur.execute(
        """
        SELECT COALESCE(sum(size_bytes) FILTER (WHERE state = 'committed'), 0),
               COALESCE(sum(size_bytes) FILTER (WHERE state = 'reserved'), 0),
               EXISTS (SELECT 1 FROM account_storage_inventory WHERE account_id = %s)
          FROM account_storage_objects
         WHERE account_id = %s AND state IN ('reserved', 'committed')
        """,
        (account_id, account_id),
    )
    used, reserved, inventory_ready = cur.fetchone()
    return StorageQuotaSnapshot(int(used), int(reserved), inventory_ready)


def initialize_empty_storage_account(conn: Any, account_id: str) -> None:
    """Initialize the ledger inside the transaction that creates an empty account."""
    if active_transaction_connection(conn) is None:
        raise RuntimeError("Storage quota initialization needs an active account transaction")
    account_id = str(UUID(str(account_id)))
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO account_storage_inventory (account_id) VALUES (%s)",
            (account_id,),
        )


def initialize_managed_account_storage(
    conn: Any,
    service: CoreEntitlementService | None,
    account_id: str,
    *,
    required_source: str,
) -> None:
    """Enroll a generated account only with a readable managed storage entitlement."""
    required_source = required_source.strip()
    if not required_source or service is None or service.source_owner != required_source:
        return
    if service.loading_degraded:
        return
    if service.limit(account_id, "storage_bytes", on_source_failure=None) is not None:
        initialize_empty_storage_account(conn, account_id)


class AccountStorageQuota:
    """Serialize the accounting decision independently of the storage side effect.

    The DB must be a pooled facade or dedicated autocommit connection. Only an
    ACQUIRED reservation authorizes a new write. An object key is single-use
    except when its unfinished grant has been verified for retry.
    """

    def __init__(self, db: Any) -> None:
        self._db = db

    @contextmanager
    def _transaction(self, account_id: str) -> Iterator[tuple[Any, str]]:
        account_id = str(UUID(str(account_id)))
        conn = getattr(self._db, "conn", None) or self._db
        if not conn.autocommit or active_transaction_connection(self._db) is not None:
            raise RuntimeError("Storage quota needs a standalone transaction")
        with transaction_connection(self._db) as tx, tx.cursor() as cur:
            # A fresh view after the lock sees the prior transaction's accounting.
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            cur.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended('account_storage_quota:' || %s, 0))",
                (account_id,),
            )
            yield cur, account_id

    def snapshot(self, account_id: str) -> StorageQuotaSnapshot:
        """Report committed bytes and capacity held by in-flight writes."""
        with self._transaction(account_id) as (cur, account_id):
            return _snapshot(cur, account_id)

    def mark_inventory_ready(self, account_id: str, existing_objects: Mapping[str, int]) -> None:
        """Activate an account once the caller verifies its legacy inventory.

        The caller must fence out-of-band writes and deletes during inventory,
        and only supply verified physical objects belonging to this account.
        """
        objects = list(existing_objects.items())
        for key, size_bytes in objects:
            _validate_key(key)
            _validate_size(size_bytes)
        with self._transaction(account_id) as (cur, account_id):
            cur.execute(
                """
                INSERT INTO account_storage_inventory (account_id) VALUES (%s)
                ON CONFLICT DO NOTHING RETURNING account_id
                """,
                (account_id,),
            )
            if cur.fetchone() is None or not objects:
                return
            keys = [key for key, _ in objects]
            cur.execute(
                """
                SELECT storage_key, size_bytes, state FROM account_storage_objects
                 WHERE account_id = %s AND storage_key = ANY(%s)
                """,
                (account_id, keys),
            )
            recorded = {key: (size_bytes, state) for key, size_bytes, state in cur.fetchall()}
            if any(
                key in recorded and recorded[key] != (size_bytes, StorageReservation.COMMITTED)
                for key, size_bytes in objects
            ):
                raise ValueError("Physical storage inventory conflicts with a ledger entry")
            missing = sorted((key, size) for key, size in objects if key not in recorded)
            if not missing:
                return
            cur.executemany(
                """
                INSERT INTO account_storage_objects (account_id, storage_key, size_bytes, state)
                VALUES (%s, %s, %s, 'committed') ON CONFLICT (storage_key) DO NOTHING
                """,
                [(account_id, key, size_bytes) for key, size_bytes in missing],
            )
            if cur.rowcount != len(missing):
                raise StorageQuotaIdentityConflictError()

    def reserve(
        self,
        account_id: str,
        storage_key: str,
        size_bytes: int,
        limit_bytes: int | None,
        *,
        retry_closed: bool = False,
    ) -> StorageReservation:
        """Hold bytes before writing. A retry requires an unfinished grant and absent body."""
        _validate_size(size_bytes)
        _validate_key(storage_key)
        if limit_bytes is not None:
            _validate_size(limit_bytes)
        with self._transaction(account_id) as (cur, account_id):
            cur.execute(
                "SELECT state FROM account_storage_objects WHERE account_id = %s AND storage_key = %s",
                (account_id, storage_key),
            )
            row = cur.fetchone()
            if row is not None and not (retry_closed and row[0] == StorageReservation.CLOSED):
                return StorageReservation(row[0])
            if limit_bytes is not None:
                if limit_bytes == 0 and size_bytes > 0:
                    raise StorageQuotaExceededError()
                snapshot = _snapshot(cur, account_id)
                if not snapshot.inventory_ready:
                    raise StorageQuotaInventoryRequiredError()
                if (
                    size_bytes > 0
                    and snapshot.used_bytes + snapshot.reserved_bytes + size_bytes > limit_bytes
                ):
                    raise StorageQuotaExceededError()
            if row is not None:
                cur.execute(
                    """
                    UPDATE account_storage_objects SET state = 'reserved', size_bytes = %s
                     WHERE account_id = %s AND storage_key = %s
                    """,
                    (size_bytes, account_id, storage_key),
                )
                return StorageReservation.ACQUIRED
            cur.execute(
                """
                INSERT INTO account_storage_objects (account_id, storage_key, size_bytes, state)
                VALUES (%s, %s, %s, 'reserved') ON CONFLICT (storage_key) DO NOTHING
                """,
                (account_id, storage_key, size_bytes),
            )
            if cur.rowcount != 1:
                raise StorageQuotaIdentityConflictError()
            return StorageReservation.ACQUIRED

    def commit(self, account_id: str, storage_key: str, size_bytes: int | None = None) -> bool:
        """Record verified bytes after persistence, releasing surplus held capacity."""
        _validate_key(storage_key)
        if size_bytes is not None:
            _validate_size(size_bytes)
        with self._transaction(account_id) as (cur, account_id):
            cur.execute(
                """
                SELECT state, size_bytes FROM account_storage_objects
                 WHERE account_id = %s AND storage_key = %s
                """,
                (account_id, storage_key),
            )
            row = cur.fetchone()
            if row is None or row[0] == StorageReservation.CLOSED:
                return False
            state, held_bytes = row
            if size_bytes is None:
                size_bytes = held_bytes
            if size_bytes > held_bytes or (
                state == StorageReservation.COMMITTED and size_bytes != held_bytes
            ):
                raise ValueError("Actual storage size does not match the reservation")
            if state == StorageReservation.RESERVED:
                cur.execute(
                    """
                    UPDATE account_storage_objects SET state = 'committed', size_bytes = %s
                     WHERE account_id = %s AND storage_key = %s
                    """,
                    (size_bytes, account_id, storage_key),
                )
            return True

    def abort(self, account_id: str, storage_key: str) -> bool:
        """Close a failed reservation after verifying that no write can still finish."""
        return self._close(account_id, storage_key, [StorageReservation.RESERVED])

    def release(self, account_id: str, storage_key: str) -> bool:
        """Close an object after physical deletion is confirmed and writers are fenced."""
        return self._close(
            account_id, storage_key, [StorageReservation.RESERVED, StorageReservation.COMMITTED]
        )

    def _close(
        self, account_id: str, storage_key: str, states: Collection[StorageReservation]
    ) -> bool:
        _validate_key(storage_key)
        with self._transaction(account_id) as (cur, account_id):
            cur.execute(
                """
                UPDATE account_storage_objects SET state = 'closed'
                 WHERE account_id = %s AND storage_key = %s AND state = ANY(%s)
                """,
                (account_id, storage_key, [state.value for state in states]),
            )
            return cur.rowcount == 1
