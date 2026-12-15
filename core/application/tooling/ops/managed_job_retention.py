"""Hard deletion of jobs with verifiable local storage ownership."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.extensions.artifact_plane_values import (
    _replay_owner_manifest,
    artifact_metadata_key,
    replay_cleanup_completion_key,
    replay_owner_manifest_prefix,
)
from core.application.extensions.artifact_presentation import presentation_key
from core.application.extensions.artifact_storage import LocalFilesystemStorageAdapter
from core.application.jobs.generated_result_cleanup import (
    _ACCOUNT_JOBS_SQL,
    _MAX_REPLAY_CIPHERTEXT_BYTES,
    _MAX_SCAN_DOCUMENT_BYTES,
    _MAX_SCAN_ROWS,
    _PROTECTED_REFERENCE_DOCUMENTS_SQL,
    _PROTECTED_REFERENCES_SQL,
    _TRUSTED_GENERATED_SOURCES,
    _declared_artifact_ids,
    _reference_ids,
    _replay_reference_ids,
    _saved_at,
)
from core.application.jobs.job_invocation_artifacts import (
    REPLAY_SNAPSHOT_KIND,
    JobReplaySnapshotError,
    _required_pointer,
    load_replay_snapshot,
)
from core.application.tooling.ops.retention_repository import (
    _TERMINAL_JOB_STATUSES,
    _delete_checkpoint_rows_for_thread,
    _invoke_child_hold_sql,
    _table_exists,
)

logger = logging.getLogger(__name__)

_MAX_CANDIDATES = 256
_MAX_PASS_SECONDS = 30
_MAX_REPLAY_SCAN_BYTES = 8 * 1024 * 1024
_CANDIDATE_PAGE_SIZE = 32
_MAX_RESULT_BYTES = 64 * 1024 * 1024
_MAX_JOB_RESULTS = 16
_SHA256 = re.compile(r"[0-9a-f]{64}")

# Manual file-body purge still needs to exclude opaque reference writers.
# Scheduled retention never uses this fence or unlinks a file body.
_WRITER_FENCE_SQL = """
    LOCK TABLE approval_decision_journal, external_effect_output_reconciliations,
        external_effect_replays, external_effects, extension_project_state,
        job_attachments, job_dispatch_outbox,
        job_decision_overrides, job_step_replays, jobs, project_connections,
        project_execution_leases, project_execution_slots,
        project_settings_revisions, projects, registry_workflow_for_each,
        registry_workflow_groups, registry_workflow_steps, registry_workflows,
        scheduled_jobs, workflow_definition_snapshots, workflow_entrypoints,
        workflow_kept_test_outputs, workflow_wait_events
    IN SHARE ROW EXCLUSIVE MODE NOWAIT
"""

_ADDITIONAL_REFERENCE_DOCUMENTS_SQL = """
        SELECT jsonb_build_array(c.connection_config, c.connection_routes,
                                 c.ingress_config, c.workflow_mappings) AS payload
          FROM project_connections c JOIN scope USING (account_id)
        UNION ALL
        SELECT r.snapshot_jsonb
          FROM project_settings_revisions r JOIN projects p ON p.id = r.project_id
          JOIN scope USING (account_id)
        UNION ALL
        SELECT jsonb_build_array(o.original_value, o.override_value)
          FROM job_decision_overrides o JOIN jobs j ON j.id = o.job_id
          JOIN scope USING (account_id)
"""

_ADDITIONAL_REFERENCES_SQL = f"""
    WITH scope AS (SELECT %s::uuid account_id, %s::int max_scan_bytes),
    reference_docs AS ({_ADDITIONAL_REFERENCE_DOCUMENTS_SQL})
    SELECT CASE WHEN octet_length(payload::text) <= scope.max_scan_bytes THEN payload END
      FROM reference_docs CROSS JOIN scope
    LIMIT %s
