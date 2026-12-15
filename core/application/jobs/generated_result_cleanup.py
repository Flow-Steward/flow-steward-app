"""Account-scoped preview for retention of generated workflow files."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from core.application.jobs.job_artifact_access import (
    artifact_metadata_belongs_to_job,
    artifact_metadata_is_downloadable,
)
from core.application.jobs.job_invocation_artifacts import (
    JobReplaySnapshotError,
    load_replay_snapshot,
)
from core.application.jobs.workflow_run_projection import _artifact_id_from_reference
from core.application.management.errors import ServiceUnavailableError

GENERATED_RESULT_SOURCE = "generated_result_source"
HTTP_REQUEST_RESULT = "http_request"
FILE_FROM_BASE64_RESULT = "file_from_base64"
_TRUSTED_GENERATED_SOURCES = frozenset({HTTP_REQUEST_RESULT, FILE_FROM_BASE64_RESULT})
_TERMINAL_JOB_STATUSES = frozenset({"completed", "failed", "cancelled", "max_iterations"})
_MAX_SCAN_ROWS = 1_024
_MAX_SCAN_DOCUMENT_BYTES = 65_536
_MAX_OBJECT_LOOKUPS = 128
_MAX_REPLAY_SNAPSHOTS = 32
_MAX_REPLAY_CIPHERTEXT_BYTES = 2 * _MAX_SCAN_DOCUMENT_BYTES
_SCAN_LIMIT_MESSAGE = "Cleanup preview exceeds the supported account scan size"

_ACCOUNT_JOBS_SQL = """
    WITH scope AS (SELECT %s::uuid AS account_id, %s::int AS max_scan_bytes)
    SELECT j.id::text, j.project_id::text, j.status, j.finished_at,
           (j.deleted_at IS NOT NULL OR p.deleted_at IS NOT NULL),
           CASE WHEN octet_length(j.meta::text) > scope.max_scan_bytes THEN NULL
                ELSE COALESCE(j.meta, '{}'::jsonb) END
      FROM scope JOIN jobs j ON j.account_id = scope.account_id
      JOIN projects p ON p.id = j.project_id AND p.account_id = scope.account_id
    LIMIT %s
"""

_PROTECTED_REFERENCE_DOCUMENTS_SQL = """
        SELECT jsonb_build_array(outputs_jsonb, source_job_id) AS payload
          FROM workflow_kept_test_outputs JOIN scope USING (account_id)
        UNION ALL
        SELECT jsonb_build_array(reviewed_values, changed_values)
          FROM approval_decision_journal JOIN scope USING (account_id)
        UNION ALL
        SELECT jsonb_build_array(artifact_refs_jsonb, response_summary_jsonb)
          FROM external_effects JOIN scope USING (account_id)
        UNION ALL
        SELECT minted_artifact_ids_jsonb
          FROM external_effect_output_reconciliations JOIN scope USING (account_id)
        UNION ALL
        SELECT jsonb_build_array(r.captured_input, r.original_outcome, r.replay_outcome)
          FROM job_step_replays r JOIN jobs j ON j.id = r.job_id JOIN scope USING (account_id)
        UNION ALL
        SELECT jsonb_build_array(config, extra)
          FROM projects JOIN scope USING (account_id)
        UNION ALL
        SELECT definition_jsonb
          FROM workflow_definition_snapshots JOIN scope USING (account_id)
        UNION ALL
        SELECT jsonb_build_array(trigger, settings)
          FROM registry_workflows JOIN scope USING (account_id)
        UNION ALL
        SELECT jsonb_build_array(context_inject, override, input_mapping_jsonb,
                                 output_mapping_jsonb, error_policy_jsonb, boundary_contract_jsonb)
          FROM registry_workflow_steps JOIN scope USING (account_id)
        UNION ALL
        SELECT jsonb_build_array(body_jsonb, error_policy_jsonb, boundary_contract_jsonb)
          FROM registry_workflow_groups JOIN scope USING (account_id)
        UNION ALL
        SELECT jsonb_build_array(over_selector, body_jsonb, error_policy_jsonb,
                                 boundary_contract_jsonb)
          FROM registry_workflow_for_each JOIN scope USING (account_id)
        UNION ALL
        SELECT inputs
          FROM scheduled_jobs JOIN scope USING (account_id)
        UNION ALL
        SELECT input_mapping_jsonb
          FROM workflow_entrypoints JOIN scope USING (account_id)
        UNION ALL
        SELECT payload
          FROM workflow_wait_events JOIN scope USING (account_id)
         WHERE consumed_at IS NULL
        UNION ALL
        SELECT value_jsonb
          FROM extension_project_state JOIN scope USING (account_id)
