"""Inline file limits and the content block accepted by LLM provider extensions."""

from __future__ import annotations

import base64
import binascii
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

MAX_NATIVE_FILE_BYTES = 5 * 1024 * 1024
MAX_NATIVE_TOTAL_BYTES = 10 * 1024 * 1024
_MIME_TOKEN = r"[a-z0-9!#$%&'*+.^_`|~-]+"
_MIME_TYPE = re.compile(f"{_MIME_TOKEN}/{_MIME_TOKEN}")
_FILE_KEYS = {"type", "filename", "mime_type", "base64"}


class FileInputError(ValueError):
    """Safe file preparation failure suitable for provider diagnostics."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.retryable = False


def valid_filename(value: Any) -> bool:
    return (
        isinstance(value, str)
        and value not in {"", ".", ".."}
        and "/" not in value
        and "\\" not in value
        and all(char.isprintable() for char in value)
    )


def valid_mime_type(value: Any) -> bool:
    return isinstance(value, str) and _MIME_TYPE.fullmatch(value) is not None


def native_size_total(size: Any, previous: int) -> int:
    if type(size) is not int or not 0 <= size <= MAX_NATIVE_FILE_BYTES:
        raise FileInputError("file_input_too_large", "File exceeds the native input size limit")
    total = previous + size
    if total > MAX_NATIVE_TOTAL_BYTES:
        raise FileInputError(
            "file_input_too_large", "Files exceed the total native input size limit"
        )
    return total


def extension_file_blocks(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Find the negotiated wire blocks in an extension chat action."""
    return [
        block
        for message in payload.get("messages", ())
        if isinstance(message, dict) and isinstance(message.get("content"), list)
        for block in message["content"]
        if isinstance(block, dict) and block.get("type") == "file"
    ]


def validate_extension_file_blocks(blocks: list[dict[str, Any]]) -> None:
    """Check all sizes before decoding any directly supplied content block."""
    total = 0
    for block in blocks:
        data = block.get("base64")
        if (
            block.keys() != _FILE_KEYS
            or not valid_filename(block.get("filename"))
            or not valid_mime_type(block.get("mime_type"))
            or not isinstance(data, str)
            or len(data) % 4 != 0
        ):
            raise FileInputError("file_input_invalid", "Invalid file content block")
        padding = 2 if data.endswith("==") else int(data.endswith("="))
        total = native_size_total(len(data) // 4 * 3 - padding, total)
    for block in blocks:
        try:
            raw = base64.b64decode(block["base64"], validate=True)
        except (binascii.Error, ValueError):
            raise FileInputError("file_input_invalid", "Invalid file encoding") from None
        if base64.b64encode(raw).decode("ascii") != block["base64"]:
            raise FileInputError("file_input_invalid", "Invalid file encoding")


_file_call: ContextVar[bool] = ContextVar("file_provider_call", default=False)


def _allow_sdk_request_log(_record: logging.LogRecord) -> bool:
    return not _file_call.get()


@contextmanager
def file_provider_call_scope(
    messages: list[Any] | None = None, *, authorized_files: bool = False
) -> Iterator[bool]:
    """Mark file-bearing calls, including any nested SDK callbacks before invoke returns."""
    carries_files = (
        _file_call.get()
        or authorized_files
        or any(
            isinstance(getattr(message, "content", None), list)
            and any(
                isinstance(block, dict) and block.get("type") not in (None, "text")
                for block in message.content
            )
            for message in messages or ()
        )
    )
    if carries_files and not _file_call.get():
        # These SDK source loggers include the full request options and error
        # bodies in DEBUG records. Filter at the source for every handler.
        for name in ("openai._base_client", "anthropic._base_client"):
            logging.getLogger(name).addFilter(_allow_sdk_request_log)
    token = _file_call.set(carries_files)
    try:
        yield carries_files
    finally:
        _file_call.reset(token)


def file_provider_call_active() -> bool:
    return _file_call.get()


class FileProviderError(RuntimeError):
    """Provider diagnostics for an attachment call, without its request or response body."""

    def __init__(self, code: str, status: int | None) -> None:
        super().__init__(f"{code}: attachment request failed")
        self.code = code
        self.status_code = status
        self.retryable = code in {"timeout", "rate_limited"} or (
            status is not None and status >= 500
        )


def safe_file_provider_error(error: Exception) -> FileProviderError:
    from core.application.settings.llm_capability_verifier import normalize_verification_error

    status = getattr(error, "status_code", None)
    if status is None:
        status = getattr(getattr(error, "response", None), "status_code", None)
    if status is None:
        # google.genai exposes the HTTP status as APIError.code.
        status = getattr(error, "code", None)
    if type(status) is not int or not 100 <= status <= 599:
        status = None
    if status == 415:
        category = "file_input_unsupported"
    elif status in {401, 403}:
        category = "authentication_error"
    elif status in {408, 504}:
        category = "timeout"
    elif status == 429:
        category = "rate_limited"
    else:
        category = normalize_verification_error(error)
    return FileProviderError(category, status)
