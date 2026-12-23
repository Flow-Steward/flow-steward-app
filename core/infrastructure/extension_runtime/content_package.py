"""An extension that ships only content: files the platform reads, and nothing it runs.

``kind: content`` is an author's own statement, never a guess from a missing entrypoint,
so forgetting the entrypoint of an ordinary extension stays an error. In exchange for the
checks that make no sense without a program (entrypoint, health, pages), the package may
hold nothing that could run, ask for a right or connect anywhere: every manifest field is
refused except those that describe the package, and so is every file that is not plain
content. All other checks of an extension apply unchanged.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

CONTENT_KIND = "content"
CONTENT_FEATURES = ("artifact_bundle",)
#: What a content package may ship. Tools, datasets, saved queries and nested extensions
#: are answered by a program of the extension, which this package does not have.
CONTENT_ARTIFACT_SECTIONS = frozenset(
    {
        "agents",
        "data_contracts",
        "guardrails",
        "knowledge_bases",
        "knowledge_templates",
        "skills",
        "workflows",
    }
)
_DESCRIBING_FIELDS = frozenset(
    {
        "author",
        "dependencies",
        "description",
        "display_name",
        "extension_id",
        "features",
        "issues_url",
        "kind",
        "lifecycle",
        "listing",
        "manifest_version",
        "release_stage",
        "runtime",
        "screenshots",
        "support_url",
        "upgrade_notes",
        "vendor",
        "vendor_name",
        "version",
        "website_url",
    }
)
#: Which release of the platform the content was written for. Nothing else of a runtime.
_RUNTIME_FIELDS = frozenset({"compatibility", "contract_version"})
_CONTENT_SUFFIXES = frozenset(
    {".csv", ".jpeg", ".jpg", ".json", ".md", ".png", ".txt", ".webp", ".yaml", ".yml"}
)
_CONTENT_NAMES = frozenset({"LICENSE", "NOTICE", "SHA256SUMS", ".gitignore", ".gitattributes"})
#: A working copy of the author has these; no file in them is part of the package.
_NOT_PACKAGED = frozenset({".git", ".github"})
MAX_NAMED_FILES = 5


def is_content_package(manifest: Mapping[str, Any] | None) -> bool:
    return str((manifest or {}).get("kind") or "").strip().lower() == CONTENT_KIND


def _issue(code: str, message: str, file_path: str, field_path: str, hint: str = "") -> dict:
    issue = {
        "severity": "error",
        "code": code,
        "message": message,
        "file_path": file_path,
        "field_path": field_path,
    }
    return {**issue, "hint": hint} if hint else issue


def _other_files(root: Path) -> list[str]:
    """Files that are not content, and links: they may lead out of the package."""
    found = []
    for directory, names, files in os.walk(root):
        folder = Path(directory)
        linked = [name for name in names if (folder / name).is_symlink()]
        names[:] = sorted(name for name in names if name not in _NOT_PACKAGED)
        for name in sorted([*files, *linked]):
            path = folder / name
            plain = name in _CONTENT_NAMES or path.suffix.lower() in _CONTENT_SUFFIXES
            if path.is_symlink() or not plain:
                found.append(path.relative_to(root).as_posix())
    return found


def content_package_issues(
    manifest: Mapping[str, Any], bundle_root: str | Path, manifest_path: str | Path
) -> list[dict]:
    """Why a package that says it is only content is not."""
    where = str(manifest_path)
    issues = [
        _issue(
            "content_package_field",
            f"A content package runs nothing and asks for no rights, so it has no '{name}'",
            where,
            name,
            "Remove the field, or use another kind for an extension with a program.",
        )
        for name in sorted(set(manifest) - _DESCRIBING_FIELDS)
    ]
    runtime = manifest.get("runtime")
    if isinstance(runtime, Mapping) and set(runtime) - _RUNTIME_FIELDS:
        message = "A content package names only the platform release it was written for"
        issues.append(_issue("content_package_runtime", message, where, "runtime"))
    features = manifest.get("features")
    if not isinstance(features, list) or tuple(features) != CONTENT_FEATURES:
        message = "The only feature of a content package is 'artifact_bundle'"
        issues.append(_issue("content_package_features", message, where, "features"))
    lifecycle = manifest.get("lifecycle")
    if isinstance(lifecycle, Mapping) and (
        lifecycle.get("data_schema_version", 1) != 1
        or lifecycle.get("data_migrations")
        or lifecycle.get("project_state_schemas")
    ):
        message = "A content package keeps no data of its own, so it has nothing to migrate"
        issues.append(_issue("content_package_lifecycle", message, where, "lifecycle"))
    others = _other_files(Path(bundle_root))
    if others:
        named = ", ".join(others[:MAX_NAMED_FILES])
        rest = f" and {len(others) - MAX_NAMED_FILES} more" if len(others) > MAX_NAMED_FILES else ""
        issues.append(
            _issue(
                "content_package_file",
                f"A content package holds only text, tables and pictures, and here are {named}{rest}",
                where,
                "",
                f"Allowed files: {', '.join(sorted(_CONTENT_SUFFIXES))}.",
            )
        )
    return issues


def _descriptor_error(path: str, code: str, message: str) -> dict[str, Any]:
    return {"path": path, "code": code, "message": message}


def content_descriptor_errors(descriptor: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What the descriptor of a content package may not say: artifacts that need a program,
    a program elsewhere, or packages to install."""
    artifacts = descriptor.get("artifacts")
    sections = artifacts if isinstance(artifacts, Mapping) else {}
    errors = [
        _descriptor_error(
            f"artifacts.{name}",
            "content_package_artifact",
            f"A content package cannot ship {name}: they need a program to answer them",
        )
        for name, entries in sections.items()
        if entries and name not in CONTENT_ARTIFACT_SECTIONS
    ]
    runtime = descriptor.get("runtime")
    runtime = runtime if isinstance(runtime, Mapping) else {}
    distribution = descriptor.get("distribution")
    distribution = distribution if isinstance(distribution, Mapping) else {}
    runs = {
        "runtime.remote": runtime.get("remote"),
        "runtime.extension_contract_v2": runtime.get("extension_contract_v2"),
        "extension_contract_v2": descriptor.get("extension_contract_v2"),
        "python_requirements": descriptor.get("python_requirements"),
        "distribution.execution_modes": distribution.get("execution_modes")
        not in (None, ["local"]),
    }
    return errors + [
        _descriptor_error(path, "content_package_runtime", f"A content package has no {path}")
        for path, declared in runs.items()
        if declared
    ]


__all__ = [
    "CONTENT_ARTIFACT_SECTIONS",
    "CONTENT_FEATURES",
    "CONTENT_KIND",
    "content_descriptor_errors",
    "content_package_issues",
    "is_content_package",
]
