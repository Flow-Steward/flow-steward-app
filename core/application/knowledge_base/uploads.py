"""The one receiver of files from outside the page (ADR 0086 §6).

A file of prepared cards becomes a draft, and an original is stored for the cards made from
it. An assistant with a terminal sends either to a one-time address it asked for; ChatGPT
passes the address its own file has; a person drops the file into the page of the base.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit
from urllib.request import Request

from core.application.extensions import url_safety
from core.application.knowledge_base import files, imports
from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import actor_of, open_base
from core.application.knowledge_base.drafts import (
    require_open,
    require_seen_revision,
    visible_draft,
)
from core.application.knowledge_base.models import FieldError, validation_failed
from core.application.knowledge_base.storage import KnowledgeStorage, StorageSession
from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext

LINK_MINUTES = 10
PATH = "/api/knowledge-uploads/"
#: Where ChatGPT keeps the files of a conversation. No other address is ever opened.
_REMOTE_HOST = ".oaiusercontent.com"
_REMOTE_SECONDS = 60
_PURPOSE = "the file of the conversation"


class Purpose(StrEnum):
    CARDS = "cards"
    ORIGINAL = "original"


@dataclass(frozen=True, slots=True)
class Upload:
    """What a file is for, as whoever sends it said."""

    purpose: Purpose
    #: Cards: the draft the file continues.
    draft_id: str = ""
    #: And the version of it that the file was prepared for.
    expected_revision: int | None = None
    #: An original: what `files.NewFile` says about it.
    filename: str = ""
    file_id: str = ""
    separate: bool = False
    admins_only: bool = False
    document_date: str = ""


def _invalid(path: str, code: str, message: str) -> Exception:
    return validation_failed([FieldError(path, code, message)], code="knowledge_upload_invalid")


def max_bytes(purpose: Purpose) -> int:
    from core.infrastructure.config.workflow_file_limits import workflow_upload_max_bytes

    return imports.MAX_FILE_BYTES if purpose is Purpose.CARDS else workflow_upload_max_bytes()


def _check(storage: KnowledgeStorage, scope: ScopeContext, base_id: str, upload: Upload) -> None:
    """Refuse at once what would be refused after the file was sent."""
    open_base(storage, scope, base_id, Action.WRITE_DRAFT)
    if upload.purpose is Purpose.CARDS and upload.draft_id:
        draft = visible_draft(storage, scope, base_id, upload.draft_id)
        require_seen_revision(upload.expected_revision)
        require_open(draft, upload.expected_revision)
    if upload.purpose is Purpose.ORIGINAL and not upload.filename:
        raise _invalid("filename", "required", "Name the original, with its extension")


def receive(
    session: StorageSession,
    scope: ScopeContext,
    plane: files.FilePlane | None,
    base_id: str,
    upload: Upload,
    body: bytes,
) -> dict[str, Any]:
    if upload.purpose is Purpose.CARDS:
        return imports.prepare_batch(
            session,
            scope,
            base_id,
            imports.read_file(body),
            draft_id=upload.draft_id or None,
            expected_revision=upload.expected_revision,
        )
    new = files.NewFile(
        name=upload.filename,
        content_type="",
        body=body,
        file_id=upload.file_id,
        separate=upload.separate,
        admins_only=upload.admins_only,
        document_date=upload.document_date,
    )
    return files.add_file(session, plane, scope, base_id, new)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_link(
    session: StorageSession, scope: ScopeContext, base_id: str, upload: Upload
) -> dict[str, Any]:
    """An address that takes one file, within some minutes, without signing in. It can do
    only what whoever asked for it can do with this file, and publishes nothing."""
    token = secrets.token_urlsafe(32)
    with session() as storage:
        _check(storage, scope, base_id, upload)
        name = actor_of(scope)[1]
        people = storage.account_users(str(scope.account_id))
        user = next(
            (person for person in people if name in (person["username"], person["id"])), None
        )
        if user is None:
            raise _invalid("user", "not_found", "Only a person can ask for an upload link")
        values = {
            "base_id": base_id,
            "user_id": user["id"],
            "purpose": upload.purpose.value,
            "caller": scope.model_dump(mode="json"),
            "options": asdict(upload),
        }
        storage.insert_upload_link(_hash(token), values, LINK_MINUTES)
    return {
        "path": f"{PATH}{token}",
        "minutes": LINK_MINUTES,
        "max_mb": max_bytes(upload.purpose) // (1024 * 1024),
    }


@dataclass(frozen=True, slots=True)
class OpenedLink:
    scope: ScopeContext
    base_id: str
    upload: Upload


def open_link(session: StorageSession, token: str) -> OpenedLink:
    """What the address was asked for. It is used up by this, whatever is sent."""
    with session() as storage:
        row = storage.use_upload_link(_hash(token)) if len(token) <= 200 else None
    if row is None:
        message = "This upload link was used already or has expired. Ask for a new one"
        raise ServiceNotFoundError(
            message, payload={"error": message, "code": "knowledge_upload_link_gone"}
        )
    options: Mapping[str, Any] = row["options_jsonb"]
    upload = Upload(**{**options, "purpose": Purpose(row["purpose"])})
    return OpenedLink(ScopeContext(**row["caller_jsonb"]), str(row["base_id"]), upload)


def fetch_remote(url: str, limit: int) -> bytes:
    """A file of a ChatGPT conversation, from the address ChatGPT gave with it."""
    try:
        parts = urlsplit(url.strip())
        host = str(parts.hostname or "").lower()
        if parts.scheme != "https" or not host.endswith(_REMOTE_HOST) or parts.port:
            raise _invalid("file", "not_allowed", "Only a file of a ChatGPT conversation is taken")
        request = Request(url.strip(), headers={"User-Agent": "FlowSteward"})
        with url_safety.open_pinned_url(
            request, timeout_seconds=_REMOTE_SECONDS, purpose=_PURPOSE
        ) as response:
            body = response.read(limit + 1)
    except (OSError, ValueError) as exc:
        message = "ChatGPT's file could not be read. Attach it again, or use the page of the base"
        raise _invalid("file", "unreachable", message) from exc
    if len(body) > limit:
        raise _invalid("file", "too_large", f"The file is larger than {limit // (1024 * 1024)} MB")
    return body


def receive_remote(
    session: StorageSession,
    scope: ScopeContext,
    plane: files.FilePlane | None,
    base_id: str,
    upload: Upload,
    url: str,
) -> dict[str, Any]:
    with session() as storage:
        _check(storage, scope, base_id, upload)
    return receive(
        session, scope, plane, base_id, upload, fetch_remote(url, max_bytes(upload.purpose))
    )


__all__ = [
    "PATH",
    "OpenedLink",
    "Purpose",
    "Upload",
    "create_link",
    "fetch_remote",
    "max_bytes",
    "open_link",
    "receive",
    "receive_remote",
]
