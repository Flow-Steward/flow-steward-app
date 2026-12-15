"""Artifact body I/O and storage-quota accounting for the artifact dataset plane.

Every object body the plane stores goes through these helpers: reserving and
releasing the process storage quota, writing a granted body exactly once,
finalizing a direct upload, and streaming a stored body back. They were split
out of ``artifact_dataset_plane_v2`` unchanged; ``ArtifactDatasetPlane`` mixes
them in, and ``_runtime_storage_quota`` is the provider it registers so
``build_artifact_storage`` accounts the plane's writes against the quota.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
from collections.abc import Callable, Iterator
from typing import Any, Protocol

from core.application.extensions.artifact_plane_values import (
    DEFAULT_ARTIFACT_UPLOAD_FINALIZE_MAX_SIZE_BYTES,
    _preview_text,
    artifact_metadata_key,
)
from core.application.management.errors import ServiceConflictError
from core.infrastructure.extension_runtime.object_storage import (
    APPLICATION_JSON_VALUE,
    OCTET_STREAM_VALUE,
    ObjectStorageAdapter,
    _opened_object_stream,
    _positive_int,
)


class _GetArtifact(Protocol):
    def __call__(self, artifact_id: str) -> dict[str, Any] | None: ...


class ArtifactBodyStorageMixin:
    """Quota-accounted body writes, upload finalization and body streaming."""

    _storage: ObjectStorageAdapter
    _artifacts: dict[str, dict[str, Any]]
    _storage_quota: Any
    get_artifact: _GetArtifact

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