"""

_JOB_REFERENCE_EXISTS_SQL = f"""
    WITH scope AS (SELECT %s::uuid account_id, %s::uuid candidate_id),
    reference_docs AS (
        {_PROTECTED_REFERENCE_DOCUMENTS_SQL}
        UNION ALL
        {_ADDITIONAL_REFERENCE_DOCUMENTS_SQL}
        UNION ALL
        SELECT j.meta FROM jobs j JOIN scope USING (account_id)
         WHERE j.id <> scope.candidate_id
    )
    SELECT EXISTS (
        SELECT 1 FROM reference_docs CROSS JOIN scope
        WHERE strpos(payload::text, scope.candidate_id::text) > 0
    )
"""

_DIRECT_JOB_HOLDS_SQL = """
    SELECT EXISTS (SELECT 1 FROM job_attachments WHERE job_id = %s)
        OR EXISTS (
            SELECT 1 FROM job_dispatch_outbox
            WHERE job_id = %s AND status IN ('preparing', 'cleanup_pending', 'pending')
        )
        OR EXISTS (
            SELECT 1 FROM job_step_replays
            WHERE job_id = %s AND status IN ('queued', 'running')
        )
        OR EXISTS (
            SELECT 1 FROM project_execution_leases
            WHERE active_job_id = %s AND expires_at > now()
        )
        OR EXISTS (
            SELECT 1 FROM project_execution_slots
            WHERE active_job_id = %s AND expires_at > now()
        )
"""

# A stable, bounded keyset walk lets later jobs progress past a held candidate.
# Hosted retention runs in one control process. Restarting the process resets
# the cursor, and reaching the end starts a fresh pass.
_candidate_after: str | None = None


@dataclass(frozen=True)
class _Result:
    artifact_id: str
    object_key: str
    sha256: str
    size_bytes: int
    confirmation: str
    state: Literal["new", "pending", "settled"]


def _candidate_rows(cur, policies: list[Any], *, after: str | None):
    cur.execute(
        """
        WITH policy AS (
          SELECT * FROM unnest(%s::uuid[], %s::int[], %s::int[])
            AS limits(account_id, job_days, trash_days)
        )
        SELECT j.account_id::text, j.id::text,
               CASE WHEN j.deleted_at IS NULL THEN job_days ELSE trash_days END,
               j.deleted_at IS NOT NULL
          FROM jobs j
          JOIN policy USING (account_id)
          JOIN account_storage_inventory USING (account_id)
         WHERE j.status = ANY(%s) AND j.finished_at IS NOT NULL
           AND (%s::uuid IS NULL OR j.id > %s::uuid)
           AND (
             (j.deleted_at IS NULL AND j.finished_at < now() - job_days * interval '1 day')
             OR j.deleted_at < now() - trash_days * interval '1 day'
           )
         ORDER BY j.id
         LIMIT %s
        """,
        (
            [policy.account_id for policy in policies],
            [policy.job_logs_days for policy in policies],
            [policy.trash_days for policy in policies],
            _TERMINAL_JOB_STATUSES,
            after,
            after,
            _CANDIDATE_PAGE_SIZE,
        ),
    )
    return cur.fetchall()


def _contains_reference(value: Any, targets: set[str]) -> bool:
    if targets.intersection(_reference_ids(value)):
        return True
    # Some DB writers persist full object URLs/keys or embed handles in a
    # larger string. Matching the high-entropy identity also holds those forms.
    serialized = json.dumps(value, ensure_ascii=False)
    return any(target in serialized for target in targets)


def _expired_replay(pointer: Any) -> bool:
    try:
        _required_pointer(pointer, kind=REPLAY_SNAPSHOT_KIND)
    except JobReplaySnapshotError as exc:
        return exc.code == "job.replay_snapshot_expired"
    return False


def _reference_holds(
    cur,
    *,
    plane: ArtifactDatasetPlane,
    account_id: str,
    project_id: str,
    job_id: str,
    target_ids: set[str],
) -> bool:
    params = (account_id, _MAX_SCAN_DOCUMENT_BYTES, _MAX_SCAN_ROWS + 1)
    cur.execute(_ACCOUNT_JOBS_SQL, params)
    jobs = cur.fetchall()
    if len(jobs) > _MAX_SCAN_ROWS:
        logger.warning("Managed retention job reference scan exceeds its row limit: %s", account_id)
        return True
    replay_bytes = 0
    for other_job, other_project, status, _, _, meta in jobs:
        if status not in _TERMINAL_JOB_STATUSES or not isinstance(meta, dict):
            return True
        pointer = meta.get("replay_snapshot")
        watched = target_ids if other_job == job_id else target_ids | {job_id}
        if pointer is not None and not _expired_replay(pointer):
            size = pointer.get("size_bytes") if isinstance(pointer, dict) else None
            if type(size) is not int or size < 0:
                return True
            replay_bytes += size
            if replay_bytes > _MAX_REPLAY_SCAN_BYTES:
                logger.warning(
                    "Managed retention replay scan exceeds its byte limit: %s", account_id
                )
                return True
            replay_refs = _replay_reference_ids(
                plane, pointer, account_id=account_id, project_id=other_project, job_id=other_job
            )
            if replay_refs is None or watched.intersection(replay_refs):
                return True
        if other_job == job_id:
            # Own declared outputs are the only ordinary job references the
            # deletion supports. Uploaded files retain their producer route.
            meta = {
                key: value
                for key, value in meta.items()
                if key not in {"workflow_outputs", "replay_snapshot"}
            }
            if meta.get("files") or meta.get("attachment_persistence_artifacts"):
                return True
        if _contains_reference(meta, watched):
            return True

    cur.execute(_PROTECTED_REFERENCES_SQL, params)
    rows = cur.fetchall()
    if len(rows) > _MAX_SCAN_ROWS:
        logger.warning(
            "Managed retention protected reference scan exceeds its row limit: %s", account_id
        )
        return True
    for payload, opaque_project in rows:
        if payload is None:
            if opaque_project in (None, "", project_id):
                return True
        elif _contains_reference(payload, target_ids | {job_id}):
            return True

    cur.execute(_ADDITIONAL_REFERENCES_SQL, params)
    rows = cur.fetchall()
    if len(rows) > _MAX_SCAN_ROWS:
        logger.warning(
            "Managed retention supplemental reference scan exceeds its row limit: %s", account_id
        )
        return True
    if any(
        payload is None or _contains_reference(payload, target_ids | {job_id})
        for (payload,) in rows
    ):
        return True

    cur.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM job_dispatch_outbox d JOIN jobs j ON j.id = d.job_id
            WHERE j.account_id = %s AND d.status IN ('preparing', 'cleanup_pending', 'pending')
        ) OR EXISTS (
            SELECT 1 FROM job_step_replays r JOIN jobs j ON j.id = r.job_id
            WHERE j.account_id = %s AND r.status IN ('queued', 'running')
        )
        """,
        (account_id, account_id),
    )
    return cur.fetchone() != (False,)


