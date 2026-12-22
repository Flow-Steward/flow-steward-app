"""The file a workflow read its rows from, kept in the base as the original of its cards."""

from __future__ import annotations

import hashlib
import mimetypes
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any, Protocol

from core.application.knowledge_base.files import FilePlane, NewFile, add_file
from core.application.knowledge_base.models import FieldError, validation_failed
from core.application.knowledge_base.run_access import RunScope
from core.application.knowledge_base.storage import StorageSession

_OFFICE = "application/vnd.openxmlformats-officedocument."
#: Python knows these only where the system has its own list of types, a container has none.
_OFFICE_TYPES = {
    ".xlsx": f"{_OFFICE}spreadsheetml.sheet",
    ".docx": f"{_OFFICE}wordprocessingml.document",
    ".pptx": f"{_OFFICE}presentationml.presentation",
}


class RunFilePlane(FilePlane, Protocol):
    def get_artifact(self, artifact_id: str) -> dict[str, Any] | None: ...
    def read_artifact_bytes(self, artifact_id: str, *, max_size_bytes: int) -> bytes | None: ...


def _refused(message: str) -> Exception:
    return validation_failed(
        [FieldError("original.file", "not_found", message)], code="knowledge_step_invalid"
    )


def _file_of_run(plane: RunFilePlane | None, scope: RunScope, value: Any, name: str) -> NewFile:
    """The file as the run holds it. A run names only files of its own project."""
    from core.infrastructure.config.workflow_file_limits import workflow_upload_max_bytes

    handle = str(value.get("artifact_id") or "") if isinstance(value, Mapping) else str(value)
    # Extension actions name a file as ``artifact:<id>``.
    artifact_id = handle.strip().removeprefix("artifact:")
    meta = plane.get_artifact(artifact_id) if plane is not None and artifact_id else None
    owner = (meta or {}).get("owner_scope") or {}
    if not meta or (owner.get("account_id"), owner.get("project_id")) != (
        scope.run.account_id,
        scope.run.project_id,
    ):
        raise _refused("The run has no such file")
    try:
        body = plane.read_artifact_bytes(artifact_id, max_size_bytes=workflow_upload_max_bytes())
    except ValueError:
        raise _refused("The file is larger than uploads may be") from None
    if body is None:
        raise _refused("The file of the run could not be read")
    content_type = str(meta.get("content_type") or "")
    if name:
        # A file from a folder arrives as bytes without a name and a type.
        name = name.replace("\\", "/").rpartition("/")[2]
        if content_type in {"", "application/octet-stream"}:
            suffix = PurePosixPath(name).suffix.lower()
            content_type = (
                _OFFICE_TYPES.get(suffix) or mimetypes.guess_type(name)[0] or content_type
            )
    return NewFile(
        name=name or str(meta.get("filename") or ""), content_type=content_type, body=body
    )


def keep_original(
    session: StorageSession,
    plane: RunFilePlane | None,
    scope: RunScope,
    base_id: str,
    value: Any,
    *,
    name: str = "",
) -> dict[str, Any] | None:
    """Store the file and return its ``file_id`` and ``version``. The same name is a newer
    version of the same document, the same content is not stored twice. A Test Run stores
    nothing: it names what the base has already, or nothing."""
    new = _file_of_run(plane, scope, value, name)
    if not scope.run.test_run:
        stored = add_file(session, plane, scope, base_id, new)
        return {"file_id": stored["file_id"], "version": stored["version"]}
    with session() as storage:
        known = storage.file_by_content(
            base_id, hashlib.sha256(new.body).hexdigest()
        ) or storage.file_by_name(base_id, new.name)
    return {"file_id": known["file_id"], "version": int(known["version"])} if known else None


def with_original(
    cards: Sequence[Any], original: Mapping[str, Any], places: Sequence[Mapping[str, Any]]
) -> list[Any]:
    """Each card with the original and its own place in it."""
    return [
        {**card, "sources": [*(card.get("sources") or ()), {**original, **place}]}
        if isinstance(card, Mapping)
        else card
        for card, place in zip(cards, places, strict=True)
    ]


__all__ = ["keep_original", "with_original"]
