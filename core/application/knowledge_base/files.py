"""The original files of a knowledge base and their versions (ADR 0086 §5, §6).

The database lists every stored object from before its upload until the storage confirmed
its removal, so an interrupted upload or a failed removal is found by a query.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from uuid import uuid4

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import actor_of, is_manager, open_base
from core.application.knowledge_base.draft_saving import arrived_via
from core.application.knowledge_base.file_retention import UNUSED_DAYS
from core.application.knowledge_base.file_sources import (
    can_add_versions,
    may_open,
    readable_files,
)
from core.application.knowledge_base.models import (
    FieldError,
    conflict,
    is_uuid,
    validation_failed,
)
from core.application.knowledge_base.run_access import RunScope
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.errors import (
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceUnavailableError,
)
from core.application.management.scope import ScopeContext
from core.application.management.staged_attachment_service import (
    attachment_type_allowed,
    staged_attachment_filename_is_safe,
)

FILE_PURPOSE = "knowledge_file"
MAX_FILE_NAME = 255
LINK_MINUTES = 10
#: Bytes of a text file that are given together with the link.
MAX_INLINE_TEXT = 100_000
_TEXT_NAMES = (".txt", ".md", ".csv", ".json")
_OCTET_STREAM = "application/octet-stream"


class FilePlane(Protocol):
    """The part of the file storage that knowledge files need."""

    def create_artifact(self, **values: Any) -> tuple[Any, dict[str, Any]]: ...
    def delete_artifact(self, artifact_id: str) -> bool: ...
    def artifact_is_absent(self, artifact_id: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class NewFile:
    name: str
    content_type: str
    body: bytes
    #: The file this is a newer version of.
    file_id: str = ""
    #: The person said that a file of the same name is another document.
    separate: bool = False
    admins_only: bool = False
    document_date: str = ""


@dataclass(frozen=True, slots=True)
class Download:
    artifact_id: str
    filename: str
    content_type: str
    size_bytes: int


def _not_found() -> ServiceNotFoundError:
    message = "File not found"
    return ServiceNotFoundError(
        message, payload={"error": message, "code": "knowledge_file_not_found"}
    )


def _storage_unavailable() -> ServiceUnavailableError:
    message = "The file could not be stored. Try again"
    return ServiceUnavailableError(
        message, payload={"error": message, "code": "knowledge_file_storage_unavailable"}
    )


def _date(value: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise validation_failed(
            [FieldError("document_date", "invalid", "A date like 2027-01-31 is expected")],
            code="knowledge_file_invalid",
        ) from None


def check_file(new: NewFile) -> None:
    """The rules of every uploaded file: a plain name, the limit, the allowed types."""
    from core.infrastructure.config.runtime_config import workflow_file_type_filters
    from core.infrastructure.config.workflow_file_limits import workflow_upload_max_bytes
    from core.infrastructure.security.zip_guard import uploaded_archive_is_safe

    def refuse(code: str, message: str) -> Exception:
        return validation_failed([FieldError("file", code, message)], code=f"knowledge_file_{code}")

    if not staged_attachment_filename_is_safe(new.name) or len(new.name) > MAX_FILE_NAME:
        raise refuse("name_invalid", "The file name must be a plain name")
    if not new.body:
        raise refuse("empty", "The file is empty")
    limit = workflow_upload_max_bytes()
    if len(new.body) > limit:
        raise refuse("too_large", f"The file is larger than {limit / (1024 * 1024):g} MB")
    extensions, mimes = workflow_file_type_filters()
    if not attachment_type_allowed(
        filename=new.name,
        mime_type=new.content_type,
        allowed_extensions=extensions,
        # An assistant or a workflow may not know the type; the name decides then.
        allowed_mimes=mimes if new.content_type else set(),
    ):
        raise refuse("type_not_allowed", "Files of this type are not allowed here")
    if not uploaded_archive_is_safe(new.name, new.body):
        raise refuse("unsafe", "The archive is not safe to store")


def _version_view(scope: ScopeContext, row: Row) -> dict[str, Any]:
    return {
        "version": int(row["version"]),
        "file_name": row["file_name"],
        "content_type": row["content_type"],
        "size_bytes": int(row["size_bytes"]),
        "document_date": row["document_date"],
        "arrived_via": row["arrived_via"],
        "job_id": row["job_id"] if is_manager(scope) else None,
        "added_by": row["added_by"],
        "added_at": row["added_at"],
    }


def _stored(scope: ScopeContext, row: Row, *, repeated: bool) -> dict[str, Any]:
    return {
        "file_id": row["file_id"],
        "name": row["name"],
        "admins_only": row["admins_only"],
        "latest_version": int(row["latest_version"]),
        **_version_view(scope, row),
        # The same content was here already, so nothing was stored.
        "repeated": repeated,
    }


def _change_access(
    storage: KnowledgeStorage, scope: ScopeContext, base_id: str, file_id: str, *, admins_only: bool
) -> None:
    storage.set_file_access(file_id, admins_only=admins_only)
    # Links given out before do not know who holds them.
    storage.drop_file_links(base_id)
    storage.audit(
        account_id=str(scope.account_id),
        command="file.access",
        actor=actor_of(scope),
        target={"base_id": base_id, "file_id": file_id},
        payload={"admins_only": admins_only},
    )


def _already_here(
    storage: KnowledgeStorage, scope: ScopeContext, base_id: str, known: Row, new: NewFile
) -> dict[str, Any]:
    """The answer for content the base already has. "Administrators only" closes the stored
    file or is refused, never dropped; without it a closed file stays closed."""
    name = known["name"]
    closing = new.admins_only and not known["admins_only"]
    if closing and not can_add_versions(scope):
        message = (
            f"This base already has this document as “{name}”, open to everybody who reads "
            "the base. An administrator can close it"
        )
        raise ServiceForbiddenError(
            message,
            payload={"error": message, "code": "knowledge_file_close_forbidden", "name": name},
        )
    # Whoever has the document may name it as the original of a card.
    storage.add_sender(known["file_id"], actor_of(scope)[1])
    if closing:
        _change_access(storage, scope, base_id, known["file_id"], admins_only=True)
        known = {**known, "admins_only": True}
    notice = (
        f"This base already has this document as “{name}”, version {known['version']}, "
        "so it was not stored again."
    )
    if closing:
        notice += " It was open to every reader; from now on only administrators can open it."
    elif known["admins_only"]:
        notice += " Only administrators can open it."
    else:
        notice += " Everybody who reads the base can open it."
    return {**_stored(scope, known, repeated=True), "closed_now": closing, "notice": notice}


def _target(
    storage: KnowledgeStorage, scope: ScopeContext, base_id: str, new: NewFile
) -> Row | None:
    """The file this is a newer version of; None for a new document."""
    if new.file_id:
        rows = storage.file_versions(base_id, {new.file_id}) if is_uuid(new.file_id) else []
        if not rows or new.file_id not in readable_files(storage, scope, [new.file_id]):
            raise _not_found()
        found: Row | None = rows[0]
    else:
        found = None if new.separate else storage.file_by_name(base_id, new.name)
        if found is None:
            return None
        if not isinstance(scope, RunScope):
            # A person or an assistant is asked. A workflow takes the same name for the
            # same document: a folder has one file of a name.
            if found["file_id"] not in readable_files(storage, scope, [found["file_id"]]):
                # The caller may not know this file, so nothing is said about it.
                raise conflict(
                    f"“{new.name}” is taken by a file you cannot see. Add yours as another "
                    "document, or ask an administrator",
                    "knowledge_file_name_exists",
                    name=new.name,
                    can_add_version=False,
                )
            raise conflict(
                f"This base already has a file named “{found['name']}” with other content. "
                "Is this a newer version of it, or another document?",
                "knowledge_file_name_exists",
                file_id=found["file_id"],
                name=found["name"],
                latest_version=int(found["latest_version"]),
                can_add_version=can_add_versions(scope),
            )
    if not can_add_versions(scope):
        message = "Only an administrator adds a newer version of a file"
        raise ServiceForbiddenError(
            message, payload={"error": message, "code": "knowledge_file_version_forbidden"}
        )
    return found


def add_file(
    session: StorageSession,
    plane: FilePlane | None,
    scope: ScopeContext,
    base_id: str,
    new: NewFile,
) -> dict[str, Any]:
    """Store a file, or a newer version of one. Content the base already has is not stored
    again: the answer names the version that holds it."""
    check_file(new)
    document_date = _date(new.document_date)
    sha256 = hashlib.sha256(new.body).hexdigest()
    artifact_id = f"art_{uuid4().hex[:24]}"
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.WRITE_DRAFT)
        known = storage.file_by_content(base_id, sha256)
        if known is not None:
            return _already_here(storage, scope, base_id, known, new)
        _target(storage, scope, base_id, new)
        if plane is None:
            raise _storage_unavailable()
        storage.insert_file_object(artifact_id, str(base["account_id"]), base_id)
    try:
        plane.create_artifact(
            artifact_id=artifact_id,
            owner_scope={
                "account_id": str(base["account_id"]),
                "purpose": FILE_PURPOSE,
                "knowledge_base_id": base_id,
            },
            run_id=f"knowledge:{base_id}",
            step_id=FILE_PURPOSE,
            filename=new.name,
            content_type=new.content_type or _OCTET_STREAM,
            retention_class="persistent",
            body=new.body,
        )
        return _record(session, scope, base_id, new, artifact_id, sha256, document_date)
    except Exception as exc:
        with session() as storage:
            # The version may be stored and only the answer lost. Then its content stays.
            unneeded = storage.drop_file_object(artifact_id)
        if unneeded:
            remove_unneeded(session, plane, [artifact_id])
        if isinstance(exc, (OSError, RuntimeError)) and not hasattr(exc, "payload"):
            raise _storage_unavailable() from exc
        raise


def _record(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    new: NewFile,
    artifact_id: str,
    sha256: str,
    document_date: date | None,
) -> dict[str, Any]:
    with session() as storage:
        # Locked: two uploads of the same content or name wait for each other.
        open_base(storage, scope, base_id, Action.WRITE_DRAFT, lock=True)
        known = storage.file_by_content(base_id, sha256)
        if known is not None:
            storage.drop_file_object(artifact_id)
            return _already_here(storage, scope, base_id, known, new)
        target = _target(storage, scope, base_id, new)
        actor = actor_of(scope)
        if target is None:
            file_id = storage.insert_file(
                {
                    "base_id": base_id,
                    "name": new.name,
                    "admins_only": new.admins_only,
                    "created_by": actor[1],
                }
            )
        else:
            file_id = str(target["file_id"])
            if new.admins_only and not target["admins_only"]:
                _change_access(storage, scope, base_id, file_id, admins_only=True)
        version = int(target["latest_version"]) + 1 if target else 1
        storage.insert_file_version(
            {
                "file_id": file_id,
                "version": version,
                "base_id": base_id,
                "artifact_id": artifact_id,
                "file_name": new.name,
                "content_type": new.content_type or _OCTET_STREAM,
                "size_bytes": len(new.body),
                "sha256": sha256,
                "document_date": document_date,
                "arrived_via": arrived_via(scope),
                "job_id": scope.run.job_id if isinstance(scope, RunScope) else None,
                "added_by": actor[1],
            }
        )
        storage.audit(
            account_id=str(scope.account_id),
            command="file.add",
            actor=actor,
            target={"base_id": base_id, "file_id": file_id},
            payload={"version": version, "size_bytes": len(new.body)},
        )
        row = next(
            item
            for item in storage.file_versions(base_id, {file_id})
            if int(item["version"]) == version
        )
        return _stored(scope, row, repeated=False)


def _removal_date(row: Row) -> datetime | None:
    """When a file that no card uses is removed; None while it is needed."""
    if row["use_count"] or row["kept"]:
        return None
    if row["was_used"]:
        return datetime.now(UTC)
    return row["added_at"] + timedelta(days=UNUSED_DAYS)


def list_files(session: StorageSession, scope: ScopeContext, base_id: str) -> dict[str, Any]:
    """The files the caller may see, each with its versions, and the space they take."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.READ)
        rows = storage.files(base_id)
        seen = readable_files(storage, scope, [row["file_id"] for row in rows])
    files: dict[str, dict[str, Any]] = {}
    in_use = {row["file_id"] for row in rows if row["use_count"]}
    size = {"total": 0, "earlier_versions": 0, "unused": 0}
    for row in rows:
        bytes_ = int(row["size_bytes"])
        latest = int(row["version"]) == int(row["latest_version"])
        # The newest version stays while any card uses the document.
        row["kept"] = latest and row["file_id"] in in_use
        removal = _removal_date(row)
        size["total"] += bytes_
        size["earlier_versions"] += 0 if latest else bytes_
        size["unused"] += bytes_ if removal else 0
        if row["file_id"] not in seen:
            continue
        file = files.setdefault(
            row["file_id"],
            {
                "file_id": row["file_id"],
                "name": row["name"],
                "admins_only": row["admins_only"],
                "latest_version": int(row["latest_version"]),
                "can_open": may_open(scope, row),
                "card_count": 0,
                "older_card_count": 0,
                "versions": [],
            },
        )
        file["card_count"] += int(row["card_count"])
        file["older_card_count"] += 0 if latest else int(row["card_count"])
        file["versions"].append(
            {
                **_version_view(scope, row),
                "card_count": int(row["card_count"]),
                "removed_after": removal,
            }
        )
    return {
        "files": list(files.values()),
        "unused_days": UNUSED_DAYS,
        "can_add_version": can_add_versions(scope),
        **({"size_bytes": size} if is_manager(scope) else {}),
    }