def _direct_job_hold(cur, job_id: str) -> bool:
    cur.execute(_DIRECT_JOB_HOLDS_SQL, (job_id,) * 5)
    return cur.fetchone() != (False,)


def _scheduled_job_hold(cur, *, account_id: str, job_id: str, meta: dict[str, Any]) -> bool:
    # Original inputs may also be represented as inline files before an artifact
    # manifest is available. Preserve the job route to those inputs.
    if meta.get("files") or meta.get("attachment_persistence_artifacts"):
        return True
    if _direct_job_hold(cur, job_id):
        return True
    cur.execute(_JOB_REFERENCE_EXISTS_SQL, (account_id, job_id))
    return cur.fetchone() != (False,)


def _owned_artifacts(
    plane: ArtifactDatasetPlane,
    storage: LocalFilesystemStorageAdapter,
    *,
    project_id: str,
    job_id: str,
) -> dict[str, dict[str, Any]] | None:
    prefix = replay_owner_manifest_prefix(project_id, job_id)
    keys, token = storage.list_key_page(prefix, limit=_MAX_JOB_RESULTS + 2)
    if token or len(keys) > _MAX_JOB_RESULTS + 1:
        return None
    artifacts = {}
    for key in keys:
        relative = key.removeprefix(f"{prefix}artifact/")
        artifact_id = relative.removesuffix(".json")
        if not key.startswith(f"{prefix}artifact/") or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}", artifact_id
        ):
            return None
        sidecar = storage.stat(artifact_metadata_key(artifact_id))
        manifest = storage.stat(key)
        if any(
            stat is None or not 0 < stat["size_bytes"] <= _MAX_SCAN_DOCUMENT_BYTES
            for stat in (sidecar, manifest)
        ):
            return None
        metadata = plane.get_durable_artifact_metadata(artifact_id)
        if metadata is None:
            return None
        expected = _replay_owner_manifest(metadata, kind="artifact")
        if (
            expected is None
            or expected[0] != key
            or json.loads(storage.get(key) or b"null") != expected[1]
        ):
            return None
        artifacts[artifact_id] = metadata
    return artifacts


