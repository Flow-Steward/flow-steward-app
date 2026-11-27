"""Authorized metadata resolution for job-owned artifact downloads."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from core.application.management.errors import (
    ServiceConflictError,
    ServiceNotFoundError,
    ServiceUnavailableError,
)

_MESSAGE_ARTIFACT_NOT_FOUND = "Artifact not found"


@dataclass(frozen=True, slots=True)
class JobArtifactDownload:
    artifact_id: str
    filename: str
    content_type: str
    size_bytes: int
    # Presentation MIME never widens inline-preview eligibility.
    preview_content_type: str | None = None


def _metadata_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        dumped = value.model_dump(mode="json")
        return dict(dumped) if isinstance(dumped, dict) else {}
    if hasattr(value, "dump"):
        dumped = value.dump()
        return dict(dumped) if isinstance(dumped, dict) else {}
    return dict(value) if isinstance(value, dict) else {}


def artifact_metadata_is_downloadable(metadata: dict[str, Any]) -> bool:
    """Return whether metadata proves that a complete object was persisted.

    Legacy artifact sidecars predate ``persistence_status``. Those writers only
    persisted metadata after the object body and checksum were stored, so an
    absent status remains compatible when both durable fields are present. Any
    explicit non-available status stays fail-closed.
    """

    persistence_status = str(metadata.get("persistence_status") or "").strip().lower()
    status_allows_download = persistence_status == "available" or not persistence_status
    return bool(
        status_allows_download
        and not bool(metadata.get("expired"))
        and str(metadata.get("object_key") or "").strip()
        and str(metadata.get("sha256") or "").strip()
    )


def artifact_metadata_belongs_to_job(
    metadata: dict[str, Any],
    *,
    artifact_id: str,
    project_id: str,
    job_id: str,
    account_id: str = "",
) -> bool:
    """Check the exact file, project and recorded owner or producer of a job artifact."""
    owner_scope = metadata.get("owner_scope")
    if owner_scope is not None and not isinstance(owner_scope, dict):
        return False
    owner = owner_scope or {}
    expected_project_id = str(project_id or "").strip()
    expected_job_id = str(job_id or "").strip()
    expected_artifact_id = str(artifact_id or "").strip()
    owner_project = str(owner.get("project_id") or "").strip()
    legacy_project = str(metadata.get("project_id") or "").strip()
    if (
        not expected_project_id
        or not expected_job_id
        or not expected_artifact_id
        or str(metadata.get("artifact_id") or "").strip() != expected_artifact_id
        or (owner_project or legacy_project) != expected_project_id
        or (owner_project and legacy_project and owner_project != legacy_project)
    ):
        return False

    expected_account = str(account_id or "").strip()
    if expected_account and any(
        value and value != expected_account
        for value in (
            str(owner.get("account_id") or "").strip(),
            str(metadata.get("account_id") or "").strip(),
        )
    ):
        return False

    jobs = {
        str(owner.get("job_id") or "").strip(),
        str(metadata.get("producer_job_id") or "").strip(),
    } - {""}
    run_id = str(metadata.get("run_id") or "").strip()
    if jobs:
        # Deliberate adoption retains the producer beside the parent owner.
        # A legacy run reference cannot override either explicit attribution.
        return expected_job_id in jobs and (
            not run_id.startswith("job:") or run_id.removeprefix("job:") in jobs
        )
    if run_id == f"job:{expected_job_id}":
        return True
    # Old rows with an explicit owner project also used the bare job id.
    return bool(owner_project and run_id == expected_job_id)


def resolve_job_artifact_download(
    *,
    job: dict[str, Any],
    artifact_id: str,
    resolve_artifact: Callable[[str], Any] | None,
) -> JobArtifactDownload:
    """Resolve one complete artifact after exact project and job ownership checks."""

    normalized_artifact_id = str(artifact_id or "").strip()
    if not normalized_artifact_id:
        raise ServiceNotFoundError(_MESSAGE_ARTIFACT_NOT_FOUND)
    if not callable(resolve_artifact):
        raise ServiceUnavailableError("Artifact storage is not available")

    metadata = _metadata_dict(resolve_artifact(normalized_artifact_id))
    expected_project_id = str(job.get("project_id") or "").strip()
    expected_job_id = str(job.get("id") or "").strip()
    if not artifact_metadata_belongs_to_job(
        metadata,
        artifact_id=normalized_artifact_id,
        project_id=expected_project_id,
        job_id=expected_job_id,
        account_id=str(job.get("account_id") or ""),
    ):
        raise ServiceNotFoundError(_MESSAGE_ARTIFACT_NOT_FOUND)

    if not artifact_metadata_is_downloadable(metadata):
        raise ServiceConflictError("Artifact is not available for download")

    try:
        size_bytes = max(0, int(metadata.get("size_bytes") or 0))
    except (TypeError, ValueError):
        raise ServiceConflictError("Artifact metadata is invalid") from None

    from core.application.extensions.artifact_presentation import artifact_presentation_view

    # Ownership and availability above are checked against the original row.
    # Empty when the row declares no type: the preview then falls back to the file's extension.
    preview_content_type = str(metadata.get("content_type") or "").strip()
    metadata = artifact_presentation_view(metadata, resolve_artifact=resolve_artifact)
    return JobArtifactDownload(
        artifact_id=normalized_artifact_id,
        filename=str(metadata.get("filename") or "artifact.bin").strip() or "artifact.bin",
        content_type=str(metadata.get("content_type") or "application/octet-stream").strip()
        or "application/octet-stream",
        size_bytes=size_bytes,
        preview_content_type=preview_content_type,
    )


__all__ = [
    "JobArtifactDownload",
    "artifact_metadata_belongs_to_job",
    "artifact_metadata_is_downloadable",
    "resolve_job_artifact_download",
]
