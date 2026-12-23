"""Files of prepared cards and originals that arrive for a knowledge base (ADR 0086 §6).
The rules live in core.application.knowledge_base.uploads and imports."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from core.application.knowledge_base import imports, uploads
from core.application.management import ServiceError
from core.application.management.errors import ServiceValidationError


class UploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: uploads.Purpose
    draft_id: str = Field(default="", max_length=200)
    #: Needed with a draft: the version of it that the file was prepared for.
    expected_revision: int | None = None
    filename: str = Field(default="", max_length=1000)
    file_id: str = Field(default="", max_length=200)
    separate: bool = False
    admins_only: bool = False
    document_date: str = Field(default="", max_length=20)

    def upload(self) -> uploads.Upload:
        values = self.model_dump()
        return uploads.Upload(**{name: values[name] for name in UploadRequest.model_fields})


class RemoteFileRequest(UploadRequest):
    url: str = Field(max_length=8000)


class LeaveOutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lines: list[int] = Field(max_length=10_000)
    expected_revision: int


async def _bounded(request: Request, limit: int) -> bytes:
    """The body, read no further than one part past the limit."""
    parts, size = [], 0
    async for part in request.stream():
        size += len(part)
        if size > limit:
            message = f"The file is larger than {limit // (1024 * 1024)} MB"
            raise ServiceValidationError(
                message, payload={"error": message, "code": "knowledge_file_too_large"}
            )
        parts.append(part)
    return b"".join(parts)


def register_knowledge_upload_routes(
    router: APIRouter,
    *,
    base: str,
    session: Any,
    plane: Any,
    answer: Callable[..., Any],
    service_error_response: Callable[..., JSONResponse],
    api_error_response: Callable[..., JSONResponse],
) -> None:
    @router.post(base + "/batches")
    async def load_cards(
        request: Request,
        base_id: str,
        file: Annotated[UploadFile, File(...)],
        draft_id: Annotated[str, Form(max_length=200)] = "",
        expected_revision: Annotated[int | None, Form()] = None,
    ):
        """A person drops a file of prepared cards into the page of the base."""
        body = await file.read(imports.MAX_FILE_BYTES + 1)
        upload = uploads.Upload(
            uploads.Purpose.CARDS, draft_id=draft_id, expected_revision=expected_revision
        )
        return await answer(
            request,
            lambda opened, scope: uploads.receive(opened, scope, plane, base_id, upload, body),
        )

    @router.post(base + "/drafts/{draft_id}/leave-out")
    async def leave_out(request: Request, base_id: str, draft_id: str, body: LeaveOutRequest):
        return await answer(
            request,
            imports.leave_out_lines,
            base_id,
            draft_id,
            body.lines,
            expected_revision=body.expected_revision,
        )

    @router.post(base + "/upload-links")
    async def create_link(request: Request, base_id: str, body: UploadRequest):
        return await answer(request, uploads.create_link, base_id, body.upload())

    @router.post(base + "/received-files")
    async def receive_remote(request: Request, base_id: str, body: RemoteFileRequest):
        return await answer(
            request,
            lambda opened, scope: uploads.receive_remote(
                opened, scope, plane, base_id, body.upload(), body.url
            ),
        )

    async def _receive(request: Request, token: str) -> Response:
        try:
            link = await asyncio.to_thread(uploads.open_link, session, token)
            body = await _bounded(request, uploads.max_bytes(link.upload.purpose))
            result = await asyncio.to_thread(
                uploads.receive, session, link.scope, plane, link.base_id, link.upload, body
            )
            return JSONResponse(jsonable_encoder(result))
        except ServiceError as exc:
            return service_error_response(exc)
        except Exception as exc:
            return api_error_response(exc)

    @router.put(uploads.PATH + "{token}")
    async def receive_file(request: Request, token: str):
        """The address an assistant asked for. It has no session: the token is the
        permission, for one file and one base."""
        response = await _receive(request, token)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response


__all__ = ["register_knowledge_upload_routes"]