"""

_PROTECTED_REFERENCES_SQL = f"""
    WITH scope AS (SELECT %s::uuid AS account_id, %s::int AS max_scan_bytes),
    reference_docs AS ({_PROTECTED_REFERENCE_DOCUMENTS_SQL})
    SELECT CASE WHEN octet_length(payload::text) <= scope.max_scan_bytes THEN payload END,
           NULL::text
      FROM reference_docs CROSS JOIN scope
    UNION ALL
    SELECT NULL::jsonb, COALESCE(effect.project_id::text, '')
      FROM external_effect_replays replay
      JOIN external_effects effect USING (effect_id, account_id)
      JOIN scope USING (account_id)
     WHERE replay.replay_state = 'available'
    LIMIT %s
"""  # nosec B608 - interpolates only the module constant above; every value is bound.


@dataclass(frozen=True, slots=True)
class GeneratedResultCleanupEntry:
    artifact_id: str
    project_id: str
    job_id: str
    filename: str
    size_bytes: int
    saved_at: datetime
    eligible_at: datetime
    protection: str | None


@dataclass(frozen=True, slots=True)
class GeneratedResultCleanupPreview:
    eligible: tuple[GeneratedResultCleanupEntry, ...]
    protected: tuple[GeneratedResultCleanupEntry, ...]

    @property
    def eligible_count(self) -> int:
        return len(self.eligible)

    @property
    def eligible_bytes(self) -> int:
        return sum(entry.size_bytes for entry in self.eligible)


def _json_object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _reference_ids(value: Any) -> Iterator[str]:
    # Runtime references appear both as typed dictionaries and as handles nested
    # in arbitrary JSON outputs. Match exact strings only.
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str):
            artifact_id = _artifact_id_from_reference(item)
            if artifact_id:
                yield artifact_id


def _declared_artifact_ids(meta: dict[str, Any]) -> Iterator[str]:
    outputs = _json_object(meta.get("workflow_outputs"))
    for output in _json_object(outputs.get("artifacts")).values():
        for reference in output if isinstance(output, list) else [output]:
            artifact_id = _artifact_id_from_reference(reference)
            if artifact_id:
                yield artifact_id


def _replay_reference_ids(
    artifact_plane: Any,
    pointer: Any,
    *,
    account_id: str,
    project_id: str,
    job_id: str,
) -> set[str] | None:
    """Return replay references, or a conservative hold where scope is unverified."""
    if artifact_plane is None or not isinstance(pointer, dict):
        return None
    artifact_id = pointer.get("artifact_id")
    plaintext_size = pointer.get("size_bytes")
    if (
        not isinstance(artifact_id, str)
        or type(plaintext_size) is not int
        or not 0 < plaintext_size <= _MAX_SCAN_DOCUMENT_BYTES
    ):
        return None
    try:
        metadata = artifact_plane.get_persisted_artifact(artifact_id)
        if not isinstance(metadata, dict):
            return None
        ciphertext_size = metadata.get("size_bytes")
        owner = _json_object(metadata.get("owner_scope"))
        # Replay snapshots created by the canonical writer carry the project and
        # job, whose account was established by the joined jobs query.
        if (
            owner.get("account_id") not in (None, "", account_id)
            or owner.get("project_id") != project_id
            or owner.get("job_id") != job_id
            or type(ciphertext_size) is not int
            or not 0 < ciphertext_size <= _MAX_REPLAY_CIPHERTEXT_BYTES
        ):
            return None
        snapshot = load_replay_snapshot(
            artifact_plane=artifact_plane, pointer=pointer, project_id=project_id, job_id=job_id
        )
    except JobReplaySnapshotError as exc:
        return set() if exc.code == "job.replay_snapshot_expired" else None
    except Exception:
        return None
    return set(_reference_ids(snapshot)) - {job_id}


def _saved_at(metadata: dict[str, Any]) -> datetime | None:
    # Creation may precede a streamed write. The storage writer updates the
    # sidecar on persistence. Later updates can only extend retention.
    raw_values = (
        metadata.get("created_at"),
        metadata.get("updated_at", metadata.get("created_at")),
    )
    values: list[int | float] = []
    try:
        for value in raw_values:
            # Exactly int or float: a bool or other subclass is not a timestamp.
            if (
                not isinstance(value, int | float)
                or type(value) not in (int, float)
                or not math.isfinite(value)
            ):
                return None
            values.append(value)
        return datetime.fromtimestamp(max(values), UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _protection_reason(
    *,
    protected_reference: bool,
    owner_scope: dict[str, Any],
    trashed: bool,
    active_hold: str | None,
    owner_expiry: datetime,
    now: datetime,
    not_before: datetime | None,
) -> str | None:
    if protected_reference:
        return "input_or_other_reference"
    source = owner_scope.get(GENERATED_RESULT_SOURCE)
    if not isinstance(source, str) or source not in _TRUSTED_GENERATED_SOURCES:
        return "unverified_provenance"
    if trashed:
        return "trash"
    if active_hold:
        return active_hold
    if owner_expiry > now:
        return "run_retention"
    if not_before is not None and not_before > now:
        return "notice_period"
    return None


def _entry(
    *,
    artifact_id: str,
    metadata: dict[str, Any] | None,
    account_id: str,
    project_id: str,
    job_id: str,
    finished_at: datetime,
    trashed: bool,
    protected_reference: bool,
    active_hold: str | None,
    retention: timedelta,
    now: datetime,
    not_before: datetime | None,
) -> GeneratedResultCleanupEntry | None:
    if not isinstance(metadata, dict):
        return None
    owner_scope = _json_object(metadata.get("owner_scope"))
    if (
        owner_scope.get("account_id") != account_id
        or owner_scope.get("project_id") != project_id
        or owner_scope.get("job_id") != job_id
        or metadata.get("producer_job_id") not in (None, "", job_id)
        or metadata.get("retention_class") != "run_window"
        or metadata.get("upload_error")
        or not artifact_metadata_belongs_to_job(
            metadata,
            artifact_id=artifact_id,
            project_id=project_id,
            job_id=job_id,
            account_id=account_id,
        )
        or not artifact_metadata_is_downloadable(metadata)
    ):
        return None
    object_key = metadata.get("object_key")
    filename = metadata.get("filename")
    size = metadata.get("size_bytes")
    if (
        not isinstance(filename, str)
        or not filename
        or "/" in filename
        or "\\" in filename
        or object_key != f"artifacts/{artifact_id}/{filename}"
        or type(size) is not int
        or size < 0
    ):
        return None
    saved_at = _saved_at(metadata)
    if saved_at is None or saved_at > now - retention:
        return None
    owner_expiry = finished_at + retention
    eligible_at = max(saved_at + retention, owner_expiry, not_before or owner_expiry)
    protection = _protection_reason(
        protected_reference=protected_reference,
        owner_scope=owner_scope,
        trashed=trashed,
        active_hold=active_hold,
        owner_expiry=owner_expiry,
        now=now,
        not_before=not_before,
    )
    return GeneratedResultCleanupEntry(
        artifact_id, project_id, job_id, filename, size, saved_at, eligible_at, protection
    )


def preview_generated_result_cleanup(
    connection: Any,
    *,
    account_id: str,
    retention_days: int,
    now: datetime,
    resolve_artifact: Callable[[str], dict[str, Any] | None],
    not_before: datetime | None = None,
    artifact_plane: Any = None,
) -> GeneratedResultCleanupPreview:
    """Report generated-file eligibility using fresh account and storage facts.

    The caller authorizes the account and provides the effective retention and
    notice boundary. Open jobs can hold opaque checkpoint or grant references,
    so the preview conservatively holds all files in that account while work is
    open. This read provides no exclusion against concurrent use or deletion.
    """
    if not account_id or type(retention_days) is not int or retention_days < 1:
        raise ValueError("An account and a positive retention period are required")
    if now.utcoffset() is None or (not_before is not None and not_before.utcoffset() is None):
        raise ValueError("Cleanup preview requires timezone-aware timestamps")
    retention = timedelta(days=retention_days)
    scan_params = (account_id, _MAX_SCAN_DOCUMENT_BYTES, _MAX_SCAN_ROWS + 1)
    with connection.cursor() as cursor:
        cursor.execute(_ACCOUNT_JOBS_SQL, scan_params)
        jobs = cursor.fetchall()
        if len(jobs) > _MAX_SCAN_ROWS or any(row[5] is None for row in jobs):
            raise ServiceUnavailableError(_SCAN_LIMIT_MESSAGE)
        cursor.execute(_PROTECTED_REFERENCES_SQL, scan_params)
        reference_rows = cursor.fetchall()
        if len(reference_rows) > _MAX_SCAN_ROWS or any(
            payload is None and opaque_project is None for payload, opaque_project in reference_rows
        ):
            raise ServiceUnavailableError(_SCAN_LIMIT_MESSAGE)

    statuses = {row[2] for row in jobs}
    active_hold = None
    if "awaiting_approval" in statuses:
        active_hold = "open_approval"
    elif statuses - _TERMINAL_JOB_STATUSES:
        active_hold = "active_run"

    protected_ids = {
        reference for payload, _ in reference_rows for reference in _reference_ids(payload)
    }
    opaque_effect_projects = {
        opaque_project for _, opaque_project in reference_rows if opaque_project is not None
    }
    opaque_replay_jobs: dict[str, set[str]] = {}
    replay_lookups = 0
    declaring_jobs: dict[str, set[str]] = {}
    for job_id, project_id, status, _, _, raw_meta in jobs:
        if status not in _TERMINAL_JOB_STATUSES:
            continue
        meta = _json_object(raw_meta)
        # Ordinary progress telemetry includes this job's own ID. A reference
        # from a different job or a durable record still protects the source.
        protected_ids.update(
            reference
            for reference in _reference_ids(
                {key: value for key, value in meta.items() if key != "workflow_outputs"}
            )
            if reference != job_id
        )
        replay_pointer = meta.get("replay_snapshot")
        if replay_pointer is not None and active_hold is None:
            replay_lookups += 1
            replay_ids = None
            if replay_lookups <= _MAX_REPLAY_SNAPSHOTS:
                replay_ids = _replay_reference_ids(
                    artifact_plane,
                    replay_pointer,
                    account_id=account_id,
                    project_id=project_id,
                    job_id=job_id,
                )
            if replay_ids is None:
                opaque_replay_jobs.setdefault(project_id, set()).add(job_id)
            else:
                protected_ids.update(replay_ids)
        for artifact_id in _reference_ids(meta.get("workflow_outputs")):
            declaring_jobs.setdefault(artifact_id, set()).add(job_id)

    eligible: list[GeneratedResultCleanupEntry] = []
    protected: list[GeneratedResultCleanupEntry] = []
    candidates = []
    for job_id, project_id, status, finished_at, trashed, raw_meta in jobs:
        if status != "completed" or not isinstance(finished_at, datetime):
            continue
        if finished_at.utcoffset() is None or finished_at > now:
            continue
        for artifact_id in dict.fromkeys(_declared_artifact_ids(_json_object(raw_meta))):
            candidates.append((artifact_id, job_id, project_id, finished_at, trashed))
            if len(candidates) > _MAX_OBJECT_LOOKUPS:
                raise ServiceUnavailableError(_SCAN_LIMIT_MESSAGE)
    for artifact_id, job_id, project_id, finished_at, trashed in candidates:
        replay_hold = (
            "" in opaque_effect_projects
            or project_id in opaque_effect_projects
            or bool(opaque_replay_jobs.get(project_id, set()) - {job_id})
        )
        row = _entry(
            artifact_id=artifact_id,
            metadata=resolve_artifact(artifact_id),
            account_id=account_id,
            project_id=project_id,
            job_id=job_id,
            finished_at=finished_at,
            trashed=trashed,
            protected_reference=(
                artifact_id in protected_ids
                or job_id in protected_ids
                or len(declaring_jobs.get(artifact_id, ())) > 1
            ),
            active_hold=active_hold or ("unverified_replay_reference" if replay_hold else None),
            retention=retention,
            now=now,
            not_before=not_before,
        )
        if row is not None:
            (protected if row.protection else eligible).append(row)

    def ordered(
        rows: Iterable[GeneratedResultCleanupEntry],
    ) -> tuple[GeneratedResultCleanupEntry, ...]:
        return tuple(sorted(rows, key=lambda row: (row.eligible_at, row.artifact_id)))

    return GeneratedResultCleanupPreview(ordered(eligible), ordered(protected))