def _own_audit_replay(
    cur,
    *,
    pointer: Any,
    artifacts: dict[str, dict[str, Any]],
    project_id: str,
    job_id: str,
    plane: ArtifactDatasetPlane,
    require_fileless: bool,
) -> bool:
    if not isinstance(pointer, dict) or pointer.get("retention_class") != "audit":
        return False
    if not _expired_replay(pointer):
        try:
            _required_pointer(pointer, kind=REPLAY_SNAPSHOT_KIND)
        except JobReplaySnapshotError:
            return False
    artifact_id = pointer["artifact_id"]
    metadata = artifacts.get(artifact_id)
    if metadata is None:
        # The independent audit sweep may already have removed it.
        return _expired_replay(pointer)
    object_key = f"artifacts/{artifact_id}/replay-snapshot.enc"
    if (
        metadata.get("owner_scope") != {"project_id": project_id, "job_id": job_id}
        or metadata.get("object_key") != object_key
        or metadata.get("sha256") != pointer["artifact_sha256"]
        or metadata.get("step_id") != "job_invocation"
        or metadata.get("run_id") != job_id
        or metadata.get("retention_class") != "audit"
        or metadata.get("content_type") != "application/vnd.flow-steward.encrypted+json"
        or metadata.get("persistence_status") != "available"
        or metadata.get("expires_at") != pointer["expires_at"]
        or metadata.get("upload_error")
    ):
        return False
    cur.execute("SELECT 1 FROM account_storage_objects WHERE storage_key = %s", (object_key,))
    if cur.fetchone() is not None:
        return False
    if require_fileless and not _expired_replay(pointer):
        ciphertext_size = metadata.get("size_bytes")
        if (
            pointer["size_bytes"] > _MAX_SCAN_DOCUMENT_BYTES
            or type(ciphertext_size) is not int
            or not 0 < ciphertext_size <= _MAX_REPLAY_CIPHERTEXT_BYTES
        ):
            return False
        try:
            snapshot = load_replay_snapshot(
                artifact_plane=plane, pointer=pointer, project_id=project_id, job_id=job_id
            )
        except JobReplaySnapshotError:
            return False
        if snapshot["files"]:
            return False
    # Quota-exempt audit authority keeps its own expiry even after deleting the job.
    del artifacts[artifact_id]
    return True


