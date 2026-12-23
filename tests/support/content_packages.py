"""Extensions that ship only content, as folders and as archives."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from core.application.extensions.default_icon import DEFAULT_EXTENSION_ICON_PATH

EXTENSION_ID = "acme.field-guide"

SKILL = {
    "skill_id": "guide_writer",
    "display_name": "Guide writer",
    "description": "Writes a guide",
    "instructions": "Write a short guide.",
}


def manifest(version: str = "1.0.0", **changes: Any) -> dict[str, Any]:
    return {
        "manifest_version": 2,
        "extension_id": EXTENSION_ID,
        "kind": "content",
        "version": version,
        "display_name": "Field guide",
        "description": "Guides for the field team.",
        "vendor": {"name": "Acme"},
        "features": ["artifact_bundle"],
        "runtime": {"contract_version": "extension_host_v2"},
        "lifecycle": {"data_schema_version": 1, "data_migrations": []},
        **changes,
    }


def descriptor(
    version: str = "1.0.0", *, artifacts: Mapping[str, Any] | None = None, **changes: Any
) -> dict[str, Any]:
    return {
        "schema_version": "extension_descriptor_v1",
        "extension_id": EXTENSION_ID,
        "release_version": version,
        "extension_type": "artifact_bundle",
        "identity": {"display_name": "Field guide", "description": "Guides for the field team."},
        "vendor": {"vendor_name": "Acme"},
        "distribution": {"channel": "private_byo", "execution_modes": ["local"]},
        "runtime": {
            "contract_version": "extension_host_v2",
            "compatibility": {"platform_min": "1.14.0"},
        },
        "artifacts": dict(
            artifacts or {"skills": [{"skill_id": "guide_writer", "ref": "skills/writer.yaml"}]}
        ),
        **changes,
    }


def package_files(
    version: str = "1.0.0",
    *,
    manifest_changes: Mapping[str, Any] | None = None,
    artifacts: Mapping[str, Any] | None = None,
    descriptor_changes: Mapping[str, Any] | None = None,
    files: Mapping[str, str | bytes] | None = None,
) -> dict[str, bytes]:
    """Every file of the package by its path. ``files`` are added to the usual ones."""
    texts: dict[str, str | bytes] = {
        "extension.yaml": yaml.safe_dump(manifest(version, **(manifest_changes or {}))),
        "extension-descriptor.yaml": yaml.safe_dump(
            descriptor(version, artifacts=artifacts, **(descriptor_changes or {}))
        ),
        "icon.png": DEFAULT_EXTENSION_ICON_PATH.read_bytes(),
        **({} if artifacts else {"skills/writer.yaml": yaml.safe_dump(SKILL)}),
        **(files or {}),
    }
    return {
        path: text if isinstance(text, bytes) else text.encode() for path, text in texts.items()
    }


def write_package(root: Path, files: Mapping[str, bytes]) -> Path:
    folder = root / "acme_field_guide"
    for path, content in files.items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return folder


def archive(files: Mapping[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as opened:
        for path, content in files.items():
            opened.writestr(f"acme_field_guide/{path}", content)
    return out.getvalue()