def file_cards(
    session: StorageSession, scope: ScopeContext, base_id: str, file_id: str
) -> dict[str, Any]:
    """The cards made from a file. Those of an earlier version may need an update."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.READ)
        row = _latest(storage, scope, base_id, file_id)
        cards = storage.cards_of_file(file_id)
    latest = int(row["latest_version"])
    return {
        "file_id": file_id,
        "name": row["name"],
        "latest_version": latest,
        "cards": [
            {**card, "newer_version": latest if int(card["version"]) < latest else None}
            for card in sorted(cards, key=lambda item: (item["version"], item["title"] or ""))
            if card["published"] or is_manager(scope)
        ],
    }


def _latest(storage: KnowledgeStorage, scope: ScopeContext, base_id: str, file_id: str) -> Row:
    rows = storage.file_versions(base_id, {file_id}) if is_uuid(file_id) else []
    if not rows or file_id not in readable_files(storage, scope, [file_id]):
        raise _not_found()
    return rows[0]


def _version(
    storage: KnowledgeStorage, scope: ScopeContext, base_id: str, file_id: str, version: int | None
) -> Row:
    """The version the caller may open. It is a read of the base, written down when closed."""
    _base, allowed = open_base(storage, scope, base_id, Action.READ)
    latest = _latest(storage, scope, base_id, file_id)
    wanted = int(version or latest["latest_version"])
    row = next(
        (
            item
            for item in storage.file_versions(base_id, {file_id})
            if int(item["version"]) == wanted
        ),
        None,
    )
    if row is None:
        raise _not_found()
    if not may_open(scope, row) or isinstance(scope, RunScope):
        message = f"Only administrators can open “{row['name']}”"
        raise ServiceForbiddenError(
            message, payload={"error": message, "code": "knowledge_file_admins_only"}
        )
    if allowed.closed or row["admins_only"]:
        storage.audit(
            account_id=str(scope.account_id),
            command="file.open",
            actor=actor_of(scope),
            target={"base_id": base_id, "file_id": file_id},
            payload={"version": wanted, "credential": scope.credential_id or ""},
        )
    return row


def _download(row: Row) -> Download:
    return Download(
        artifact_id=row["artifact_id"],
        filename=row["file_name"],
        content_type=row["content_type"],
        size_bytes=int(row["size_bytes"]),
    )


def open_file(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    file_id: str,
    version: int | None = None,
) -> Download:
    with session() as storage:
        return _download(_version(storage, scope, base_id, file_id, version))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_file_link(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    file_id: str,
    version: int | None = None,
) -> dict[str, Any]:
    """An address that opens this version once, within some minutes, without signing in."""
    token = secrets.token_urlsafe(32)
    with session() as storage:
        row = _version(storage, scope, base_id, file_id, version)
        storage.insert_file_link(_hash(token), file_id, int(row["version"]), LINK_MINUTES)
    return {
        "file_id": file_id,
        "name": row["name"],
        **_version_view(scope, row),
        "latest_version": int(row["latest_version"]),
        "path": f"/api/knowledge-files/{token}",
        "minutes": LINK_MINUTES,
    }


def short_text(
    plane: Any, session: StorageSession, scope: ScopeContext, base_id: str, link: dict[str, Any]
) -> dict[str, str]:
    """The text of a short text file, for an assistant that cannot open links."""
    name = str(link["file_name"]).lower()
    plain = str(link["content_type"]).startswith("text/") or name.endswith(_TEXT_NAMES)
    if plane is None or not plain or link["size_bytes"] > MAX_INLINE_TEXT:
        return {}
    opened = open_file(session, scope, base_id, link["file_id"], link["version"])
    body = plane.read_artifact_bytes(opened.artifact_id, max_size_bytes=MAX_INLINE_TEXT)
    try:
        return {"text": body.decode("utf-8-sig")} if body else {}
    except UnicodeDecodeError:
        return {}


def open_file_link(session: StorageSession, token: str) -> Download:
    with session() as storage:
        row = storage.use_file_link(_hash(token)) if len(token) <= 200 else None
    if row is None:
        raise _not_found()
    return _download(row)


def set_file_access(
    session: StorageSession, scope: ScopeContext, base_id: str, file_id: str, *, admins_only: bool
) -> dict[str, Any]:
    with session() as storage:
        open_base(storage, scope, base_id, Action.MANAGE)
        row = _latest(storage, scope, base_id, file_id)
        if bool(row["admins_only"]) != admins_only:
            _change_access(storage, scope, base_id, file_id, admins_only=admins_only)
    return {"file_id": file_id, "admins_only": admins_only}


def delete_file(
    session: StorageSession,
    plane: FilePlane | None,
    scope: ScopeContext,
    base_id: str,
    file_id: str,
    *,
    expected_version: int | None = None,
) -> dict[str, Any]:
    """Remove a file with all its versions. Its cards keep the name and say it is gone.
    With ``expected_version`` a version added since the person looked is not lost."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
        latest = _latest(storage, scope, base_id, file_id)
        if expected_version is not None and expected_version != int(latest["latest_version"]):
            raise conflict(
                "Someone added a newer version of this document. Look at it first",
                "knowledge_file_changed",
                version=int(latest["latest_version"]),
            )
        versions = storage.file_versions(base_id, {file_id})
        forget_file(storage, scope, base_id, file_id)
    remove_unneeded(session, plane, [row["artifact_id"] for row in versions])
    return {"file_id": file_id, "status": "deleted"}


