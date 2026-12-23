"""An extension without a program: what it may hold, and that it is no way around a check."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from core.application.extensions.archive_validation_service import (
    ExtensionArchiveValidationService,
)
from core.application.extensions.command_core import ExtensionCommandCore
from core.application.extensions.query_catalog import _has_runtime_module
from core.application.management.errors import ServiceValidationError
from core.infrastructure.extension_runtime.extension_runtime import compile_extension_bundle
from tests.support.content_packages import descriptor, manifest, package_files, write_package


def _codes(compiled: dict[str, Any]) -> set[str]:
    return {
        item["code"]
        for name in ("compile_errors", "validation_errors")
        for item in compiled.get(name) or []
    }


def _compile(tmp_path, **changes: Any) -> dict[str, Any]:
    return compile_extension_bundle(write_package(tmp_path, package_files(**changes)))


def _validate(tmp_path, **changes: Any):
    write_package(tmp_path, package_files(**changes))
    command = ExtensionCommandCore(
        context=None, install_release=None, cleanup_release_artifacts=lambda _: None
    )
    service = ExtensionArchiveValidationService(
        context=SimpleNamespace(command_service=lambda _: command),
        projection=SimpleNamespace(
            extension_version_from_payload=lambda payload: payload["version"]
        ),
    )
    return service.validate_extracted_bundle(extracted_root=tmp_path, bl=None, scope=None)


def test_a_package_of_content_only_is_a_whole_extension(tmp_path):
    bundle = _validate(tmp_path)

    assert (bundle.extension_id, bundle.version) == ("acme.field-guide", "1.0.0")
    compiled = bundle.compiled["compiled_manifest"]
    assert compiled["kind"] == "content"
    assert not compiled.get("entrypoint")
    assert not (compiled.get("healthcheck") or {}).get("command")


def test_an_ordinary_extension_still_needs_its_program(tmp_path):
    compiled = _compile(tmp_path, manifest_changes={"kind": "tool_provider"})

    assert compiled["status"] != "valid"
    assert {"missing_entrypoint", "missing_health", "missing_ui_manifest"} <= _codes(compiled)


@pytest.mark.parametrize(
    "field,value",
    [
        ("entrypoint", {"command": ["python", "main.py"]}),
        ("health", {"command": ["python", "main.py", "health"]}),
        ("ui_manifest", "ui/ui_manifest.yaml"),
        ("required_scopes", ["extension:invoke"]),
        ("runtime_grants", {"network": ["example.com"]}),
        ("callbacks", {"definitions": []}),
        ("python_requirements", [{"name": "numpy", "version": "2.4.2"}]),
        ("anything_new", True),
    ],
)
def test_it_cannot_ask_for_a_program_a_right_or_a_connection(tmp_path, field, value):
    compiled = _compile(tmp_path, manifest_changes={field: value})

    assert compiled["status"] != "valid"
    assert "content_package_field" in _codes(compiled) or field == "anything_new"


def test_it_has_only_the_feature_of_content(tmp_path):
    compiled = _compile(tmp_path, manifest_changes={"features": ["artifact_bundle", "tool"]})

    assert "content_package_features" in _codes(compiled)


@pytest.mark.parametrize("path", ["main.py", "bin/linux-amd64/tool", "scripts/run.sh", "x.whl"])
def test_it_cannot_carry_a_file_that_could_run(tmp_path, path):
    compiled = _compile(tmp_path, files={path: "print('hello')"})

    assert compiled["status"] != "valid"
    assert "content_package_file" in _codes(compiled)


def test_a_link_out_of_the_package_is_refused(tmp_path):
    folder = write_package(tmp_path, package_files())
    (folder / "notes.md").symlink_to("/etc/hosts")

    assert "content_package_file" in _codes(compile_extension_bundle(folder))


@pytest.mark.parametrize("section", ["tools", "datasets", "saved_queries", "extensions"])
def test_it_cannot_ship_what_only_a_program_answers(tmp_path, section):
    entry = {"id": "thing", "snapshot": {"id": "thing"}}

    with pytest.raises(ServiceValidationError) as refused:
        _validate(tmp_path, artifacts={section: [entry]})

    assert "content_package_artifact" in str(refused.value.payload)


def test_its_descriptor_cannot_name_a_program_elsewhere(tmp_path):
    distribution = {"channel": "private_byo", "execution_modes": ["remote_https"]}
    runtime = {
        **descriptor()["runtime"],
        "remote": {
            "base_url": "https://example.com",
            "endpoints": {
                name: f"/{name}"
                for name in ("handshake", "health", "query", "action", "emit_event")
            },
            "auth": {"type": "bearer"},
        },
    }

    with pytest.raises(ServiceValidationError):
        _validate(tmp_path, descriptor_changes={"distribution": distribution, "runtime": runtime})


def test_it_needs_something_to_ship(tmp_path):
    files = package_files()
    del files["extension-descriptor.yaml"]
    write_package(tmp_path, files)
    service = ExtensionArchiveValidationService(context=None, projection=None)
    service._projection = SimpleNamespace(
        extension_version_from_payload=lambda payload: payload["version"]
    )

    with pytest.raises(ServiceValidationError, match="requires descriptor artifacts"):
        service.validate_extracted_bundle(extracted_root=tmp_path, bl=None, scope=None)


def test_pages_know_that_nothing_runs():
    release = SimpleNamespace(descriptor={**descriptor(), "kind": manifest()["kind"]})
    ordinary = SimpleNamespace(descriptor={**descriptor(), "kind": "tool_provider"})

    assert not _has_runtime_module(release=release, release_artifacts=[])
    assert _has_runtime_module(release=ordinary, release_artifacts=[])
