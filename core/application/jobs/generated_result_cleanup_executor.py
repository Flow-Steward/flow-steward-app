"""Confirm and settle one reviewed generated-result cleanup during maintenance."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.jobs.generated_result_cleanup import (
    GeneratedResultCleanupEntry,
    preview_generated_result_cleanup,
)
from core.application.management.errors import ServiceConflictError, ServiceUnavailableError
from core.infrastructure.db.db_pool import transaction_connection

_CHANGED = "The reviewed result is no longer eligible for cleanup"
_INVALID_CONFIRMATION = "Cleanup confirmation does not match the reviewed result"
_DIGEST = re.compile(r"[0-9a-f]{64}")
_ARTIFACT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}")


@dataclass(frozen=True, slots=True)
class GeneratedResultCleanupPlan:
    account_id: str
    entry: GeneratedResultCleanupEntry
    object_key: str
    sha256: str
    confirmation: str


@dataclass(frozen=True, slots=True)
class GeneratedResultCleanupReceipt:
    account_id: str
    artifact_id: str
    released_bytes: int
    already_completed: bool


def _plan(
    db: Any,
    plane: ArtifactDatasetPlane,
    *,
    account_id: str,
    artifact_id: str,
    retention_days: int,
    now: datetime,
    not_before: datetime | None,
    resuming: bool,
) -> GeneratedResultCleanupPlan:
    if not plane.supports_exact_local_cleanup:
        raise ServiceUnavailableError("Generated-result cleanup requires local filesystem storage")
    if not _ARTIFACT_ID.fullmatch(artifact_id):
        raise ServiceConflictError(_CHANGED)
    metadata = (
        plane.get_durable_artifact_metadata(artifact_id)
        if resuming
        else plane.get_persisted_artifact(artifact_id)
    )
    preview = preview_generated_result_cleanup(
        db,
        account_id=account_id,
        retention_days=retention_days,
        now=now,
        not_before=not_before,
        resolve_artifact=lambda candidate: metadata if candidate == artifact_id else None,
        artifact_plane=plane,
    )
    if not metadata or len(preview.eligible) != 1:
        raise ServiceConflictError(_CHANGED)
    entry = preview.eligible[0]
    object_key = metadata["object_key"]
    sha256 = metadata.get("sha256")
    if not isinstance(sha256, str) or not _DIGEST.fullmatch(sha256):
        raise ServiceConflictError(_CHANGED)

    with db.cursor() as cur:
        cur.execute(
            """
            SELECT size_bytes
              FROM account_storage_objects
              JOIN account_storage_inventory USING (account_id)
             WHERE account_id = %s AND storage_key = %s AND state = 'committed'
            """,
            (account_id, object_key),
        )
        if cur.fetchone() != (entry.size_bytes,):
            raise ServiceConflictError(_CHANGED)

    fingerprint = json.dumps(
        [
            account_id,
            entry.artifact_id,
            entry.project_id,
            entry.job_id,
            object_key,
            sha256,
            entry.size_bytes,
            entry.saved_at.isoformat(),
            entry.eligible_at.isoformat(),
            retention_days,
            not_before.isoformat() if not_before is not None else None,
        ],
        separators=(",", ":"),
    )
    confirmation = hashlib.sha256(fingerprint.encode()).hexdigest()
    return GeneratedResultCleanupPlan(account_id, entry, object_key, sha256, confirmation)


def plan_generated_result_cleanup(
    db: Any,
    plane: ArtifactDatasetPlane,
    *,
    account_id: str,
    artifact_id: str,
    retention_days: int,
    now: datetime,
    not_before: datetime | None = None,
) -> GeneratedResultCleanupPlan:
    """Read one exact eligible result and its accounting identity for operator review."""
    return _plan(
        db,
        plane,
        account_id=str(UUID(account_id)),
        artifact_id=artifact_id,
        retention_days=retention_days,
        now=now,
        not_before=not_before,
        resuming=False,
    )


@contextmanager
def _account_lock(db: Any, account_id: str) -> Iterator[None]:
    with db.cursor() as cur:
        cur.execute(
            "SELECT pg_try_advisory_lock(hashtextextended('account_storage_quota:' || %s, 0))",
            (account_id,),
        )
        if cur.fetchone() != (True,):
            raise ServiceConflictError("Account storage is busy")
    try:
        yield
    finally:
        with db.cursor() as cur:
            cur.execute(
                "SELECT pg_advisory_unlock(hashtextextended('account_storage_quota:' || %s, 0))",
                (account_id,),
            )


def _settle(db: Any, plan: GeneratedResultCleanupPlan) -> int:
    """Close only the exact committed row and save the receipt in that transaction."""
    with transaction_connection(db) as tx, tx.cursor() as cur:
        cur.execute(
            """
            UPDATE account_storage_objects SET state = 'closed'
             WHERE account_id = %s AND storage_key = %s
               AND state = 'committed' AND size_bytes = %s
             RETURNING size_bytes
            """,
            (plan.account_id, plan.object_key, plan.entry.size_bytes),
        )
        row = cur.fetchone()
        if row is None:
            raise ServiceConflictError(_CHANGED)
        cur.execute(
            """
            UPDATE generated_result_cleanup_intents SET completed_at = now()
             WHERE account_id = %s AND artifact_id = %s
               AND confirmation = %s AND completed_at IS NULL
            """,
            (plan.account_id, plan.entry.artifact_id, plan.confirmation),
        )
        if cur.rowcount != 1:
            raise ServiceConflictError(_CHANGED)
        return row[0]


def _mark_removed(
    plane: ArtifactDatasetPlane,
    *,
    account_id: str,
    artifact_id: str,
    object_key: str,
    size_bytes: int,
    project_id: str,
    job_id: str,
    sha256: str,
) -> None:
    if not plane.mark_local_artifact_body_removed(
        artifact_id,
        account_id=account_id,
        project_id=project_id,
        job_id=job_id,
        object_key=object_key,
        sha256=sha256,
        size_bytes=size_bytes,
    ):
        raise ServiceUnavailableError("Cleanup settled but the artifact history needs repair")


def apply_generated_result_cleanup(
    db: Any,
    plane: ArtifactDatasetPlane,
    *,
    account_id: str,
    artifact_id: str,
    confirmation: str,
    retention_days: int,
    now: datetime,
    require_offline: Callable[[], None],
    not_before: datetime | None = None,
) -> GeneratedResultCleanupReceipt:
    """Apply an exact review with all runtime readers and writers stopped.

    A dedicated autocommit session persists the intent before unlink. A retry
    rechecks protection and the same committed ledger row before settling.
    Changed protections or policy leave a pending intent and its charge held
    for maintenance reconciliation even if an earlier attempt unlinked the body.
    """
    account_id = str(UUID(account_id))
    if not _DIGEST.fullmatch(confirmation) or not _ARTIFACT_ID.fullmatch(artifact_id):
        raise ServiceConflictError(_INVALID_CONFIRMATION)
    if not db.autocommit:
        raise ServiceUnavailableError("Cleanup needs a dedicated autocommit database connection")
    require_offline()
    with _account_lock(db, account_id):
        with db.cursor() as cur:
            cur.execute(
                """
                SELECT confirmation, object_key, size_bytes, completed_at,
                       project_id::text, job_id::text, sha256
                  FROM generated_result_cleanup_intents
                 WHERE account_id = %s AND artifact_id = %s
                """,
                (account_id, artifact_id),
            )
            intent = cur.fetchone()
        if intent:
            if not hmac.compare_digest(intent[0], confirmation):
                raise ServiceConflictError(_INVALID_CONFIRMATION)
            if intent[3] is not None:
                require_offline()
                _mark_removed(
                    plane,
                    account_id=account_id,
                    artifact_id=artifact_id,
                    object_key=intent[1],
                    size_bytes=intent[2],
                    project_id=intent[4],
                    job_id=intent[5],
                    sha256=intent[6],
                )
                return GeneratedResultCleanupReceipt(account_id, artifact_id, intent[2], True)

        plan = _plan(
            db,
            plane,
            account_id=account_id,
            artifact_id=artifact_id,
            retention_days=retention_days,
            now=now,
            not_before=not_before,
            resuming=intent is not None,
        )
        if not hmac.compare_digest(plan.confirmation, confirmation):
            raise ServiceConflictError(_INVALID_CONFIRMATION)
        if intent is not None and tuple(intent[1:3]) != (plan.object_key, plan.entry.size_bytes):
            raise ServiceConflictError(_CHANGED)

        def record_verified_intent() -> None:
            require_offline()
            if intent is not None:
                return
            with db.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO generated_result_cleanup_intents
                        (account_id, artifact_id, job_id, project_id, object_key, sha256,
                         size_bytes, confirmation)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        account_id,
                        artifact_id,
                        plan.entry.job_id,
                        plan.entry.project_id,
                        plan.object_key,
                        plan.sha256,
                        plan.entry.size_bytes,
                        confirmation,
                    ),
                )

        if not plane.delete_exact_local_artifact_body(
            plan.object_key,
            sha256=plan.sha256,
            size_bytes=plan.entry.size_bytes,
            allow_absent=intent is not None,
            before_delete=record_verified_intent,
        ):
            raise ServiceConflictError(_CHANGED)
        released_bytes = _settle(db, plan)
        _mark_removed(
            plane,
            account_id=account_id,
            artifact_id=artifact_id,
            object_key=plan.object_key,
            size_bytes=plan.entry.size_bytes,
            project_id=plan.entry.project_id,
            job_id=plan.entry.job_id,
            sha256=plan.sha256,
        )
        return GeneratedResultCleanupReceipt(account_id, artifact_id, released_bytes, False)
