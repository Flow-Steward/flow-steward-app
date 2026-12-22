"""How a stored file reaches the browser: as a download, or as a preview the page shows.

Whoever calls this has already authorized the file. Shared by the files of runs and the
originals of a knowledge base.
"""

from __future__ import annotations

import asyncio
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse

from core.application.management import ServiceUnavailableError
from core.entrypoints.api import dependencies as api_dependencies
from core.infrastructure.config.workflow_file_limits import file_preview_max_bytes


def _artifact_download_headers(download: Any, size_bytes: int) -> dict[str, str]:
    """Attachment headers for a streamed artifact, from validated metadata only.

    The filename is percent-encoded into the RFC 5987 form with an empty safe
    set, so a name carrying quotes, newlines, non-ASCII or path separators
    cannot break out of the header or suggest a directory to the browser —
    ``quote`` leaves ``/`` alone by default, which would let ``a/b.csv`` or
    ``../b.csv`` through intact.

    ``size_bytes`` is the length of the body about to be streamed, not the
    length the metadata row remembers: declaring the second would promise a
    client bytes this response is not going to send.
    """
    encoded_filename = quote(download.filename, safe="")
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'",
    }
    if size_bytes > 0:
        headers["Content-Length"] = str(size_bytes)
    return headers


#: Types a browser renders inline without running anything. SVG is left out:
#: it is a document that can carry script.
_INLINE_PREVIEW_TYPES = frozenset(
    {"image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf"}
)
_JSON_MEDIA_TYPE = "application/json"
# Text a run view reads as plain characters. Served as text/plain whatever the
# declared type, so neither Markdown nor JSON is ever interpreted by the browser.
_TEXT_PREVIEW_TYPES = frozenset({"text/plain", "text/markdown", _JSON_MEDIA_TYPE})
_TEXT_PREVIEW_EXTENSIONS = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".json": _JSON_MEDIA_TYPE,
}
_XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_XLS_MEDIA_TYPE = "application/vnd.ms-excel"
_CSV_MEDIA_TYPE = "text/csv"
_DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
#: Spreadsheets and Word documents the browser previews itself (ADR 0080). They
#: are read by the page as bytes, never rendered by the browser: served as an
#: opaque attachment in a sandbox, whatever their declared type.
_DOCUMENT_PREVIEW_TYPES = frozenset(
    {_XLSX_MEDIA_TYPE, _XLS_MEDIA_TYPE, _CSV_MEDIA_TYPE, "application/csv", _DOCX_MEDIA_TYPE}
)
#: A file without a declared type is previewed by its extension, as the run view
#: chooses its preview: the text types, PDF and the documents above.
_PREVIEW_EXTENSIONS = {
    **_TEXT_PREVIEW_EXTENSIONS,
    ".pdf": "application/pdf",
    ".xlsx": _XLSX_MEDIA_TYPE,
    ".xls": _XLS_MEDIA_TYPE,
    ".csv": _CSV_MEDIA_TYPE,
    ".docx": _DOCX_MEDIA_TYPE,
}
_PREVIEW_TOO_LARGE = "The file is too large to preview"


def _preview_media_type(declared: str, filename: str) -> str:
    """The type a preview is chosen by: the declared one, or the extension when none is.

    A declared type always wins, so a file recorded as, say, application/zip is not
    previewed as text because its name ends in .txt.
    """
    media_type = declared.split(";", 1)[0].strip().lower()
    if media_type:
        return media_type
    return _PREVIEW_EXTENSIONS.get(PurePosixPath(filename).suffix.lower(), "")


def _text_preview_response(body: bytes, filename: str) -> Response:
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return JSONResponse(
            {"error": "The file is not UTF-8 text and cannot be previewed; download it instead"},
            status_code=422,
        )
    return Response(
        content=text.encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(filename, safe='')}",
            "Cache-Control": "private, max-age=300",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _document_preview_response(body: bytes, filename: str) -> Response:
    """A spreadsheet or Word document as bytes for the page's own previewer.

    Never something the browser opens itself: an opaque attachment type, a
    sandbox with no sources, and no sniffing.
    """
    return Response(
        content=body,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}",
            "Cache-Control": "private, max-age=300",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "X-Content-Type-Options": "nosniff",
        },
    )


def artifact_download_response(download: Any) -> Response:
    """Redirect to the storage, or stream the file when the storage has no browser URL."""
    signed_url = api_dependencies.artifact_presigned_url(
        download.artifact_id,
        method="GET",
        ttl_seconds=600,
        filename=download.filename,
    )
    if signed_url:
        return RedirectResponse(url=signed_url, status_code=307)
    local_stream = api_dependencies.artifact_local_stream(download.artifact_id)
    if local_stream is None:
        raise ServiceUnavailableError("Artifact download is not available")
    chunks, size_bytes = local_stream
    return StreamingResponse(
        chunks,
        media_type=download.content_type,
        headers=_artifact_download_headers(download, size_bytes),
    )


async def artifact_preview_response(download: Any) -> Response:
    """The file as the page shows it: image, PDF, text or document, within a size bound."""
    preview_type = getattr(download, "preview_content_type", None)
    content_type = _preview_media_type(
        str(download.content_type if preview_type is None else preview_type),
        download.filename,
    )
    if content_type not in (_INLINE_PREVIEW_TYPES | _TEXT_PREVIEW_TYPES | _DOCUMENT_PREVIEW_TYPES):
        return JSONResponse({"error": "This file type has no preview"}, status_code=415)
    preview_limit = file_preview_max_bytes()
    if download.size_bytes > preview_limit:
        return JSONResponse({"error": _PREVIEW_TOO_LARGE}, status_code=413)
    try:
        body = await asyncio.to_thread(
            api_dependencies.artifact_read_bytes,
            download.artifact_id,
            max_size_bytes=preview_limit,
        )
    except ValueError:
        return JSONResponse({"error": _PREVIEW_TOO_LARGE}, status_code=413)
    if body is None:
        raise ServiceUnavailableError("Artifact preview is not available")
    if content_type in _TEXT_PREVIEW_TYPES:
        return _text_preview_response(body, download.filename)
    if content_type in _DOCUMENT_PREVIEW_TYPES:
        return _document_preview_response(body, download.filename)
    encoded_filename = quote(download.filename, safe="")
    headers = {
        "Content-Disposition": f"inline; filename*=UTF-8''{encoded_filename}",
        "Cache-Control": "private, max-age=300",
    }
    if content_type.startswith("image/"):
        # An image opened on its own gets no script and no origin. A PDF
        # keeps the app's policy: Chrome will not render one in a sandbox.
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'; img-src 'self'"
    return Response(content=body, media_type=content_type, headers=headers)


__all__ = ["artifact_download_response", "artifact_preview_response"]