def _result_plan(
    cur,
    storage: LocalFilesystemStorageAdapter,
    *,
    artifact_id: str,
    metadata: dict[str, Any],
    account_id: str,
    project_id: str,
    job_id: str,
    saved_before: datetime | None,
) -> _Result | None:
    object_key = metadata.get("object_key")
    owner = metadata.get("owner_scope")
    filename, digest, size = (metadata.get(key) for key in ("filename", "sha256", "size_bytes"))
    saved_at = _saved_at(metadata)
    if (
        not isinstance(owner, dict)
        or (owner.get("account_id"), owner.get("project_id"), owner.get("job_id"))
        != (account_id, project_id, job_id)
        or owner.get("generated_result_source") not in _TRUSTED_GENERATED_SOURCES
        or metadata.get("producer_job_id") not in (None, "", job_id)
        or metadata.get("retention_class") != "run_window"
        or metadata.get("persistence_status") != "available"
        or metadata.get("upload_error")
        or not isinstance(filename, str)
        or not filename
        or "/" in filename
        or "\\" in filename
        or object_key != f"artifacts/{artifact_id}/{filename}"
        or storage.stat(presentation_key(artifact_id)) is not None
        or not isinstance(digest, str)
        or not _SHA256.fullmatch(digest)
        or type(size) is not int
        or not 0 <= size <= _MAX_RESULT_BYTES
        or saved_at is None
        or (saved_before is not None and saved_at >= saved_before)
    ):
        return None

    cur.execute(
        """
        SELECT size_bytes, state FROM account_storage_objects
         WHERE account_id = %s AND storage_key = %s FOR UPDATE NOWAIT
        """,
        (account_id, object_key),
    )
    ledger = cur.fetchone()
    confirmation = hashlib.sha256(
        json.dumps(
            [
                "scheduled-job-retention",
                account_id,
                project_id,
                job_id,
                artifact_id,
                object_key,
                digest,
                size,
            ],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    cur.execute(
        """
        SELECT project_id::text, job_id::text, object_key, sha256, size_bytes,
               confirmation, completed_at
          FROM generated_result_cleanup_intents
         WHERE account_id = %s AND artifact_id = %s FOR UPDATE NOWAIT
        """,
        (account_id, artifact_id),
    )
    intent = cur.fetchone()
    if intent is not None and intent[:5] != (project_id, job_id, object_key, digest, size):
        return None
    if intent is not None and intent[6] is not None:
        # The separately authorized operator fallback may have removed this
        # exact body already. Never close or debit that entry a second time.
        if ledger != (size, "closed") or storage.stat(object_key) is not None:
            return None
        return _Result(artifact_id, object_key, digest, size, confirmation, "settled")
    if ledger != (size, "committed"):
        return None
    if intent is not None:
        if intent[5] != confirmation:
            return None
        return _Result(artifact_id, object_key, digest, size, confirmation, "pending")
    stat = storage.stat(object_key)
    if metadata.get("expired") or stat is None or stat["size_bytes"] != size:
        return None
    return _Result(artifact_id, object_key, digest, size, confirmation, "new")


def _exact_body_exists(storage: LocalFilesystemStorageAdapter, result: _Result) -> bool:
    # An intent authorizes absence on retry. Establish the identity of the
    # original bytes before recording an intent that can later take that path.
    digest = hashlib.sha256()
    size = 0
    for chunk in storage.stream(result.object_key):
        size += len(chunk)
        if size > result.size_bytes:
            return False
        digest.update(chunk)
    return size == result.size_bytes and digest.hexdigest() == result.sha256


def _prepare_or_apply(
    cur,
    *,
    plane: ArtifactDatasetPlane,
    storage: LocalFilesystemStorageAdapter,
    account_id: str,
    job_id: str,
    days: int | None,
    trash: bool,
    project_id: str | None,
    dry_run: bool,
    apply: bool,
    child_tables: tuple[str, ...],
) -> bool:
    cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
    cur.execute("SET LOCAL statement_timeout = '2s'")
    scheduled = days is not None
    if not scheduled:
        cur.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended('account_storage_quota:' || %s, 0))",
            (account_id,),
        )
        if cur.fetchone() != (True,):
            return False
        cur.execute(_WRITER_FENCE_SQL)
    cur.execute(
        f"""
        SELECT j.project_id::text, j.thread_id, j.meta
          FROM jobs j JOIN projects p ON p.id = j.project_id AND p.account_id = j.account_id
          JOIN account_storage_inventory inventory ON inventory.account_id = j.account_id
         WHERE j.id = %s AND j.account_id = %s AND j.status = ANY(%s)
           AND (%s::uuid IS NULL OR j.project_id = %s::uuid)
           AND j.finished_at IS NOT NULL AND j.finished_at < now()
           {_invoke_child_hold_sql("j")}
           AND (
               NULLIF(j.thread_id, '') IS NULL OR NOT EXISTS (
                   SELECT 1 FROM jobs other WHERE other.thread_id = j.thread_id AND other.id <> j.id
               )
           )
           AND octet_length(COALESCE(j.meta::text, '{{}}')) <= %s
           AND (
               (%s AND j.deleted_at IS NOT NULL
                   AND (%s::int IS NULL OR j.deleted_at < now() - %s::int * interval '1 day'))
               OR (NOT %s AND j.deleted_at IS NULL AND p.deleted_at IS NULL
                   AND j.finished_at < now() - %s::int * interval '1 day')
           )
         FOR UPDATE OF j NOWAIT
        """,
        (
            job_id,
            account_id,
            _TERMINAL_JOB_STATUSES,
            project_id,
            project_id,
            _MAX_SCAN_DOCUMENT_BYTES,
            trash,
            days,
            days,
            trash,
            days,
        ),
    )
    job = cur.fetchone()
    if job is None:
        return False
    project_id, thread_id, raw_meta = job
    if raw_meta is not None and not isinstance(raw_meta, dict):
        return False
    meta = raw_meta or {}
    if storage.stat(replay_cleanup_completion_key(project_id, job_id)) is not None:
        return False
    artifacts = _owned_artifacts(plane, storage, project_id=project_id, job_id=job_id)
    if artifacts is None:
        return False
    pointer = meta.get("replay_snapshot")
    if pointer is not None and not _own_audit_replay(
        cur,
        pointer=pointer,
        artifacts=artifacts,
        project_id=project_id,
        job_id=job_id,
        plane=plane,
        require_fileless=scheduled,
    ):
        return False
    if len(artifacts) > _MAX_JOB_RESULTS or set(artifacts) != set(_declared_artifact_ids(meta)):
        return False
    if scheduled:
        if artifacts:
            logger.debug("Scheduled retention held managed job %s with file bodies", job_id)
            return False
        if _scheduled_job_hold(cur, account_id=account_id, job_id=job_id, meta=meta):
            return False
    elif _direct_job_hold(cur, job_id) or _reference_holds(
        cur,
        plane=plane,
        account_id=account_id,
        project_id=project_id,
        job_id=job_id,
        target_ids=set(artifacts),
    ):
        return False
    results = []
    saved_before = datetime.now(UTC) - timedelta(days=days) if days is not None else None
    for artifact_id, metadata in artifacts.items():
        plan = _result_plan(
            cur,
            storage,
            artifact_id=artifact_id,
            metadata=metadata,
            account_id=account_id,
            project_id=project_id,
            job_id=job_id,
            saved_before=saved_before,
        )
        if plan is None:
            return False
        results.append(plan)
    if (
        sum(result.size_bytes for result in results if result.state != "settled")
        > _MAX_RESULT_BYTES
    ):
        return False
    if not apply and any(
        not _exact_body_exists(storage, result) for result in results if result.state == "new"
    ):
        return False
    if dry_run:
        return True
    if not apply:
        for result in results:
            if result.state != "new":
                continue
            cur.execute(
                """
                INSERT INTO generated_result_cleanup_intents
                    (account_id, artifact_id, project_id, job_id, object_key, sha256,
                     size_bytes, confirmation)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    account_id,
                    result.artifact_id,
                    project_id,
                    job_id,
                    result.object_key,
                    result.sha256,
                    result.size_bytes,
                    result.confirmation,
                ),
            )
        return True
    if any(result.state == "new" for result in results):
        return False

    for result in results:
        if result.state == "pending" and not plane.delete_exact_local_artifact_body(
            result.object_key,
            sha256=result.sha256,
            size_bytes=result.size_bytes,
            allow_absent=True,
            before_delete=lambda: None,
        ):
            raise RuntimeError("Managed retention could not verify exact result removal")
        if not plane.mark_local_artifact_body_removed(
            result.artifact_id,
            account_id=account_id,
            project_id=project_id,
            job_id=job_id,
            object_key=result.object_key,
            sha256=result.sha256,
            size_bytes=result.size_bytes,
            clear_preview=True,
        ):
            raise RuntimeError("Managed retention could not confirm result absence")
        if result.state == "settled":
            continue
        cur.execute(
            """
            UPDATE account_storage_objects SET state = 'closed'
             WHERE account_id = %s AND storage_key = %s
               AND size_bytes = %s AND state = 'committed'
            """,
            (account_id, result.object_key, result.size_bytes),
        )
        if cur.rowcount != 1:
            raise RuntimeError("Managed retention ledger changed during settlement")
        cur.execute(
            """
            UPDATE generated_result_cleanup_intents SET completed_at = now()
             WHERE account_id = %s AND artifact_id = %s
               AND confirmation = %s AND completed_at IS NULL
            """,
            (account_id, result.artifact_id, result.confirmation),
        )
        if cur.rowcount != 1:
            raise RuntimeError("Managed retention intent changed during settlement")

    cache: dict[str, bool] = {}
    if thread_id:
        _delete_checkpoint_rows_for_thread(cur, cache=cache, thread_id=thread_id)
    for table in child_tables:
        if _table_exists(cur, cache, table):
            cur.execute(f"DELETE FROM {table} WHERE job_id = %s", (job_id,))
    cur.execute("DELETE FROM jobs WHERE id = %s AND account_id = %s", (job_id, account_id))
    if cur.rowcount != 1:
        raise RuntimeError("Managed retention job changed during settlement")
    return True


def purge_managed_job(
    conn,
    *,
    storage: Any,
    account_id: str,
    job_id: str,
    days: int | None,
    trash: bool,
    dry_run: bool,
    project_id: str | None = None,
    child_tables: tuple[str, ...] = (),
) -> bool:
    """Purge a managed job after checking its ownership and current holds.

    Scheduled retention with a policy age purges fileless jobs. An explicit,
    scoped trash purge may omit the age and commit an exact file removal
    intent before rechecking protections and applying it.
    """
    from core.infrastructure.db.db_pool import active_transaction_connection, transaction_connection

    if (
        not isinstance(storage, LocalFilesystemStorageAdapter)
        or (days is None and (not trash or not project_id))
        or not conn.autocommit
        or active_transaction_connection(conn) is not None
    ):
        return False
    if dry_run:
        phases = (False,)
    elif days is None:
        phases = (False, True)
    else:
        phases = (True,)
    for apply in phases:
        try:
            with transaction_connection(conn) as tx, tx.cursor() as cur:
                if not _prepare_or_apply(
                    cur,
                    plane=ArtifactDatasetPlane(storage=storage),
                    storage=storage,
                    account_id=account_id,
                    job_id=job_id,
                    days=days,
                    trash=trash,
                    project_id=project_id,
                    dry_run=dry_run,
                    apply=apply,
                    child_tables=child_tables,
                ):
                    return False
        except Exception as exc:
            sqlstate = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
            if sqlstate == "55P03":
                return False
            raise
    return True


def run_managed_job_retention(
    conn,
    *,
    storage: Any,
    policies: list[Any],
    dry_run: bool,
    child_tables: tuple[str, ...],
) -> tuple[int, int, int]:
    """Scan one bounded page, then isolate each candidate in short transactions."""
    if not isinstance(storage, LocalFilesystemStorageAdapter):
        logger.warning("Managed job retention requires local filesystem storage")
        return 0, 0, 0
    global _candidate_after
    deadline = time.monotonic() + _MAX_PASS_SECONDS
    after = _candidate_after
    jobs = trash_jobs = failed = attempted = 0
    while attempted < _MAX_CANDIDATES and time.monotonic() < deadline:
        with conn.cursor() as cur:
            candidates = _candidate_rows(cur, policies, after=after)
        if not candidates:
            after = None
            break
        for account_id, job_id, days, trash in candidates:
            if attempted >= _MAX_CANDIDATES or time.monotonic() >= deadline:
                break
            after = job_id
            attempted += 1
            try:
                purged = purge_managed_job(
                    conn,
                    storage=storage,
                    account_id=account_id,
                    job_id=job_id,
                    days=days,
                    trash=trash,
                    dry_run=dry_run,
                    child_tables=child_tables,
                )
            except Exception:
                failed += 1
                logger.exception("Managed retention attempt failed for job %s", job_id)
                continue
            jobs += int(purged and not trash)
            trash_jobs += int(purged and trash)
    if not dry_run:
        _candidate_after = after
    held = attempted - jobs - trash_jobs - failed
    if held:
        logger.info("Scheduled managed job retention skipped %d ineligible or locked jobs", held)
    return jobs, trash_jobs, failed