def forget_file(storage: KnowledgeStorage, scope: ScopeContext, base_id: str, file_id: str) -> None:
    actor = actor_of(scope)
    # An older backup still knows the file, and the storage may still have it.
    storage.record_erasure(str(scope.account_id), base_id, actor[1], file_id=file_id)
    storage.delete_file(file_id)
    storage.audit(
        account_id=str(scope.account_id),
        command="file.delete",
        actor=actor,
        target={"base_id": base_id, "file_id": file_id},
        payload={},
    )


def remove_unneeded(
    session: StorageSession, plane: FilePlane | None, artifact_ids: Sequence[str]
) -> None:
    """Remove these objects from the storage now. What fails is repeated by the cleanup."""
    for artifact_id in artifact_ids if plane is not None else ():
        try:
            gone = plane.delete_artifact(artifact_id) or plane.artifact_is_absent(artifact_id)
            if not gone:
                continue
            with session() as storage:
                storage.forget_file_object(artifact_id)
        except Exception:  # nosec B112 - the row stays, and the regular cleanup tries again.
            continue


__all__ = [
    "LINK_MINUTES",
    "UNUSED_DAYS",
    "Download",
    "NewFile",
    "add_file",
    "create_file_link",
    "delete_file",
    "file_cards",
    "forget_file",
    "list_files",
    "open_file",
    "open_file_link",
    "remove_unneeded",
    "set_file_access",
    "short_text",
]
