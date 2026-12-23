"""The original files of a knowledge base (ADR 0086). The rules live in
core.application.knowledge_base.files."""

from __future__ import annotations

import asyncio
import base64
import binascii
from collections.abc import Callable
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from core.application.knowledge_base import files
from core.application.management import ServiceError
from core.application.management.errors import ServiceValidationError
from core.entrypoints.api.artifact_responses import (
    artifact_download_response,
    artifact_preview_response,
)
from core.infrastructure.config.workflow_file_limits import workflow_upload_max_bytes
from core.infrastructure.runtime_env import runtime_env

_NAME = Field(max_length=1000)


class EncodedFileRequest(BaseModel):
    """A file inside JSON, as an assistant sends it."""

    model_config = ConfigDict(extra="forbid")

    filename: str = _NAME
    mime_type: str = Field(default="", max_length=200)
    content_base64: str
    file_id: str = Field(default="", max_length=200)
    separate: bool = False
    admins_only: bool = False
    document_date: str = Field(default="", max_length=20)


class FileAccessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    admins_only: bool


class FileLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int | None = None


def _decoded(text: str) -> bytes:
    # Four characters carry three bytes; one more than the limit is refused as too large.
    most = (workflow_upload_max_bytes() // 3 + 2) * 4
    try:
        return base64.b64decode(text[:most], validate=True)
    except (binascii.Error, ValueError):
        message = "content_base64 is not valid base64"
        raise ServiceValidationError(
            message, payload={"error": message, "code": "knowledge_file_encoding_invalid"}
        ) from None


def _on_this_server() -> bool:
    """Whether the files are in the bundled storage, whose copies nobody else makes."""
    backend = str(runtime_env.get("ARTIFACT_STORAGE_BACKEND") or "local_fs").strip().lower()
    host = urlsplit(str(runtime_env.get("ARTIFACT_S3_ENDPOINT_URL") or "")).hostname or ""
    return backend != "s3" or host.split(".")[0] == "seaweedfs"


def register_knowledge_file_routes(
    router: APIRouter,
    *,
    root: str,
    session: Any,
    plane: Any,
    answer: Callable[..., Any],
    request_scope: Callable[..., Any],
    service_error_response: Callable[..., JSONResponse],
    api_error_response: Callable[..., JSONResponse],
) -> None:
    one = root + "/{file_id}"

    @router.get(root)
    async def list_files(request: Request, base_id: str):
        def listed(opened, scope):
            view = files.list_files(opened, scope, base_id)
            # Whoever looks after the base also looks after copies of its files.
            return {**view, "own_copies": _on_this_server()} if "size_bytes" in view else view

        return await answer(request, listed)

    @router.post(root)
    async def upload_file(
        request: Request,
        base_id: str,
        file: Annotated[UploadFile, File(...)],
        file_id: Annotated[str, Form(max_length=200)] = "",
        separate: Annotated[bool, Form()] = False,
        admins_only: Annotated[bool, Form()] = False,
        document_date: Annotated[str, Form(max_length=20)] = "",
    ):
        # One byte past the limit is enough to refuse it without reading the rest.
        body = await file.read(workflow_upload_max_bytes() + 1)
        new = files.NewFile(
            name=str(file.filename or ""),
            content_type=str(file.content_type or ""),
            body=body,
            file_id=file_id,
            separate=separate,
            admins_only=admins_only,
            document_date=document_date,
        )
        return await answer(
            request, lambda opened, scope: files.add_file(opened, plane, scope, base_id, new)
        )

    @router.post(root + "/encoded")
    async def upload_encoded_file(request: Request, base_id: str, body: EncodedFileRequest):
        def add(opened, scope):
            new = files.NewFile(
                name=body.filename,
                content_type=body.mime_type,
                body=_decoded(body.content_base64),
                file_id=body.file_id,
                separate=body.separate,
                admins_only=body.admins_only,
                document_date=body.document_date,
            )
            return files.add_file(opened, plane, scope, base_id, new)

        return await answer(request, add)

    @router.patch(one)
    async def change_access(request: Request, base_id: str, file_id: str, body: FileAccessRequest):
        return await answer(
            request, files.set_file_access, base_id, file_id, admins_only=body.admins_only
        )

    @router.delete(one)
    async def delete_file(request: Request, base_id: str, file_id: str, version: int):
        """``version`` is the latest one the person saw."""
        return await answer(
            request,
            lambda opened, scope: files.delete_file(
                opened, plane, scope, base_id, file_id, expected_version=version
            ),
        )

    @router.get(one + "/cards")
    async def cards_of_file(request: Request, base_id: str, file_id: str):
        return await answer(request, files.file_cards, base_id, file_id)

    @router.post(one + "/link")
    async def link_to_file(request: Request, base_id: str, file_id: str, body: FileLinkRequest):
        def link(opened, scope):
            made = files.create_file_link(opened, scope, base_id, file_id, body.version)
            return {**made, **files.short_text(plane, opened, scope, base_id, made)}

        return await answer(request, link)

    async def serve(find: Callable[[], files.Download], *, preview: bool) -> Response:
        try:
            download = await asyncio.to_thread(find)
            if preview:
                return await artifact_preview_response(download)
            return await asyncio.to_thread(artifact_download_response, download)
        except ServiceError as exc:
            return service_error_response(exc)
        except Exception as exc:
            return api_error_response(exc)

    @router.get(one + "/versions/{version}")
    async def download_file(request: Request, base_id: str, file_id: str, version: int):
        scope = request_scope(request)
        return await serve(
            lambda: files.open_file(session, scope, base_id, file_id, version), preview=False
        )

    @router.get(one + "/versions/{version}/preview")
    async def preview_file(request: Request, base_id: str, file_id: str, version: int):
        scope = request_scope(request)
        return await serve(
            lambda: files.open_file(session, scope, base_id, file_id, version), preview=True
        )

    @router.get("/api/knowledge-files/{token}")
    async def open_link(token: str):
        """A link an assistant gave. It has no session: the token is the permission."""
        response = await serve(lambda: files.open_file_link(session, token), preview=False)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response


__all__ = ["register_knowledge_file_routes"]
