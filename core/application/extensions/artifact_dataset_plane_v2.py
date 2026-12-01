"""Artifact persistence and replay ownership composition."""

from __future__ import annotations

import contextlib
import hashlib
import json
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from typing import Any
from urllib.parse import urlparse

from core.application.extensions.artifact_dataset_operations import DatasetOperationsMixin
from core.application.extensions.artifact_plane_values import (
    DEFAULT_ARTIFACT_UPLOAD_FINALIZE_MAX_SIZE_BYTES,
    PREPARING_RESERVATION_TTL_SECONDS,
    ArtifactHandle,
    _artifact_grant_url_is_supported,
    _new_id,
    _preview_text,
    _replay_owner_manifest,
    artifact_metadata_key,
)
from core.application.extensions.artifact_retention import (
    ArtifactRetentionMixin,
    _normalize_retention,
    _owner_retention_expiry,
)
from core.application.management.errors import ServiceConflictError
from core.infrastructure.extension_runtime.artifact_plane_storage_quota import (
    register_artifact_plane_storage_quota,
)
from core.infrastructure.extension_runtime.object_storage import (
    _MESSAGE_MAX_SIZE_BYTES_MUST_BE_A_POSITIVE_INTEGER,
    APPLICATION_JSON_VALUE,
    OCTET_STREAM_VALUE,
    InMemoryObjectStorage,
    ObjectStorageAdapter,
    _opened_object_stream,
    _positive_int,
    _safe_artifact_filename,
)


