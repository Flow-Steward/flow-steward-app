"""Direct extension actions receive the artifact grants they ask for.

A direct action (``POST /api/extensions/{id}/action/{action}``) accepted
``artifact_output_specs`` and dropped them: no composition root gave the
action service an artifact plane, so File Transfer ``fetch_file`` answered
"Artifact descriptor not found for role 'output'" outside a workflow.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from core.application.extensions import operation_targets, runtime_grants
from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.extensions.artifact_storage import LocalFilesystemStorageAdapter
from core.application.extensions.direct_artifact_input import authorize_direct_artifact_input
from core.application.extensions.runtime_grants import (
    FS_EXTENSION_TRUSTED_LOCAL_FS_ARTIFACT_GRANTS_ENV,
)
from core.application.management.command_service_runtime import (
    create_extension_binding_service,
)
from core.application.management.command_services_tool_execution import ToolExecutionService
from core.application.management.errors import ServiceForbiddenError, ServiceUnavailableError
from core.application.management.query_services_job_core_mixin import JobQueryServiceCoreMixin
from core.application.management.requests import ExtensionActionRequest, ExtensionInvokeRequest
from core.application.management.scope import ScopeContext
from core.infrastructure.extension_runtime import extension_runtime

ROOT = Path(__file__).resolve().parents[2]


def _extension() -> dict[str, Any]:
    return {
        "extension_key": "fixture.files",
        "extension_id": "fixture.files",
        "extension_install_id": "install-1",
        "enabled": True,
        "required_scopes": ["extension:invoke"],
        "operation_manifest": [
            {"operation_id": "fetch_file", "connection_type_ids": ["dropbox_account"]}
        ],
        "action_definitions": [
            {
                "action_id": "fetch_file",
                "handler": {"mode": "extension"},
                "required_scopes": ["extension:invoke"],
            }
        ],
    }


class _Store:
    def get_project_connection(self, **_kwargs):
        return {
            "connection_id": "connection-1",
            "account_id": "account-1",
            "project_id": "project-1",
            "extension_id": "fixture.files",
            "extension_install_id": "install-1",
            "connection_type": "dropbox_account",
            "enabled": True,
        }


def _declare_fetch_file_outputs(extension: dict[str, Any], output_names: list[str]) -> None:
    operation = {
        "operation_id": "fetch_file",
        "connection_type_ids": ["dropbox_account"],
        "outputs": [{"name": name} for name in output_names],
    }
    extension["operation_manifest"] = [operation]
    extension["compiled_manifest"] = {"operation_manifest": [operation]}


def _service(get_artifact_plane=None, extension=None, *, authorize_artifact_input=None):
    extension = extension or _extension()
    return create_extension_binding_service(
        get_logger=_Store,
        get_operation_store=_Store,
        get_project_by_id=lambda _project_id: {"id": "project-1", "account_id": "account-1"},
        resolve_extension_runtime_record=lambda _extension_id, **_kwargs: (extension, _Store()),
        extension_identifier=lambda _extension: "fixture.files",
        extension_operation_handler_mode=lambda *_args, **_kwargs: "extension",
        extension_operation_failure_status=lambda _invocation: 400,
        get_artifact_plane=get_artifact_plane,
        authorize_artifact_input=authorize_artifact_input,
    )


def _fetch_request() -> ExtensionActionRequest:
    # The body the stand sent for File Transfer fetch_file.
    return ExtensionActionRequest(
        target={"connection_id": "connection-1"},
        input={"path": "IMG_7337.pdf"},
        artifact_output_specs=[
            {
                "binding_key": "fetched_file",
                "filename": "download.bin",
                "content_type": "application/octet-stream",
                "max_size_bytes": 209715200,
            }
        ],
    )


def _scope() -> ScopeContext:
    return ScopeContext(
        account_id="account-1",
        project_id="project-1",
        allowed_project_ids=frozenset({"project-1"}),
    )


@pytest.fixture(autouse=True)
def _no_oauth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        operation_targets,
        "_resolve_extension_owned_oauth_runtime",
        lambda *_args, **_kwargs: {"access_token": "runtime-token"},
    )


def test_direct_action_output_spec_reaches_the_extension_as_a_descriptor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(FS_EXTENSION_TRUSTED_LOCAL_FS_ARTIFACT_GRANTS_ENV, "1")
    plane = ArtifactDatasetPlane(
        storage=LocalFilesystemStorageAdapter(root_dir=str(tmp_path / "artifacts"))
    )
    seen: dict[str, Any] = {}

    def run_extension_action(*_args, **kwargs):
        outputs = list(kwargs.get("artifact_outputs") or [])
        seen["outputs"] = outputs
        for descriptor in outputs:
            plane.write_artifact_content(
                str(descriptor["artifact_id"]),
                body=b"%PDF-1.7",
                content_type="application/octet-stream",
            )
        return {"status": "succeeded", "response": {"ok": True, "result": {}}}

    monkeypatch.setattr(extension_runtime, "run_extension_action", run_extension_action)

    result = _service(lambda: plane).execute_action(
        "fixture.files", "fetch_file", _fetch_request(), scope=_scope()
    )

    [descriptor] = seen["outputs"]
    assert descriptor["binding_key"] == "fetched_file"
    assert descriptor["role"] == "output"
    assert descriptor["filename"] == "download.bin"
    artifact_id = str(descriptor["artifact_id"])
    assert result.action["grant_outputs"] == {"fetched_file": f"artifact:{artifact_id}"}
    stored = plane.get_artifact(artifact_id)
    assert stored is not None
    assert stored["size_bytes"] == len(b"%PDF-1.7")


def test_direct_action_with_grant_fields_and_no_plane_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        extension_runtime,
        "run_extension_action",
        lambda *_args, **_kwargs: pytest.fail("grant fields must not be dropped silently"),
    )

    service = _service()
    request = _fetch_request()
    scope = _scope()
    with pytest.raises(ServiceUnavailableError, match="Artifact grants are not available"):
        service.execute_action("fixture.files", "fetch_file", request, scope=scope)


def test_direct_action_without_grant_fields_never_builds_the_plane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        extension_runtime,
        "run_extension_action",
        lambda *_args, **kwargs: {
            "status": "succeeded",
            "response": {"ok": True, "result": {"files": []}},
        },
    )

    def no_plane():
        raise AssertionError("an action without grants must not build artifact storage")

    result = _service(no_plane).execute_action(
        "fixture.files",
        "fetch_file",
        ExtensionActionRequest(target={"connection_id": "connection-1"}, input={}),
        scope=_scope(),
    )

    assert result.action["status"] == "succeeded"


@pytest.mark.parametrize(
    ("path", "marker", "expected"),
    [
        (
            "core/entrypoints/api/app_factory.py",
            "build_extension_binding_service_factory(",
            "get_artifact_plane=lambda: runtime._artifact_plane",
        ),
        (
            "core/entrypoints/cli/runtime.py",
            "def extension_binding_service",
            "get_artifact_plane=lambda: self.artifact_plane",
        ),
    ],
)
def test_every_composition_root_gives_direct_actions_the_artifact_plane(
    path: str, marker: str, expected: str
) -> None:
    source = (ROOT / path).read_text(encoding="utf-8")
    binding = source.split(marker, 1)[1].split("extension_identifier=", 1)[0]

    assert expected in binding
    # Without an authorizer every request-supplied artifact is refused.
    assert "authorize_artifact_input=authorize_artifact_input" in binding


def test_the_split_http_runtime_composes_no_artifact_capable_extension_service() -> None:
    """Only the API and CLI roots compose these services, both with an authorizer."""
    source = (ROOT / "core/infrastructure/runtime/http_app_request_helpers.py").read_text(
        encoding="utf-8"
    )

    assert "build_extension_binding_service_factory(" not in source
    assert "build_tool_execution_service_factory(" not in source


@pytest.mark.parametrize("inputs", [[], [""], [{"artifact_id": " "}]])
def test_no_requested_artifact_needs_no_authorizer(inputs: list[Any]) -> None:
    plane = SimpleNamespace(get_artifact=lambda _id: pytest.fail("nothing to authorize"))

    runtime_grants.authorize_direct_artifact_inputs(plane, inputs, scope=_scope(), authorize=None)


def test_direct_action_artifact_input_without_an_authorizer_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(FS_EXTENSION_TRUSTED_LOCAL_FS_ARTIFACT_GRANTS_ENV, "1")
    monkeypatch.setattr(
        extension_runtime,
        "run_extension_action",
        lambda *_args, **_kwargs: pytest.fail("an unauthorized artifact must not reach it"),
    )
    plane = ArtifactDatasetPlane(
        storage=LocalFilesystemStorageAdapter(root_dir=str(tmp_path / "artifacts"))
    )
    handle, _ = plane.create_artifact(
        owner_scope={"account_id": "account-1", "project_id": "project-1"},
        run_id="job-a",
        step_id="file-output",
        filename="document.txt",
        content_type="text/plain",
        body=b"file contents",
    )
    request = ExtensionActionRequest(
        target={"connection_id": "connection-1"}, artifact_inputs=[handle.artifact_id]
    )

    with pytest.raises(ServiceUnavailableError, match="Artifact input authorization"):
        _service(lambda: plane).execute_action(
            "fixture.files", "fetch_file", request, scope=_scope()
        )


def test_direct_action_sdk_receipt_commits_opted_in_download_presentation(monkeypatch, tmp_path):
    from core.infrastructure.extension_sdk.public.flowsteward_extension_sdk.artifacts import (
        write_artifact_bytes,
    )

    monkeypatch.setenv(FS_EXTENSION_TRUSTED_LOCAL_FS_ARTIFACT_GRANTS_ENV, "1")
    plane = ArtifactDatasetPlane(storage=LocalFilesystemStorageAdapter(root_dir=str(tmp_path)))
    extension = _extension()
    extension["artifact_policies"] = [
        {
            "operation_id": "fetch_file",
            "outputs": [
                {
                    "kind": "artifact",
                    "binding_key": "fetched_file",
                    "presentation": {"claim_output": "attachment_presentation"},
                }
            ],
        }
    ]
    _declare_fetch_file_outputs(extension, ["attachment_presentation", "provider_reference"])
    body = b"sku,quantity\nABC-1,2\n"
    seen = {}

    def run_extension_action(*_args, **kwargs):
        receipt = write_artifact_bytes(
            {"artifacts": {"outputs": kwargs["artifact_outputs"]}},
            body,
            binding_key="fetched_file",
            content_type="application/octet-stream",
        )
        seen.update(receipt)
        claim = {
            key: receipt[key] for key in ("artifact_id", "binding_key", "size_bytes", "sha256")
        }
        claim.update(filename="orders.csv", content_type="text/csv")
        return {
            "status": "succeeded",
            "response": {"ok": True, "result": {"attachment_presentation": claim}},
        }

    monkeypatch.setattr(extension_runtime, "run_extension_action", run_extension_action)
    result = _service(lambda: plane, extension=extension).execute_action(
        "fixture.files", "fetch_file", _fetch_request(), scope=_scope()
    )
    assert result.action["produced_artifacts"][0]["filename"] == "orders.csv"
    assert result.action["produced_artifacts"][0]["content_type"] == "text/csv"
    row = plane.get_artifact(seen["artifact_id"])
    assert row["filename"] == "download.bin"
    assert row["content_type"] == "application/octet-stream"
    assert plane.read_artifact_bytes(seen["artifact_id"], max_size_bytes=1000) == body


@pytest.mark.parametrize(
    "confirmation",
    ["unknown", "raised_unknown", "success"],
)
def test_direct_action_defers_presentation_until_external_effect_confirmation(
    monkeypatch, tmp_path, confirmation
):
    from types import SimpleNamespace

    from core.application.extensions import runtime_grants
    from core.application.extensions.operation_service import ExtensionOperationService
    from core.infrastructure.extension_sdk.public.flowsteward_extension_sdk.artifacts import (
        write_artifact_bytes,
    )

    monkeypatch.setenv(FS_EXTENSION_TRUSTED_LOCAL_FS_ARTIFACT_GRANTS_ENV, "1")
    plane = ArtifactDatasetPlane(storage=LocalFilesystemStorageAdapter(root_dir=str(tmp_path)))
    extension = _extension()
    extension["artifact_policies"] = [
        {
            "operation_id": "fetch_file",
            "outputs": [
                {
                    "kind": "artifact",
                    "binding_key": "fetched_file",
                    "presentation": {"claim_output": "attachment_presentation"},
                }
            ],
        }
    ]
    _declare_fetch_file_outputs(extension, ["attachment_presentation", "provider_reference"])
    prepared = runtime_grants.prepare_extension_grants(
        plane=plane,
        scope=_scope(),
        audit={"account_id": "account-1", "project_id": "project-1", "job_id": "job-1"},
        extension_id="fixture.files",
        installed_extension=extension,
        operation_id="fetch_file",
        artifact_output_specs=[
            {
                "binding_key": "fetched_file",
                "filename": "download.bin",
                "content_type": "application/octet-stream",
                "max_size_bytes": 1000,
            }
        ],
    )
    body = b"sku,quantity\nABC-1,2\n"
    receipt = write_artifact_bytes(
        {"artifacts": {"outputs": prepared.artifact_outputs}},
        body,
        binding_key="fetched_file",
        content_type="application/octet-stream",
    )
    claim = {key: receipt[key] for key in ("artifact_id", "binding_key", "size_bytes", "sha256")}
    claim.update(filename="orders.csv", content_type="text/csv")
    invocation = {
        "status": "succeeded",
        "response": {
            "ok": True,
            "result": {
                "attachment_presentation": claim,
                "provider_reference": "provider-message-1",
            },
        },
    }
    context = SimpleNamespace(
        prepared_grants=prepared,
        external_effect_id="effect-1",
        external_effect_claim_token="claim-1",
        external_effect={},
        bl=object(),
        audit={"account_id": "account-1", "project_id": "project-1"},
        extension=extension,
        action_id="fetch_file",
        target={},
    )
    service = ExtensionOperationService(
        get_logger=lambda: object(),
        get_operation_store=lambda: object(),
        resolve_extension_runtime_record=lambda _extension_id, **_kwargs: (extension, object()),
        extension_operation_handler_mode=lambda *_args, **_kwargs: "extension",
        extension_operation_failure_status=lambda _invocation: 502,
        artifact_plane=plane,
    )
    finalize_invocation, finalized = service._finalize_action_grants(context, invocation)
    assert finalized is not None
    assert finalize_invocation["produced_artifacts"][0]["filename"] == "download.bin"
    key = f"artifacts/{receipt['artifact_id']}/_presentation.json"
    assert plane._storage.get(key) is None

    def confirm(*_args, **_kwargs):
        if confirmation == "raised_unknown":
            error = RuntimeError("confirmation outcome unknown")
            error.commit_outcome = "unknown"
            raise error
        if confirmation == "success":
            from core.application.extensions.external_effect_replay import (
                project_external_effect_replay,
            )

            return {
                "status": "succeeded",
                "__confirmed_replay_invocation": project_external_effect_replay(
                    extension=extension,
                    operation_id="fetch_file",
                    invocation=_kwargs["invocation"],
                    protected_values=frozenset(),
                    host_outputs=_kwargs["host_outputs"],
                ),
            }
        return {"status": "timeout_unknown"}

    monkeypatch.setattr(
        "core.application.extensions.external_effects.confirm_external_effect_from_invocation",
        confirm,
    )
    service._cleanup_action_resources(context, finalize_invocation, finalized_grants=finalized)

    assert plane.read_artifact_bytes(receipt["artifact_id"], max_size_bytes=1000) == body
    if confirmation == "success":
        assert plane._storage.get(key) is not None
        assert finalize_invocation["status"] == "succeeded"
        assert finalize_invocation["produced_artifacts"][0]["filename"] == "orders.csv"
    else:
        assert plane._storage.get(key) is None
        assert finalize_invocation["status"] == "failed"
        assert "produced_artifacts" not in finalize_invocation
        assert "grant_outputs" not in finalize_invocation


def test_direct_action_suppresses_success_when_confirmed_presentation_commit_fails(
    monkeypatch, tmp_path
):
    from types import SimpleNamespace

    from core.application.extensions import runtime_grants
    from core.application.extensions.operation_service import ExtensionOperationService
    from core.infrastructure.extension_sdk.public.flowsteward_extension_sdk.artifacts import (
        write_artifact_bytes,
    )

    monkeypatch.setenv(FS_EXTENSION_TRUSTED_LOCAL_FS_ARTIFACT_GRANTS_ENV, "1")
    plane = ArtifactDatasetPlane(storage=LocalFilesystemStorageAdapter(root_dir=str(tmp_path)))
    extension = _extension()
    extension["artifact_policies"] = [
        {
            "operation_id": "fetch_file",
            "outputs": [
                {
                    "kind": "artifact",
                    "binding_key": "fetched_file",
                    "presentation": {"claim_output": "attachment_presentation"},
                }
            ],
        }
    ]
    _declare_fetch_file_outputs(extension, ["attachment_presentation"])
    prepared = runtime_grants.prepare_extension_grants(
        plane=plane,
        scope=_scope(),
        audit={"account_id": "account-1", "project_id": "project-1", "job_id": "job-1"},
        extension_id="fixture.files",
        installed_extension=extension,
        operation_id="fetch_file",
        artifact_output_specs=[
            {
                "binding_key": "fetched_file",
                "filename": "download.bin",
                "content_type": "application/octet-stream",
                "max_size_bytes": 1000,
            }
        ],
    )
    body = b"sku,quantity\nABC-1,2\n"
    receipt = write_artifact_bytes(
        {"artifacts": {"outputs": prepared.artifact_outputs}},
        body,
        binding_key="fetched_file",
        content_type="application/octet-stream",
    )
    claim = {key: receipt[key] for key in ("artifact_id", "binding_key", "size_bytes", "sha256")}
    claim.update(filename="orders.csv", content_type="text/csv")
    invocation = {
        "status": "succeeded",
        "response": {"ok": True, "result": {"attachment_presentation": claim}},
    }
    context = SimpleNamespace(
        prepared_grants=prepared,
        external_effect_id="effect-1",
        external_effect_claim_token="claim-1",
        external_effect={},
        bl=object(),
        audit={"account_id": "account-1", "project_id": "project-1"},
        extension=extension,
        action_id="fetch_file",
        target={},
    )
    service = ExtensionOperationService(
        get_logger=lambda: object(),
        get_operation_store=lambda: object(),
        resolve_extension_runtime_record=lambda _extension_id, **_kwargs: (extension, object()),
        extension_operation_handler_mode=lambda *_args, **_kwargs: "extension",
        extension_operation_failure_status=lambda _invocation: 502,
        artifact_plane=plane,
    )
    finalize_invocation, finalized = service._finalize_action_grants(context, invocation)
    monkeypatch.setattr(
        plane,
        "commit_artifact_presentation",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("sidecar unavailable")),
    )

    def confirm(*_args, **kwargs):
        from core.application.extensions.external_effect_replay import (
            project_external_effect_replay,
        )

        return {
            "status": "succeeded",
            "__confirmed_replay_invocation": project_external_effect_replay(
                extension=extension,
                operation_id="fetch_file",
                invocation=kwargs["invocation"],
                protected_values=frozenset(),
                host_outputs=kwargs["host_outputs"],
            ),
        }

    monkeypatch.setattr(
        "core.application.extensions.external_effects.confirm_external_effect_from_invocation",
        confirm,
    )

    service._cleanup_action_resources(context, finalize_invocation, finalized_grants=finalized)

    assert finalize_invocation["status"] == "failed"
    assert finalize_invocation["detail"] == "artifact_presentation_commit_failed"
    assert "produced_artifacts" not in finalize_invocation
    assert "grant_outputs" not in finalize_invocation
    assert plane._storage.get(f"artifacts/{receipt['artifact_id']}/_presentation.json") is None
    assert plane.read_artifact_bytes(receipt["artifact_id"], max_size_bytes=1000) == body


@pytest.mark.parametrize("operation", ["action", "invoke"])
def test_direct_artifact_grants_use_originating_workflow_read_permission(
    operation: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(FS_EXTENSION_TRUSTED_LOCAL_FS_ARTIFACT_GRANTS_ENV, "1")
    plane = ArtifactDatasetPlane(
        storage=LocalFilesystemStorageAdapter(root_dir=str(tmp_path / "artifacts"))
    )
    project_id = "11111111-1111-4111-8111-111111111111"
    jobs = {
        "job-a": {"id": "job-a", "selected_workflow": "workflow-a"},
        "job-b": {"id": "job-b", "selected_workflow": "workflow-b"},
    }
    for job in jobs.values():
        job.update(account_id="account-1", project_id=project_id)
    store = SimpleNamespace(
        get_job=jobs.get,
        get_project=lambda _: {"id": project_id, "account_id": "account-1"},
        get_extension=lambda *_args, **_kwargs: _extension(),
    )
    job_reader = JobQueryServiceCoreMixin(
        get_logger=lambda: store,
        serialize_attention_job_row=dict,
        serialize_awaiting_approval_job_row=dict,
        job_attention_group=lambda *_args: "done",
        build_runtime_payload_for_api=lambda *_args: {},
        resolve_artifact=plane.get_artifact,
    )
    authorize = partial(
        authorize_direct_artifact_input,
        get_job_artifact_download=job_reader.get_job_artifact_download,
    )
    scope = ScopeContext(
        account_id="account-1",
        permissions={"jobs.read", "extensions.use"},
        project_permissions={project_id: {"jobs.read", "extensions.use"}},
        workflow_permissions={project_id: {"workflow-b": {"extensions.use"}}},
        project_id=project_id,
        allowed_project_ids={project_id},
    )
    handles = {}
    for name, owner in (
        ("allowed", {"job_id": "job-a"}),
        ("restricted", {"job_id": "job-b"}),
        ("legacy", {}),
    ):
        handle, _ = plane.create_artifact(
            owner_scope={"account_id": "account-1", "project_id": project_id, **owner},
            run_id=owner.get("job_id", "job-a"),
            step_id="file-output",
            filename="document.txt",
            content_type="text/plain",
            body=b"file contents",
        )
        handles[name] = handle.artifact_id

    seen = []

    def run(*_args, **kwargs):
        seen.extend(kwargs["artifact_inputs"])
        return {"status": "succeeded", "response": {"ok": True, "result": {}}}

    if operation == "action":
        monkeypatch.setattr(extension_runtime, "run_extension_action", run)
        monkeypatch.setattr(
            _Store,
            "get_project_connection",
            lambda self, **_kwargs: {
                "connection_id": "connection-1",
                "account_id": "account-1",
                "project_id": project_id,
                "extension_id": "fixture.files",
                "extension_install_id": "install-1",
                "connection_type": "dropbox_account",
                "enabled": True,
            },
        )
        binding_service = create_extension_binding_service(
            get_logger=_Store,
            get_operation_store=_Store,
            get_project_by_id=store.get_project,
            resolve_extension_runtime_record=lambda *_args, **_kwargs: (_extension(), _Store()),
            extension_identifier=lambda _extension: "fixture.files",
            extension_operation_handler_mode=lambda *_args, **_kwargs: "extension",
            extension_operation_failure_status=lambda _invocation: 400,
            get_artifact_plane=lambda: plane,
            authorize_artifact_input=authorize,
        )

        def execute(artifact_id):
            binding_service.execute_action(
                "fixture.files",
                "fetch_file",
                ExtensionActionRequest(
                    target={"connection_id": "connection-1"}, artifact_inputs=[artifact_id]
                ),
                scope=scope,
            )
    else:
        monkeypatch.setattr(extension_runtime, "run_extension_invocation", run)
        tool_service = ToolExecutionService(
            get_logger=lambda: store, artifact_plane=plane, authorize_artifact_input=authorize
        )

        def execute(artifact_id):
            tool_service.invoke_extension(
                "fixture.files", ExtensionInvokeRequest(artifact_inputs=[artifact_id]), scope=scope
            )

    for artifact_id in (handles["restricted"], handles["legacy"], "unknown-handle"):
        with pytest.raises(ServiceForbiddenError, match=r"^Artifact access denied$"):
            execute(artifact_id)
    assert seen == []
    execute(handles["allowed"])
    assert [grant["artifact_id"] for grant in seen] == [handles["allowed"]]


def test_direct_artifact_inputs_require_an_authorizer():
    from core.application.extensions.runtime_grants import authorize_direct_artifact_inputs
    from core.application.management.errors import ServiceUnavailableError

    scope = ScopeContext(account_id="account-1")
    authorize_direct_artifact_inputs(None, [], scope=scope, authorize=None)
    with pytest.raises(ServiceUnavailableError, match="Artifact input authorization"):
        authorize_direct_artifact_inputs(None, ["art_fixture"], scope=scope, authorize=None)
