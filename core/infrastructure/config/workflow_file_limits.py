"""Operator-owned size limits for workflow input and output files."""

from __future__ import annotations

from core.infrastructure.config.env_registry import registry_default_value
from core.infrastructure.config.runtime_env import runtime_env as _runtime_env

_MIB = 1024 * 1024


def _bounded_bytes(name: str, *, fallback: int, minimum: int, maximum: int) -> int:
    try:
        default = int(registry_default_value(name))
    except (KeyError, TypeError, ValueError):
        default = fallback
    try:
        value = int(_runtime_env.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def base64_file_max_bytes() -> int:
    """Largest file the "Save file from base64" step writes; a step may set less."""
    return _bounded_bytes(
        "FS_BASE64_FILE_MAX_BYTES", fallback=50 * _MIB, minimum=1024, maximum=1024 * _MIB
    )


def workflow_upload_max_bytes() -> int:
    """Maximum decoded size of one uploaded workflow input file."""
    return _bounded_bytes(
        "FS_WORKFLOW_UPLOAD_MAX_BYTES", fallback=50 * _MIB, minimum=1, maximum=100 * _MIB
    )


def file_preview_max_bytes() -> int:
    """Largest file the browser previews: image, PDF, text, spreadsheet or Word document."""
    return _bounded_bytes(
        "FS_FILE_PREVIEW_MAX_BYTES", fallback=20 * _MIB, minimum=1024, maximum=256 * _MIB
    )


def _bounded_count(name: str, *, fallback: int, maximum: int) -> int:
    try:
        default = int(registry_default_value(name))
    except (KeyError, TypeError, ValueError):
        default = fallback
    try:
        value = int(_runtime_env.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(0, min(maximum, value))


def workflow_upload_total_bytes(max_files: int, max_file_bytes: int) -> int:
    """Bound the combined file payload in one upload request."""
    return min(max_file_bytes * max_files, 1024 * _MIB)


def workflow_run_upload_limits(*, transport_max_files: int = 0) -> dict[str, int]:
    """The limits enforced by a run request and displayed to browser users."""
    max_file_bytes = workflow_upload_max_bytes()
    max_files = _bounded_count("FS_ATTACHMENT_MAX_FILES", fallback=10, maximum=1000)
    if transport_max_files:
        max_files = min(max_files or transport_max_files, transport_max_files)
    # API/MCP launches buffer the entire JSON request. Keep their combined
    # decoded budget at the configured per-file limit.
    max_total_bytes = (
        max_file_bytes
        if transport_max_files
        else workflow_upload_total_bytes(max_files, max_file_bytes)
    )
    return {
        "max_file_bytes": max_file_bytes,
        "max_total_bytes": max_total_bytes,
        "max_files": max_files,
    }


__all__ = [
    "base64_file_max_bytes",
    "file_preview_max_bytes",
    "workflow_run_upload_limits",
    "workflow_upload_max_bytes",
    "workflow_upload_total_bytes",
]