class ArtifactDatasetPlane(DatasetOperationsMixin, ArtifactRetentionMixin):
    """Handle-based metadata plane. Blob bodies stay in object storage."""

    def __init__(self, *, storage: ObjectStorageAdapter | None = None, storage_quota=None):
        self._storage: ObjectStorageAdapter = storage or InMemoryObjectStorage()
        self._artifacts: dict[str, dict[str, Any]] = {}
        self._datasets: dict[str, dict[str, Any]] = {}
        self._ownership_lock = threading.RLock()
        self._storage_quota = storage_quota

    def requires_mediated_upload(self, row: dict[str, Any]) -> bool:
        return self._storage_quota is not None and self._storage_quota.requires_mediated_upload(
            row.get("owner_scope") or {}
        )

    def reserve_storage_body(
        self,
        row: dict[str, Any],
        size_bytes: int,
        *,
        can_retry_closed: Callable[[], bool] | None = None,
    ):
        if self._storage_quota is None:
            return None
        retry = {"can_retry_closed": can_retry_closed} if can_retry_closed is not None else {}
        return self._storage_quota.reserve(
            row.get("owner_scope") or {}, row["object_key"], size_bytes, **retry
        )

    def release_storage_body(self, row: dict[str, Any], *, object_key: str | None = None) -> None:
        if self._storage_quota is not None:
            self._storage_quota.release(
                row.get("owner_scope") or {}, object_key or row["object_key"]
            )

    @contextlib.contextmanager
    def protect_storage_body_write(
        self, row: dict[str, Any], *, size_bytes: int, metadata_key: str
    ) -> Iterator[None]:
        """Reserve known file bytes before a callback writes its immutable object."""
        quota = self.reserve_storage_body(row, size_bytes)
        try:
            yield
            if quota is not None:
                stored = self._storage.stat(row["object_key"])
                if not isinstance(stored, dict) or stored.get("size_bytes") != size_bytes:
                    raise RuntimeError("Managed storage body size verification failed")
                quota.commit(size_bytes)
        except Exception:
            if quota is not None:
                with contextlib.suppress(Exception):
                    object_key = row["object_key"]
                    abort_fn = getattr(self._storage, "abort_incomplete_uploads", None)
                    if callable(abort_fn):
                        abort_fn(object_key)
                    self._storage.delete(object_key)
                    if self._storage.stat(object_key) is None:
                        quota.abort()
                        self._storage.delete(metadata_key)
            raise

    def _persist_owner_manifest(self, row: dict[str, Any], *, kind: str) -> str | None:
        manifest = _replay_owner_manifest(row, kind=kind)
        if manifest is None:
            return None
        key, payload = manifest
        self._storage.put(
            key,
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            content_type=APPLICATION_JSON_VALUE,
        )
        return key

    def create_artifact(
        self,
        *,
        artifact_id: str | None = None,
        owner_scope: dict[str, Any],
        run_id: str,
        step_id: str,
        filename: str,
        content_type: str,
        retention_class: str = "run_window",
        body: bytes | None = None,
        quota_exempt: bool = False,
    ) -> tuple[ArtifactHandle, dict[str, Any]]:
        retention = _normalize_retention(retention_class)
        now = time.time()
        artifact_id = str(artifact_id or "").strip() or _new_id("art")
        if artifact_id in self._artifacts:
            raise ValueError("artifact_id already exists")
        safe_filename = _safe_artifact_filename(filename)
        object_key = f"artifacts/{artifact_id}/{safe_filename}"

        meta = {
            "artifact_id": artifact_id,
            "owner_scope": dict(owner_scope or {}),
            "run_id": str(run_id or "").strip(),
            "step_id": str(step_id or "").strip(),
            "filename": safe_filename,
            "content_type": str(content_type or OCTET_STREAM_VALUE).strip(),
            "retention_class": retention,
            "expires_at": _owner_retention_expiry(retention, now, owner_scope),
            "expired": False,
            "object_key": object_key,
            "size_bytes": 0,
            "sha256": "",
            "preview_text": "",
            "persistence_status": "preparing",
            "preparation_expires_at": now + PREPARING_RESERVATION_TTL_SECONDS,
            "created_at": now,
            "updated_at": now,
        }
        quota = (
            self.reserve_storage_body(meta, len(body))
            if body is not None and not quota_exempt
            else None
        )
        manifest = _replay_owner_manifest(meta, kind="artifact")
        manifest_key = manifest[0] if manifest is not None else None
        try:
            # Persist cleanup authority before the body side effect.
            self._storage.put(
                artifact_metadata_key(artifact_id),
                json.dumps(meta, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                content_type=APPLICATION_JSON_VALUE,
            )
            manifest_key = self._persist_owner_manifest(meta, kind="artifact")
            if body is not None:
                resolved_content_type = (
                    str(meta.get("content_type") or OCTET_STREAM_VALUE).strip()
                    or OCTET_STREAM_VALUE
                )
                stored = self._storage.put(
                    object_key,
                    bytes(body),
                    content_type=resolved_content_type,
                )
                meta["size_bytes"] = int(stored.get("size_bytes") or 0)
                meta["sha256"] = str(stored.get("sha256") or "").strip()
                meta["preview_text"] = _preview_text(body)
                meta["persistence_status"] = "available"
                meta.pop("preparation_expires_at", None)
                meta["updated_at"] = time.time()
                self._storage.put(
                    artifact_metadata_key(artifact_id),
                    json.dumps(meta, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                    content_type=APPLICATION_JSON_VALUE,
                )
            if quota is not None:
                quota.commit(meta["size_bytes"])
        except Exception:
            body_absent = body is None
            if body is not None:
                try:
                    deleted = bool(self._storage.delete(object_key))
                    body_absent = deleted or self._storage.stat(object_key) is None
                except Exception:
                    body_absent = False
            if body_absent and quota is not None:
                try:
                    quota.abort()
                except Exception:
                    body_absent = False
            if body_absent:
                with contextlib.suppress(Exception):
                    self._storage.delete(artifact_metadata_key(artifact_id))
                if manifest_key:
                    with contextlib.suppress(Exception):
                        self._storage.delete(manifest_key)
            raise
        self._artifacts[artifact_id] = meta
        return ArtifactHandle(artifact_id=artifact_id), dict(meta)

    def create_artifact_from_stream(
        self,
        *,
        artifact_id: str | None = None,
        owner_scope: dict[str, Any],
        run_id: str,
        step_id: str,
        filename: str,
        content_type: str,
        chunks: Iterable[bytes],
        max_size_bytes: int,
        retention_class: str = "run_window",
        allow_in_memory: bool = True,
    ) -> tuple[ArtifactHandle, dict[str, Any]]:
        if not allow_in_memory and isinstance(self._storage, InMemoryObjectStorage):
            raise RuntimeError("public_attachment_memory_storage_unsupported")
        retention = _normalize_retention(retention_class)
        now = time.time()
        artifact_id = str(artifact_id or "").strip() or _new_id("art")
        if artifact_id in self._artifacts:
            raise ValueError("artifact_id already exists")
        safe_filename = _safe_artifact_filename(filename)
        object_key = f"artifacts/{artifact_id}/{safe_filename}"
        resolved_content_type = (
            str(content_type or OCTET_STREAM_VALUE).strip() or OCTET_STREAM_VALUE
        )
        meta = {
            "artifact_id": artifact_id,
            "owner_scope": dict(owner_scope or {}),
            "run_id": str(run_id or "").strip(),
            "step_id": str(step_id or "").strip(),
            "filename": safe_filename,
            "content_type": resolved_content_type,
            "retention_class": retention,
            "expires_at": _owner_retention_expiry(retention, now, owner_scope),
            "expired": False,
            "object_key": object_key,
            "size_bytes": 0,
            "sha256": "",
            "preview_text": "",
            "persistence_status": "preparing",
            "preparation_expires_at": now + PREPARING_RESERVATION_TTL_SECONDS,
            "created_at": now,
            "updated_at": now,
        }
        quota = self.reserve_storage_body(meta, max_size_bytes)
        manifest = _replay_owner_manifest(meta, kind="artifact")
        manifest_key = manifest[0] if manifest is not None else None
        try:
            # Persist the cleanup pointer before the object-store side effect.
            # A process crash during put_stream can then recover both the final
            # object and any S3 multipart upload by its exact object key.
            self._storage.put(
                artifact_metadata_key(artifact_id),
                json.dumps(meta, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                content_type=APPLICATION_JSON_VALUE,
            )
            manifest_key = self._persist_owner_manifest(meta, kind="artifact")
            stored = self._storage.put_stream(
                object_key,
                chunks,
                content_type=resolved_content_type,
                max_size_bytes=max_size_bytes,
            )
            stored_size = int(stored.get("size_bytes") or 0)
            stored_sha = str(stored.get("sha256") or "").strip()
            stat_fn = getattr(self._storage, "stat", None)
            if not callable(stat_fn):
                raise RuntimeError("Artifact storage adapter must support stat()")
            stat = stat_fn(object_key)
            stat_size = stat.get("size_bytes") if isinstance(stat, dict) else None
            if (
                not isinstance(stat, dict)
                or int(stat_size if stat_size is not None else -1) != stored_size
            ):
                raise RuntimeError("artifact_integrity_error")
            updated = dict(meta)
            updated["size_bytes"] = stored_size
            updated["sha256"] = stored_sha
            updated["persistence_status"] = "available"
            updated.pop("preparation_expires_at", None)
            updated["updated_at"] = time.time()
            self._storage.put(
                artifact_metadata_key(artifact_id),
                json.dumps(updated, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                content_type=APPLICATION_JSON_VALUE,
            )
            if quota is not None:
                quota.commit(stored_size)
            self._artifacts[artifact_id] = updated
            return ArtifactHandle(artifact_id=artifact_id), dict(updated)
        except Exception:
            body_absent = False
            try:
                abort_fn = getattr(self._storage, "abort_incomplete_uploads", None)
                if callable(abort_fn):
                    abort_fn(object_key)
                deleted = bool(self._storage.delete(object_key))
                stat_fn = getattr(self._storage, "stat", None)
                body_absent = deleted or (callable(stat_fn) and stat_fn(object_key) is None)
            except Exception:
                body_absent = False
            # The sidecar is the durable recovery pointer. Never remove it while
            # an attachment body (or an incomplete multipart upload) may remain.
            if body_absent and quota is not None:
                try:
                    quota.abort()
                except Exception:
                    body_absent = False
            if body_absent:
                with contextlib.suppress(Exception):
                    self._storage.delete(artifact_metadata_key(artifact_id))
                if manifest_key:
                    with contextlib.suppress(Exception):
                        self._storage.delete(manifest_key)
            self._artifacts.pop(artifact_id, None)
            raise

    def get_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        artifact_id = str(artifact_id or "").strip()
        row = self._artifacts.get(artifact_id)
        if row is None:
            try:
                raw = self._storage.get(artifact_metadata_key(artifact_id))
                candidate = json.loads(raw) if raw else None
            except Exception:
                candidate = None
            if (
                isinstance(candidate, dict)
                and str(candidate.get("artifact_id") or "").strip() == artifact_id
                and str(candidate.get("object_key") or "").startswith(f"artifacts/{artifact_id}/")
            ):
                row = candidate
                self._artifacts[artifact_id] = row
        if not row:
            return None
        # Canonical lookup must never read a presentation sidecar: callers
        # have not yet checked job/project ownership or download availability.
        result = dict(row)
        result.pop("presentation", None)
        return result

    def get_durable_artifact_metadata(self, artifact_id: str) -> dict[str, Any] | None:
        """Read the artifact identity directly from its durable sidecar."""
        if not artifact_id or "/" in artifact_id or "\\" in artifact_id:
            return None
        raw = self._storage.get(artifact_metadata_key(artifact_id))
        try:
            row = json.loads(raw) if raw else None
        except (UnicodeError, ValueError):
            return None
        if not isinstance(row, dict) or row.get("artifact_id") != artifact_id:
            return None
        object_key = row.get("object_key")
        if not isinstance(object_key, str) or not object_key.startswith(
            f"artifacts/{artifact_id}/"
        ):
            return None
        return row

    def get_persisted_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        """Read durable artifact metadata and verify its body without using the cache."""
        row = self.get_durable_artifact_metadata(artifact_id)
        if row is None:
            return None
        stat = self._storage.stat(row["object_key"])
        if stat is None or row.get("size_bytes") != stat.get("size_bytes"):
            return None
        checksum = stat.get("sha256")
        if checksum and row.get("sha256") != checksum:
            return None
        return row

    @property
    def supports_exact_local_cleanup(self) -> bool:
        from core.application.extensions.artifact_storage import LocalFilesystemStorageAdapter

        return isinstance(self._storage, LocalFilesystemStorageAdapter)

    def delete_exact_local_artifact_body(
        self,
        object_key: str,
        *,
        sha256: str,
        size_bytes: int,
        allow_absent: bool,
        before_delete: Callable[[], None],
    ) -> bool:
        """Verify an exact local artifact body and durably unlink it during maintenance."""
        from core.application.extensions.artifact_storage import LocalFilesystemStorageAdapter

        if not isinstance(self._storage, LocalFilesystemStorageAdapter):
            return False
        return self._storage.delete_exact(
            object_key,
            sha256=sha256,
            size_bytes=size_bytes,
            allow_absent=allow_absent,
            before_delete=before_delete,
        )

    def mark_local_artifact_body_removed(
        self,
        artifact_id: str,
        *,
        account_id: str,
        project_id: str,
        job_id: str,
        object_key: str,
        sha256: str,
        size_bytes: int,
        clear_preview: bool = False,
    ) -> bool:
        """Retain history while disabling the removed artifact's download and preview."""
        if not self.supports_exact_local_cleanup:
            return False
        row = self.get_durable_artifact_metadata(artifact_id)
        if row is None:
            return False
        owner = row.get("owner_scope")
        if (
            not isinstance(owner, dict)
            or (owner.get("account_id"), owner.get("project_id"), owner.get("job_id"))
            != (account_id, project_id, job_id)
            or (row.get("object_key"), row.get("sha256"), row.get("size_bytes"))
            != (object_key, sha256, size_bytes)
            or self._storage.stat(object_key) is not None
        ):
            return False
        if not row.get("expired") or (clear_preview and row.get("preview_text")):
            row["expired"] = True
            if clear_preview:
                row["preview_text"] = ""
            payload = json.dumps(row, separators=(",", ":")).encode()
            self._storage.put_stream(
                artifact_metadata_key(artifact_id),
                (payload,),
                content_type=APPLICATION_JSON_VALUE,
                max_size_bytes=len(payload),
            )
        self._artifacts.pop(artifact_id, None)
        return True

    def read_artifact_presentation(
        self, authorized_metadata: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Read display data only after the caller authorized the original row."""
        from .artifact_presentation import _owner_json, matching_presentation, presentation_key

        artifact_id = str(authorized_metadata.get("artifact_id") or "")
        try:
            original = self._storage.get(artifact_metadata_key(artifact_id))
            row = json.loads(original) if original else None
            if (
                not isinstance(row, dict)
                or row.get("artifact_id") != artifact_id
                or row.get("object_key") != authorized_metadata.get("object_key")
                or _owner_json(row) != _owner_json(authorized_metadata)
                or row.get("sha256") != authorized_metadata.get("sha256")
                or row.get("size_bytes") != authorized_metadata.get("size_bytes")
                or not row.get("sha256")
                or row.get("expired")
                or row.get("upload_error")
                or row.get("persistence_status") not in (None, "available")
                or (row.get("expires_at") is not None and float(row["expires_at"]) <= time.time())
            ):
                return None
            raw = self._storage.get(presentation_key(artifact_id))
            return matching_presentation(row, json.loads(raw) if raw else None)
        except Exception:
            return None

    def commit_artifact_presentation(
        self,
        artifact_id: str,
        claim: dict[str, Any],
        *,
        expected_owner_json: str | None = None,
        expected_object_key: str | None = None,
    ) -> None:
        from .artifact_presentation import (
            _owner_json,
            matching_presentation,
            presentation_key,
            validate_presentation_claim,
        )

        # Read durable original metadata first. Cached early-finalization rows do
        # not authorize a sidecar after another process has removed the original.
        raw = self._storage.get(artifact_metadata_key(artifact_id))
        row = json.loads(raw) if raw else None
        normalized = validate_presentation_claim(claim)

        def original_matches(candidate):
            return (
                isinstance(candidate, dict)
                and matching_presentation(candidate, normalized) is not None
                and (expected_owner_json is None or _owner_json(candidate) == expected_owner_json)
                and (
                    expected_object_key is None
                    or candidate.get("object_key") == expected_object_key
                )
            )

        if not original_matches(row):
            raise ValueError("artifact_presentation_original_unavailable")
        key = presentation_key(artifact_id)
        body = json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode()
        put_if_absent = getattr(self._storage, "put_if_absent", None)
        if not callable(put_if_absent):
            raise ValueError("artifact_presentation_atomic_storage_required")
        created = put_if_absent(key, body, content_type=APPLICATION_JSON_VALUE)
        if not created and self._storage.get(key) != body:
            raise ValueError("artifact_presentation_conflict")
        # Recheck the fresh durable identity across the conditional publication.
        refreshed = self._storage.get(artifact_metadata_key(artifact_id))
        if not original_matches(json.loads(refreshed) if refreshed else None):
            if created:
                self._storage.delete(key)
            raise ValueError("artifact_presentation_original_unavailable")

    def transfer_child_artifact_to_parent(
        self,
        artifact_id: str,
        *,
        project_id: str,
        child_job_id: str,
        parent_job_id: str,
    ) -> dict[str, Any]:
        """Adopt a completed child artifact without copying or reading its body.

        The parent becomes the retention owner while the durable child remains
        recorded as the producer. Repeating the same transfer is idempotent;
        cross-project or cross-job adoption fails closed.
        """

        clean_artifact_id = str(artifact_id or "").strip()
        clean_project_id = str(project_id or "").strip()
        clean_child_job_id = str(child_job_id or "").strip()
        clean_parent_job_id = str(parent_job_id or "").strip()
        if not all(
            (
                clean_artifact_id,
                clean_project_id,
                clean_child_job_id,
                clean_parent_job_id,
            )
        ):
            raise ValueError("artifact transfer identity is required")
        if clean_child_job_id == clean_parent_job_id:
            raise ValueError("child and parent jobs must be different")

        with self._ownership_lock:
            row = self.get_artifact(clean_artifact_id)
            if not isinstance(row, dict):
                raise ValueError("child artifact does not exist")
            owner = row.get("owner_scope")
            owner = dict(owner) if isinstance(owner, dict) else {}
            existing_project_id = str(owner.get("project_id") or "").strip()
            existing_job_id = str(owner.get("job_id") or "").strip()
            existing_producer_job_id = str(row.get("producer_job_id") or "").strip()

            if existing_project_id != clean_project_id:
                raise ValueError("child artifact belongs to another project")
            if existing_job_id == clean_parent_job_id:
                if existing_producer_job_id != clean_child_job_id:
                    raise ValueError("child artifact belongs to another job")
                return dict(row)
            if existing_job_id != clean_child_job_id:
                raise ValueError("child artifact belongs to another job")
            if existing_producer_job_id not in {"", clean_child_job_id}:
                raise ValueError("child artifact belongs to another producer")

            updated_owner = dict(owner)
            updated_owner["project_id"] = clean_project_id
            updated_owner["job_id"] = clean_parent_job_id
            updated = dict(row)
            updated["owner_scope"] = updated_owner
            updated["producer_job_id"] = clean_child_job_id
            updated["producer_run_id"] = str(row.get("run_id") or clean_child_job_id).strip()
            updated["run_id"] = clean_parent_job_id
            updated["updated_at"] = time.time()

            old_manifest = _replay_owner_manifest(row, kind="artifact")
            new_manifest = _replay_owner_manifest(updated, kind="artifact")
            if old_manifest is None or new_manifest is None:
                raise ValueError("child artifact ownership metadata is incomplete")
            old_manifest_key = old_manifest[0]
            new_manifest_key, new_manifest_payload = new_manifest
            metadata_key = artifact_metadata_key(clean_artifact_id)
            encoded_updated = json.dumps(
                updated,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")

            self._storage.put(
                new_manifest_key,
                json.dumps(
                    new_manifest_payload,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8"),
                content_type=APPLICATION_JSON_VALUE,
            )
            try:
                self._storage.put(
                    metadata_key,
                    encoded_updated,
                    content_type=APPLICATION_JSON_VALUE,
                )
            except Exception:
                with contextlib.suppress(Exception):
                    self._storage.delete(new_manifest_key)
                raise

            try:
                self._storage.delete(old_manifest_key)
                if self._storage.stat(old_manifest_key) is not None:
                    raise RuntimeError("child artifact owner manifest could not be removed")
            except Exception as exc:
                rollback_ok = True
                try:
                    self._storage.put(
                        metadata_key,
                        json.dumps(
                            row,
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ).encode("utf-8"),
                        content_type=APPLICATION_JSON_VALUE,
                    )
                    self._storage.delete(new_manifest_key)
                    rollback_ok = self._storage.stat(new_manifest_key) is None
                except Exception:
                    rollback_ok = False
                if not rollback_ok:
                    raise RuntimeError("child artifact ownership transfer rollback failed") from exc
                raise RuntimeError("child artifact ownership transfer failed") from exc

            self._artifacts[clean_artifact_id] = updated
            return dict(updated)

    def read_artifact_bytes(
        self,
        artifact_id: str,
        *,
        max_size_bytes: int,
    ) -> bytes | None:
        """Read one artifact body through an explicit caller-owned size bound."""
        max_size = _positive_int(max_size_bytes)
        if max_size is None:
            raise ValueError(_MESSAGE_MAX_SIZE_BYTES_MUST_BE_A_POSITIVE_INTEGER)
        row = self.get_artifact(artifact_id)
        if not isinstance(row, dict):
            return None
        declared_size = int(row.get("size_bytes") or 0)
        if declared_size > max_size:
            raise ValueError("artifact body exceeds max_size_bytes")
        object_key = str(row.get("object_key") or "").strip()
        if not object_key:
            return None
        body = self._storage.get(object_key)
        if body is None:
            return None
        payload = bytes(body)
        if len(payload) > max_size:
            raise ValueError("artifact body exceeds max_size_bytes")
        return payload

    def delete_artifact(self, artifact_id: str) -> bool:
        """Remove an unpublished artifact created during a failed operation."""
        artifact_id = str(artifact_id or "").strip()
        row = self.get_artifact(artifact_id)
        if not isinstance(row, dict):
            return False
        try:
            object_key = str(row.get("object_key") or "")
            if object_key:
                abort_fn = getattr(self._storage, "abort_incomplete_uploads", None)
                if callable(abort_fn):
                    abort_fn(object_key)
                self._storage.delete(object_key)
                if self._storage.stat(object_key) is not None:
                    return False
                self.release_storage_body(row)
            claim_key = f"_replay_owners/artifact/{artifact_id}.json"
            self._storage.delete(claim_key)
            if self._storage.stat(claim_key) is not None:
                return False
            manifest = _replay_owner_manifest(row, kind="artifact")
            if manifest is not None:
                self._storage.delete(manifest[0])
                if self._storage.stat(manifest[0]) is not None:
                    return False
            from .artifact_presentation import presentation_key

            self._storage.delete(presentation_key(artifact_id))
            if self._storage.stat(presentation_key(artifact_id)) is not None:
                return False
            metadata_key = artifact_metadata_key(artifact_id)
            self._storage.delete(metadata_key)
            if self._storage.stat(metadata_key) is not None:
                return False
        except Exception:
            return False
        self._artifacts.pop(artifact_id, None)
        return True

    def bind_replay_owner(
        self,
        *,
        artifact_id: str | None = None,
        dataset_id: str | None = None,
        project_id: str,
        job_id: str,
    ) -> dict[str, Any]:
        """Bind an unowned pre-launch handle to its immutable replay owner once."""
        clean_artifact_id = str(artifact_id or "").strip()
        clean_dataset_id = str(dataset_id or "").strip()
        clean_project_id = str(project_id or "").strip()
        clean_job_id = str(job_id or "").strip()
        if bool(clean_artifact_id) == bool(clean_dataset_id):
            raise ValueError("exactly one replay handle is required")
        if not clean_project_id or not clean_job_id:
            raise ValueError("replay owner project_id and job_id are required")

        kind = "artifact" if clean_artifact_id else "dataset"
        object_id = clean_artifact_id or clean_dataset_id
        row = self.get_artifact(object_id) if kind == "artifact" else self.get_dataset(object_id)
        if not isinstance(row, dict):
            raise ValueError("replay handle does not exist")
        owner = row.get("owner_scope")
        owner = dict(owner) if isinstance(owner, dict) else {}
        existing_project_id = str(owner.get("project_id") or "").strip()
        existing_job_id = str(owner.get("job_id") or "").strip()
        if existing_project_id not in {"", clean_project_id}:
            raise ValueError("replay handle belongs to another project")
        if existing_job_id not in {"", clean_job_id}:
            raise ValueError("replay handle belongs to another job")
        if existing_project_id == clean_project_id and existing_job_id == clean_job_id:
            return dict(row)

        owner["project_id"] = clean_project_id
        owner["job_id"] = clean_job_id
        updated = dict(row)
        updated["owner_scope"] = owner
        updated["updated_at"] = time.time()
        claim_key = f"_replay_owners/{kind}/{object_id}.json"
        claim = json.dumps(
            {
                "kind": kind,
                "object_id": object_id,
                "project_id": clean_project_id,
                "job_id": clean_job_id,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        put_if_absent = getattr(self._storage, "put_if_absent", None)
        if not callable(put_if_absent):
            raise RuntimeError("artifact storage must support atomic replay owner claims")
        if not put_if_absent(claim_key, claim, content_type=APPLICATION_JSON_VALUE):
            try:
                existing_claim = self._storage.get(claim_key)
            except Exception as exc:
                raise ValueError("replay handle ownership is already claimed") from exc
            if existing_claim != claim:
                raise ValueError("replay handle ownership is already claimed")
        self._persist_owner_manifest(updated, kind=kind)
        metadata_key = (
            artifact_metadata_key(object_id)
            if kind == "artifact"
            else f"datasets/{object_id}/meta.json"
        )
        self._storage.put(
            metadata_key,
            json.dumps(updated, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            content_type=APPLICATION_JSON_VALUE,
        )
        if kind == "artifact":
            self._artifacts[object_id] = updated
        else:
            self._datasets[object_id] = updated
        return dict(updated)

    def cleanup_output_grant_placeholder_status(self, object_id: str, *, kind: str) -> str:
        """Remove a minted output placeholder without conflating I/O errors with absence."""
        normalized_kind = str(kind or "").strip().lower()
        normalized_id = str(object_id or "").strip()
        if normalized_kind not in {"artifact", "dataset"} or not normalized_id:
            return "unknown"

        collection = "artifacts" if normalized_kind == "artifact" else "datasets"
        cache = self._artifacts if normalized_kind == "artifact" else self._datasets
        metadata_key = (
            artifact_metadata_key(normalized_id)
            if normalized_kind == "artifact"
            else f"datasets/{normalized_id}/meta.json"
        )
        row = cache.get(normalized_id)
        if row is None:
            try:
                raw = self._storage.get(metadata_key)
            except Exception:
                return "unknown"
            if raw is None:
                # Output grants persist this recovery pointer before exposing a
                # writable body. Cleanup removes it only after verifying the
                # body absent, so a definitive miss proves the grant is absent.
                return "verified_absent"
            try:
                candidate = json.loads(raw)
            except (TypeError, ValueError):
                return "unknown"
            if not isinstance(candidate, dict):
                return "unknown"
            row = candidate

        id_field = f"{normalized_kind}_id"
        object_key = str(row.get("object_key") or "").strip()
        expected_prefix = f"{collection}/{normalized_id}/"
        if str(row.get(id_field) or "").strip() != normalized_id or not object_key.startswith(
            expected_prefix
        ):
            return "unknown"
        if normalized_kind == "dataset" and object_key != f"datasets/{normalized_id}/rows.json":
            return "unknown"

        try:
            if normalized_kind == "artifact":
                abort_fn = getattr(self._storage, "abort_incomplete_uploads", None)
                if callable(abort_fn):
                    abort_fn(object_key)
            self._storage.delete(object_key)
            if self._storage.stat(object_key) is not None:
                return "unknown"
            manifest = _replay_owner_manifest(row, kind=normalized_kind)
            if manifest is not None:
                self._storage.delete(manifest[0])
                if self._storage.stat(manifest[0]) is not None:
                    return "unknown"
            if normalized_kind == "artifact":
                from .artifact_presentation import presentation_key

                self._storage.delete(presentation_key(normalized_id))
                if self._storage.stat(presentation_key(normalized_id)) is not None:
                    return "unknown"
            self._storage.delete(metadata_key)
            if self._storage.stat(metadata_key) is not None:
                return "unknown"
        except Exception:
            return "unknown"
        cache.pop(normalized_id, None)
        return "removed"

    def artifact_presigned_url(
        self, artifact_id: str, *, method: str, ttl_seconds: int = 600
    ) -> str:
        row = self.get_artifact(artifact_id)
        if not row:
            return ""
        safe_method = str(method or "GET").strip().upper()
        object_key = str(row.get("object_key") or "").strip()
        if not object_key:
            return ""
        unavailable = (
            str(row.get("upload_status") or "").strip().lower() == "rejected"
            or str(row.get("upload_error") or "").strip()
            or not str(row.get("sha256") or "").strip()
        )
        if safe_method == "GET" and unavailable:
            return ""
        if safe_method == "PUT":
            if self.requires_mediated_upload(row):
                return ""
            if (
                str(row.get("upload_status") or "").strip().lower() == "rejected"
                or str(row.get("upload_error") or "").strip()
                or str(row.get("sha256") or "").strip()
            ):
                return ""
            stat_fn = getattr(self._storage, "stat", None)
            if callable(stat_fn):
                stat = stat_fn(object_key)
                if isinstance(stat, dict):
                    return ""
        url = self._storage.presign(
            object_key,
            method=safe_method,
            ttl_seconds=ttl_seconds,
        )
        if not _artifact_grant_url_is_supported(url):
            return ""
        return url

    def artifact_public_download_url(
        self,
        artifact_id: str,
        *,
        method: str = "GET",
        filename: str,
        ttl_seconds: int = 600,
    ) -> str:
        """Return a direct browser download grant for one persisted artifact."""

        if str(method or "GET").strip().upper() != "GET":
            return ""
        row = self.get_artifact(artifact_id)
        if not row:
            return ""
        object_key = str(row.get("object_key") or "").strip()
        unavailable = (
            not object_key
            or str(row.get("upload_status") or "").strip().lower() == "rejected"
            or str(row.get("upload_error") or "").strip()
            or not str(row.get("sha256") or "").strip()
        )
        if unavailable:
            return ""
        presign = getattr(self._storage, "presign_public_download", None)
        if not callable(presign):
            return ""
        from .artifact_presentation import ArtifactPresentationResolver, artifact_presentation_view

        # The browser-download caller has already authorized this original.
        view = artifact_presentation_view(row, resolve_artifact=ArtifactPresentationResolver(self))
        presentation_type = (
            {"content_type": view["content_type"]} if view.get("presentation") else {}
        )
        url = str(
            presign(
                object_key,
                filename=str(
                    view.get("filename")
                    if view.get("presentation")
                    else filename or row.get("filename") or "artifact.bin"
                ),
                ttl_seconds=ttl_seconds,
                **presentation_type,
            )
            or ""
        ).strip()
        return url if str(urlparse(url).scheme or "").lower() in {"http", "https"} else ""

    def write_artifact_content(
        self,
        artifact_id: str,
        *,
        body: bytes,
        content_type: str = "",
    ) -> dict[str, Any] | None:
        """Store an extension's upload for a backend that could not presign one.

        AC17-R123. When storage can hand out a URL the extension writes straight to
        it and the platform only finalizes afterwards. When it cannot, the bytes
        arrive here instead, and the sequence has to stay the same one: put the object
        under the row's own key, then run the existing finalization so the checksum,
        size and status are computed by the code that already owns that question.

        A body is written once. The grant that authorized this is single-use on the
        extension side, but that is the extension's own bookkeeping; refusing a second
        write here is what makes it true for the platform, and it costs one read of a
        row we have already loaded.
        """
        row = self.get_artifact(artifact_id)
        if not row:
            return None
        object_key = str(row.get("object_key") or "").strip()
        if not object_key:
            return None
        if str(row.get("sha256") or "").strip():
            raise ValueError("Artifact bodies are immutable once written")
        resolved_type = (
            str(content_type or "").strip()
            or str(row.get("content_type") or "").strip()
            or "application/octet-stream"
        )
        return self._write_granted_body(
            row,
            body,
            content_type=resolved_type,
            metadata_key=artifact_metadata_key(artifact_id),
            finalize=lambda: self.finalize_artifact_upload(artifact_id, content_type=resolved_type),
        )

    def _write_granted_body(self, row, body, *, content_type, metadata_key, finalize):
        object_key = row["object_key"]

        def still_unfinished() -> bool:
            raw = self._storage.get(metadata_key)
            try:
                current = json.loads(raw) if raw else None
            except (UnicodeError, ValueError):
                return False
            return (
                isinstance(current, dict)
                and not current.get("sha256")
                and current.get("object_key") == object_key
                and current.get("owner_scope") == row.get("owner_scope")
            )

        quota = self.reserve_storage_body(
            row,
            len(body),
            can_retry_closed=lambda: still_unfinished() and self._storage.stat(object_key) is None,
        )
        if quota is None:
            self._storage.put(object_key, body, content_type=content_type)
            return finalize()
        written = False
        try:
            written = self._storage.put_if_absent(object_key, body, content_type=content_type)
            if not written:
                raise ServiceConflictError("This storage object already has a body")
            stored = self._storage.stat(object_key)
            stored_size = stored.get("size_bytes") if isinstance(stored, dict) else None
            if stored_size != len(body):
                raise RuntimeError("Managed upload size verification failed")
            quota.commit(stored_size)
            result = finalize()
        except Exception:
            with contextlib.suppress(Exception):
                if written and still_unfinished():
                    self._storage.delete(object_key)
                if self._storage.stat(object_key) is None:
                    quota.abort()
            raise
        if result is None or not result.get("sha256"):
            self._storage.delete(object_key)
            if self._storage.stat(object_key) is None:
                quota.abort()
        return result

    def artifact_local_stream(
        self,
        artifact_id: str,
        *,
        chunk_size: int = 1024 * 1024,
    ) -> tuple[Iterator[bytes], int] | None:
        """Stream one persisted artifact when this process has to serve it itself.

        An authorized download comes back through the API whenever nobody can
        hand the browser a URL it is able to fetch. That is not a property of the
        backend: ``local_fs`` never has such a URL, and object storage has one
        only when the deployment named a public endpoint for it (AC17-R130).
        Deciding that is the caller's job — it asks for a URL first and comes here
        when none came back — so the only question answered here is whether this
        object can be read at all. ``None`` means it cannot: an incomplete row, a
        storage backend that cannot stream, or an object that is no longer there.
        The caller never sees the object key or a filesystem path.

        The object is opened here, before any response is started, so a missing
        object becomes an error rather than an empty or truncated ``200``.

        Returns the chunks together with the size those chunks will actually
        add up to, so a caller that declares a length declares the one it is
        about to send rather than the one the metadata row remembers.
        """

        stream_fn = getattr(self._storage, "stream", None)
        stat_fn = getattr(self._storage, "stat", None)
        if not callable(stream_fn) or not callable(stat_fn):
            return None
        row = self.get_artifact(artifact_id)
        if not row:
            return None
        object_key = str(row.get("object_key") or "").strip()
        unavailable = (
            not object_key
            or str(row.get("upload_status") or "").strip().lower() == "rejected"
            or str(row.get("upload_error") or "").strip()
            or not str(row.get("sha256") or "").strip()
        )
        if unavailable:
            return None
        stat = stat_fn(object_key)
        if not isinstance(stat, dict):
            return None
        size_bytes = max(0, int(stat.get("size_bytes") or 0))
        chunks = _opened_object_stream(
            stream_fn(object_key, chunk_size=max(1, int(chunk_size or 1))),
            expected_bytes=size_bytes,
        )
        return None if chunks is None else (chunks, size_bytes)

    def artifact_upload_stat(self, artifact_id: str) -> dict[str, Any] | None:
        row = self.get_artifact(artifact_id)
        if not row:
            return None
        object_key = str(row.get("object_key") or "").strip()
        if not object_key:
            return None
        stat_fn = getattr(self._storage, "stat", None)
        if not callable(stat_fn):
            return None
        stat = stat_fn(object_key)
        if not isinstance(stat, dict):
            return None
        return dict(stat)

    def finalize_artifact_upload(
        self,
        artifact_id: str,
        *,
        content_type: str | None = None,
        max_size_bytes: int | None = None,
    ) -> dict[str, Any] | None:
        """Refresh artifact metadata after a direct object-store upload."""
        row = self.get_artifact(artifact_id)
        if not row:
            return None
        object_key = str(row.get("object_key") or "").strip()
        if not object_key:
            return None
        max_size = _positive_int(max_size_bytes) or DEFAULT_ARTIFACT_UPLOAD_FINALIZE_MAX_SIZE_BYTES
        stat_fn = getattr(self._storage, "stat", None)
        if not callable(stat_fn):
            raise RuntimeError(
                "Artifact storage adapter must support stat() before upload finalization"
            )
        stat = stat_fn(object_key)
        if stat is None:
            return None
        stat_size = _positive_int(stat.get("size_bytes"))
        if stat_size is None:
            return None
        if stat_size > max_size:
            return self._reject_artifact_upload(
                row,
                artifact_id=artifact_id,
                object_key=object_key,
                size_bytes=stat_size,
                error_code="artifact_size_limit_exceeded",
            )
        body = self._storage.get(object_key)
        if body is None:
            return None
        payload = bytes(body)
        if len(payload) > max_size:
            return self._reject_artifact_upload(
                row,
                artifact_id=artifact_id,
                object_key=object_key,
                size_bytes=len(payload),
                error_code="artifact_size_limit_exceeded",
            )
        updated = dict(row)
        updated.pop("presentation", None)
        updated["content_type"] = (
            str(content_type or updated.get("content_type") or OCTET_STREAM_VALUE).strip()
            or OCTET_STREAM_VALUE
        )
        updated["size_bytes"] = len(payload)
        updated["sha256"] = hashlib.sha256(payload).hexdigest()
        updated["preview_text"] = _preview_text(payload)
        updated["persistence_status"] = "available"
        updated.pop("preparation_expires_at", None)
        updated["updated_at"] = time.time()
        self._storage.put(
            f"artifacts/_metadata/{artifact_id}.json",
            json.dumps(updated, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            content_type=APPLICATION_JSON_VALUE,
        )
        self._artifacts[str(updated.get("artifact_id") or artifact_id)] = updated
        return dict(updated)

    def _reject_artifact_upload(
        self,
        row: dict[str, Any],
        *,
        artifact_id: str,
        object_key: str,
        size_bytes: int,
        error_code: str,
    ) -> dict[str, Any]:
        deleted = self._storage.delete(object_key)
        updated = dict(row)
        updated["size_bytes"] = int(size_bytes)
        updated["sha256"] = ""
        updated["preview_text"] = ""
        updated["upload_status"] = "rejected"
        updated["upload_error"] = error_code
        updated["object_deleted"] = bool(deleted)
        updated["updated_at"] = time.time()
        self._artifacts[str(updated.get("artifact_id") or artifact_id)] = updated
        with contextlib.suppress(Exception):
            self._storage.put(
                f"artifacts/_metadata/{artifact_id}.json",
                json.dumps(updated, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                content_type=APPLICATION_JSON_VALUE,
            )
        return dict(updated)


def _runtime_storage_quota():
    from core.application.settings.artifact_storage_quota import runtime_artifact_storage_quota

    return runtime_artifact_storage_quota


# build_artifact_storage accounts this plane's writes against the process storage quota.
register_artifact_plane_storage_quota(ArtifactDatasetPlane, _runtime_storage_quota)
