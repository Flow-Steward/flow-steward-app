"""Declared results survive compact status/detail/MCP without loading run history."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from core.application.management.errors import (
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceUnavailableError,
)
from core.application.management.query_models_jobs import JobDetailContractView, JobStatusView
from core.application.management.query_services_job_core_mixin import JobQueryServiceCoreMixin
from core.application.management.scope import ScopeContext
from core.application.reports.job_detail_contract import build_job_detail_contract
from core.application.reports.job_result_bundle import build_job_result_bundle
from core.entrypoints.api import dependencies
from core.entrypoints.api.job_detail_routes import (
    JobDetailRouteDependencies,
    register_job_detail_routes,
)

SCOPE = ScopeContext(account_id="acc_alpha", allowed_workflow_ids=frozenset({"workflow-a"}))
VALUES = ["Hello-World", False, 0, None, {"nested": [False, 0, None]}]


def _service(
    value,
    *,
    status="completed",
    artifacts=None,
    resolver=None,
    project_id="1",
    workflow_id="workflow-a",
):
    job = {
        "id": "job-1",
        "account_id": "acc_alpha",
        "project_id": project_id,
        "selected_workflow": workflow_id,
        "selected_workflow_display_name": "Public workflow",
        "status": status,
        "task_summary": "Typed result",
        "started_at": None,
        "finished_at": None,
        "meta": {
            "workflow_outputs": {"outputs": {"result": value}, "artifacts": artifacts or {}},
            "private_internal": "must-not-escape",
        },
    }
    reads = []

    def read_job(_job_id):
        reads.append("job")
        return job

    def read_project(_project_id):
        reads.append("project")
        return {"id": project_id, "account_id": "acc_alpha"}

    logger = SimpleNamespace(
        get_job=read_job, get_project=read_project, get_job_usage_summary=lambda _: {}
    )
    service = JobQueryServiceCoreMixin(
        get_logger=lambda: logger,
        serialize_attention_job_row=dict,
        serialize_awaiting_approval_job_row=dict,
        job_attention_group=lambda *_a, **_k: "done",
        build_runtime_payload_for_api=AsyncMock(return_value={}),
        resolve_artifact=resolver,
    )
    return service, reads


@pytest.mark.parametrize("value", VALUES)
def test_authorized_status_carries_typed_declared_result_without_snapshot(value):
    service, reads = _service(value)
    result = asyncio.run(
        service.get_job_status("job-1", scope=SCOPE, include_workflow_result=True)
    ).dump()
    assert result.get("workflow_result") == {
        "outputs": {"result": value},
        "artifacts": {},
        "report_output": None,
    }
    assert type(result["workflow_result"]["outputs"]["result"]) is type(value)
    assert reads == ["job", "project"]
    assert "must-not-escape" not in str(result)


@pytest.mark.parametrize(
    "scope",
    [
        ScopeContext(account_id="acc_beta"),
        ScopeContext(account_id="acc_alpha", allowed_project_ids=frozenset({"2"})),
        ScopeContext(account_id="acc_alpha", allowed_workflow_ids=frozenset({"other-workflow"})),
    ],
)
def test_result_is_not_exposed_outside_account_project_or_workflow(scope):
    service, _ = _service("private-result")
    status_call = service.get_job_status("job-1", scope=scope, include_workflow_result=True)
    with pytest.raises(ServiceForbiddenError):
        asyncio.run(status_call)


@pytest.mark.parametrize("status", ["in_progress", "awaiting_timer", "failed", "cancelled"])
def test_unsuccessful_or_pending_job_does_not_expose_success_result(status):
    service, _ = _service("unfinished-result", status=status)
    result = asyncio.run(
        service.get_job_status("job-1", scope=SCOPE, include_workflow_result=True)
    ).dump()
    assert result.get("workflow_result") is None


def test_result_artifacts_reuse_job_ownership_filter():
    resolved = []

    def resolve(handle):
        resolved.append(handle)
        return {
            "artifact_id": handle,
            "project_id": "1",
            "run_id": "job:job-1" if handle == "art-own" else "job:other",
            "filename": "result.csv",
            "content_type": "text/csv",
            "object_key": "private-storage-key",
        }

    service, _ = _service(
        False,
        artifacts={"file": "artifact:art-own", "foreign": "artifact:art-foreign"},
        resolver=resolve,
    )
    result = asyncio.run(
        service.get_job_status("job-1", scope=SCOPE, include_workflow_result=True)
    ).dump()
    public = result.get("workflow_result")
    assert public is not None
    assert set(public["artifacts"]) == {"file"}
    assert public["artifacts"]["file"]["artifact_id"] == "art-own"
    assert "private-storage-key" not in str(public)
    assert set(resolved) == {"art-own", "art-foreign"}


class _CompactSource:
    def __init__(self, value):
        self.value = value
        self.calls = []

    async def get_job_status(self, job_id, *, scope, include_workflow_result=False):
        self.calls.append("status")
        assert scope is SCOPE
        assert include_workflow_result is True
        return JobStatusView(
            id=job_id,
            status="completed",
            project_id="1",
            task_summary="Typed",
            workflow_result={"outputs": {"result": self.value}, "artifacts": {}},
        )

    def get_workflow_run(self, *_args, **_kwargs):
        raise AssertionError("compact must not read checkpoint/snapshot/steps")

    def get_logs_page(self, *_args, **_kwargs):
        raise AssertionError("compact must not read full history")


@pytest.mark.parametrize("value", VALUES)
def test_exact_compact_zero_step_contract_preserves_public_result(value):
    source = _CompactSource(value)
    result = asyncio.run(
        build_job_detail_contract(
            job_id="job-1",
            scope=SCOPE,
            job_query_service=source,
            approval_query_service=None,
            get_thread_state_values=None,
            execution_step_limit=0,
            include_workflow_run=False,
        )
    )
    assert result.get("workflow_result") == {
        "outputs": {"result": value},
        "artifacts": {},
        "report_output": None,
    }
    assert result["workflow_run"] is None
    assert result["sections"]["execution_steps"] == []
    assert source.calls == ["status"]
    assert (
        JobDetailContractView.model_validate(result).dump()["workflow_result"]
        == result["workflow_result"]
    )


@pytest.mark.parametrize("value", VALUES)
def test_mcp_result_bundle_forwards_typed_public_result_without_run_query(value):
    source = _CompactSource(value)
    source.list_messages = lambda *_a, **_k: {"messages": []}
    source.list_logs = lambda *_a, **_k: {"logs": []}
    source.list_events = lambda *_a, **_k: {"events": []}
    result = asyncio.run(
        build_job_result_bundle(job_query_service=source, job_id="job-1", scope=SCOPE)
    )
    assert result.get("workflow_result") == {
        "outputs": {"result": value},
        "artifacts": {},
        "report_output": None,
    }
    assert source.calls == ["status"]


@pytest.mark.parametrize(
    "attribution",
    [
        {"artifact_id": "other-artifact"},
        {"owner_scope": {"project_id": "other-project", "job_id": "job-1"}},
        {"owner_scope": {"project_id": "1", "job_id": "other-job"}},
        {"owner_scope": None, "project_id": ""},
        {"owner_scope": {"project_id": "1", "job_id": "job-1", "account_id": "acc_beta"}},
    ],
)
def test_result_and_download_require_the_same_file_identity(attribution):
    metadata = {
        "artifact_id": "art-1",
        "project_id": "1",
        "run_id": "job:job-1",
        "filename": "private-catalog.csv",
        "size_bytes": 42,
        "sha256": "a" * 64,
        "object_key": "artifacts/art-1/private-catalog.csv",
        **attribution,
    }
    service, _ = _service(
        False, artifacts={"file": "artifact:art-1"}, resolver=lambda _id: metadata
    )

    result = asyncio.run(service.get_job_status("job-1", scope=SCOPE, include_workflow_result=True))

    assert result.workflow_result is not None
    assert result.workflow_result.artifacts == {}
    with pytest.raises(ServiceNotFoundError):
        service.get_job_artifact_download("job-1", "art-1", scope=SCOPE)


def test_generated_file_download_reauthorizes_after_workflow_access_is_revoked(monkeypatch):
    project_id = "11111111-1111-4111-8111-111111111111"
    stored = {
        "artifact_id": "art-1",
        "owner_scope": {"project_id": project_id, "job_id": "job-1"},
        "filename": "result.csv",
        "sha256": "a" * 64,
        "object_key": "artifacts/art-1/result.csv",
    }
    foreign = {
        **stored,
        "artifact_id": "art-foreign",
        "owner_scope": {"project_id": "22222222-2222-4222-8222-222222222222", "job_id": "job-2"},
    }
    resolve = MagicMock(side_effect={"art-1": stored, "art-foreign": foreign}.get)
    service, _ = _service(
        False, artifacts={"file": "artifact:art-1"}, resolver=resolve, project_id=project_id
    )
    scope = ScopeContext(account_id="acc_alpha", project_permissions={project_id: {"jobs.read"}})
    status = asyncio.run(service.get_job_status("job-1", scope=scope, include_workflow_result=True))
    assert status.workflow_result is not None
    download_url = status.workflow_result.artifacts["file"]["download_url"]

    presign = MagicMock(return_value="https://storage.example.test/result.csv")
    stream = MagicMock()
    read_bytes = MagicMock()
    monkeypatch.setattr(dependencies, "_artifact_presigned_url", presign)
    monkeypatch.setattr(dependencies, "_artifact_local_stream", stream)
    monkeypatch.setattr(dependencies, "_artifact_read_bytes", read_bytes)
    router = APIRouter()
    register_job_detail_routes(
        router,
        JobDetailRouteDependencies(
            api_error_response=lambda exc: pytest.fail(f"unexpected API error: {exc}"),
            err_database_not_configured="Database unavailable",
            get_logger_only=lambda: None,
            job_command_service=lambda: None,
            job_query_service=lambda: service,
            request_scope=lambda _request: scope,
            service_error_response=lambda exc: JSONResponse(
                {"error": str(exc)}, status_code=exc.status_code
            ),
        ),
    )
    app = FastAPI()
    app.include_router(router)
    with TestClient(app, follow_redirects=False) as client:
        authorized = client.get(download_url)
        assert authorized.status_code == 307
        assert authorized.headers["location"] == "https://storage.example.test/result.csv"
        presign.assert_called_once_with(
            "art-1", method="GET", ttl_seconds=600, filename="result.csv"
        )

        for unavailable in ("art-unknown", "art-foreign"):
            denied = client.get(f"/api/jobs/job-1/artifacts/{unavailable}")
            assert denied.status_code == 404
            assert "location" not in denied.headers

        scope = scope.model_copy(
            update={"project_permissions": {project_id: frozenset({"workflows.run"})}}
        )
        resolve.reset_mock()
        denied = client.get(download_url)
        assert denied.status_code == 403
        assert "location" not in denied.headers
        resolve.assert_not_called()

    assert presign.call_count == 1
    stream.assert_not_called()
    read_bytes.assert_not_called()


def test_run_read_permission_is_inherited_or_restricted_at_the_workflow():
    project_id = "11111111-1111-4111-8111-111111111111"
    service, _ = _service(
        False,
        project_id=project_id,
        resolver=lambda _id: pytest.fail("no metadata lookup on denied reads"),
    )
    scope = ScopeContext(
        account_id="acc_alpha",
        project_permissions={project_id: {"jobs.read"}},
        workflow_permissions={
            project_id: {"workflow-a": {"workflows.run"}, "workflow-b": {"jobs.read"}}
        },
    )

    with pytest.raises(ServiceForbiddenError):
        service.get_job_artifact_download("job-1", "art-1", scope=scope)
    with pytest.raises(ServiceForbiddenError):
        asyncio.run(service.get_job_status("job-1", scope=scope, include_workflow_result=True))

    readable_service, _ = _service(
        False,
        project_id=project_id,
        workflow_id="workflow-b",
        resolver=lambda artifact_id: {
            "artifact_id": artifact_id,
            "owner_scope": {"project_id": project_id, "job_id": "job-1"},
            "filename": "catalog.csv",
            "object_key": "artifacts/art-1/catalog.csv",
            "sha256": "a" * 64,
        },
    )
    assert (
        readable_service.get_job_artifact_download("job-1", "art-1", scope=scope).filename
        == "catalog.csv"
    )

    inherited = scope.model_copy(update={"workflow_permissions": {}})
    assert asyncio.run(service.get_job_status("job-1", scope=inherited)).id == "job-1"


def test_public_result_redacts_nested_credentials_without_widening_token_exceptions():
    value = {"label": "safe-label", "token": 0, "nested": {"password": "x"}}
    service, _ = _service(value)
    result = asyncio.run(
        service.get_job_status("job-1", scope=SCOPE, include_workflow_result=True)
    ).dump()
    public = result.get("workflow_result")
    assert public is not None
    assert public["outputs"]["result"]["label"] == "safe-label"
    assert public["outputs"]["result"]["token"] == "[REDACTED]"
    assert public["outputs"]["result"]["nested"]["password"] == "[REDACTED]"


def test_result_artifacts_fail_closed_when_storage_lookup_is_unavailable():
    service, _ = _service(False, artifacts={"file": "artifact:art-own"})
    status_call = service.get_job_status("job-1", scope=SCOPE, include_workflow_result=True)
    with pytest.raises(ServiceUnavailableError, match="Public workflow result is unavailable"):
        asyncio.run(status_call)


def test_workflow_access_is_checked_before_artifact_resolution():
    def forbidden_resolver(_handle):
        raise AssertionError("unauthorized caller must not resolve artifact metadata")

    service, _ = _service(
        False, artifacts={"file": "artifact:art-own"}, resolver=forbidden_resolver
    )
    other = ScopeContext(account_id="acc_alpha", allowed_workflow_ids=frozenset({"other"}))
    status_call = service.get_job_status("job-1", scope=other, include_workflow_result=True)
    with pytest.raises(ServiceForbiddenError):
        asyncio.run(status_call)


def test_default_status_polling_does_not_project_results_or_resolve_artifacts():
    def forbidden_resolver(_handle):
        raise AssertionError("status polling must not resolve result artifacts")

    service, reads = _service(
        "private-result", artifacts={"file": "artifact:art-own"}, resolver=forbidden_resolver
    )
    result = asyncio.run(service.get_job_status("job-1", scope=SCOPE)).dump()
    assert result.get("workflow_result") is None
    assert reads == ["job", "project"]
