"""Bind object writes to the role's optional account storage policy."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from core.application.management.errors import ServiceConflictError, ServiceUnavailableError
from core.application.settings.account_storage_quota import (
    AccountStorageQuota,
    StorageReservation,
    account_storage_purge_state,
)
from core.application.settings.platform_contracts import CoreEntitlementService
from core.infrastructure.config.runtime_env import runtime_env
from core.infrastructure.db.db_pool import get_threaded_pool, pool_bounds, pooled_connection


@dataclass(frozen=True, slots=True)
class _StorageWrite:
    runtime: ArtifactStorageQuota
    account_id: str
    object_key: str

    def commit(self, size_bytes: int) -> None:
        with self.runtime.ledger() as ledger:
            if not ledger.commit(self.account_id, self.object_key, size_bytes):
                raise ServiceUnavailableError("Account storage write could not be accounted")

    def abort(self) -> None:
        with self.runtime.ledger() as ledger:
            ledger.release(self.account_id, self.object_key)


class ArtifactStorageQuota:
    """Compose allocation and release using independent database transactions."""

    def __init__(self, *, required_source: str = "") -> None:
        self.entitlements: CoreEntitlementService | None = None
        self.required_source = required_source.strip()
        self.dsn = ""

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        if not self.dsn:
            raise ServiceUnavailableError("Account storage quota is unavailable")
        minconn, maxconn = pool_bounds()
        pool = get_threaded_pool(self.dsn, minconn=minconn, maxconn=maxconn)
        with pooled_connection(pool) as conn:
            yield conn

    @contextmanager
    def ledger(self) -> Iterator[AccountStorageQuota]:
        with self._connection() as conn:
            yield AccountStorageQuota(conn)

    def _owner_account(self, owner_scope: dict[str, Any]) -> str:
        account_id = str(owner_scope.get("account_id") or "").strip()
        project_id = str(owner_scope.get("project_id") or "").strip()
        if project_id:
            with self._connection() as conn, conn.cursor() as cur:
                cur.execute("SELECT account_id FROM projects WHERE id = %s", (project_id,))
                project = cur.fetchone()
            project_account = str(project[0]) if project else ""
            if not project_account or (account_id and account_id != project_account):
                raise ServiceUnavailableError("Account storage ownership is unavailable")
            return project_account
        if not account_id:
            raise ServiceUnavailableError("Account storage ownership is unavailable")
        return account_id

    def _enabled(self) -> bool:
        owner = self.entitlements.source_owner if self.entitlements is not None else None
        if self.required_source and owner != self.required_source:
            raise ServiceUnavailableError("Account storage policy is unavailable")
        return owner is not None

    def account_limit_for_purge(self, account_id: str) -> int | None:
        """Resolve the current deletion policy without treating failure as unlimited."""
        if self.entitlements is not None and self.entitlements.loading_degraded:
            raise ServiceUnavailableError("Account storage policy is unavailable")
        if not self._enabled():
            return None
        assert self.entitlements is not None
        limit = self.entitlements.limit(account_id, "storage_bytes", on_source_failure=-1)
        if limit == -1:
            raise ServiceUnavailableError("Account storage policy is unavailable")
        return limit

    def account_state_for_purge(self, account_id: str) -> tuple[bool, bool]:
        """Use the authoritative storage ledger connection in a split topology."""
        with self._connection() as conn:
            return account_storage_purge_state(conn, account_id)

    def _account_limit(self, owner_scope: dict[str, Any]) -> tuple[str, int] | None:
        if not self._enabled():
            return None
        if not self.required_source and not (
            owner_scope.get("account_id") or owner_scope.get("project_id")
        ):
            return None
        account_id = self._owner_account(owner_scope)
        assert self.entitlements is not None
        limit = self.entitlements.limit(account_id, "storage_bytes", on_source_failure=-1)
        if limit == -1:
            raise ServiceUnavailableError("Account storage policy is unavailable")
        return (account_id, limit) if limit is not None else None

    def requires_mediated_upload(self, owner_scope: dict[str, Any]) -> bool:
        return self._account_limit(owner_scope) is not None

    def reserve(
        self,
        owner_scope: dict[str, Any],
        object_key: str,
        size_bytes: int,
        *,
        can_retry_closed: Callable[[], bool] | None = None,
    ) -> _StorageWrite | None:
        policy = self._account_limit(owner_scope)
        if policy is None:
            return None
        account_id, limit = policy
        with self.ledger() as ledger:
            status = ledger.reserve(account_id, object_key, size_bytes, limit)
        if status is StorageReservation.CLOSED and can_retry_closed and can_retry_closed():
            with self.ledger() as ledger:
                status = ledger.reserve(
                    account_id, object_key, size_bytes, limit, retry_closed=True
                )
        if status is not StorageReservation.ACQUIRED:
            raise ServiceConflictError("This storage object already has a write reservation")
        return _StorageWrite(self, account_id, object_key)

    def release(self, owner_scope: dict[str, Any], object_key: str) -> None:
        if not (owner_scope.get("account_id") or owner_scope.get("project_id")):
            return
        if (
            not self.dsn
            and not self.required_source
            and getattr(self.entitlements, "source_owner", None) is None
        ):
            return
        account_id = self._owner_account(owner_scope)
        with self.ledger() as ledger:
            ledger.release(account_id, object_key)


runtime_artifact_storage_quota = ArtifactStorageQuota(
    required_source=str(runtime_env.get("FS_REQUIRED_ENTITLEMENT_SOURCE") or "")
)


def configure_artifact_storage_quota(service: CoreEntitlementService, *, dsn: str) -> None:
    """Validate and bind the process policy after its module registration finishes."""
    required = str(runtime_env.get("FS_ENTITLEMENTS_REQUIRED") or "").strip().lower()
    if required not in {"", "0", "false", "no", "off", "1", "true", "yes", "on"}:
        raise ValueError("FS_ENTITLEMENTS_REQUIRED must be a boolean")
    required_source = str(runtime_env.get("FS_REQUIRED_ENTITLEMENT_SOURCE") or "").strip()
    if required in {"1", "true", "yes", "on"} and not required_source:
        raise RuntimeError("Managed entitlements require FS_REQUIRED_ENTITLEMENT_SOURCE")
    if required_source and service.source_owner != required_source:
        raise RuntimeError("FS_REQUIRED_ENTITLEMENT_SOURCE did not register an entitlement source")
    runtime_artifact_storage_quota.required_source = required_source
    runtime_artifact_storage_quota.dsn = dsn
    runtime_artifact_storage_quota.entitlements = service
