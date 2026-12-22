"""One check or trial of a saved query in the database of its dataset."""

from __future__ import annotations

from typing import Any

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.datasets.connection_actions import (
    _object,
    invocation_failure_response,
    mark_project_state_update_failed,
)
from core.application.datasets.saved_query_context import resolve_saved_query_action_connection
from core.application.management.errors import ServiceNotFoundError, ServiceUnavailableError
from core.application.management.scope import ScopeContext


def _connection_extension(db, connection: dict):
    from core.infrastructure.extension_runtime.extension_runtime_helpers import (
        resolve_extension_runtime_record,
        resolve_extension_runtime_record_by_install_id,
    )

    ref = _object(connection.get("connector_ref_jsonb") or connection.get("connector_ref"))
    dsn = str(getattr(db, "dsn", "") or "").strip()
    account_id = str(connection.get("account_id") or "").strip()
    get_logger_only = None
    if dsn:
        from core.infrastructure.db.platform_stores import PlatformIdentityStore

        def get_logger_only() -> PlatformIdentityStore:
            return PlatformIdentityStore(dsn)

    install_id = str(ref.get("install_id") or "").strip()
    if install_id:
        extension, _logger = resolve_extension_runtime_record_by_install_id(
            install_id,
            get_logger_only=get_logger_only,
            account_id=account_id or None,
        )
        if extension:
            return extension
        raise ServiceUnavailableError("Dataset connector extension runtime is unavailable")

    for key in ("extension_key", "extension_id", "source_extension_id"):
        candidate = str(ref.get(key) or "").strip()
        if not candidate:
            continue
        extension, _logger = resolve_extension_runtime_record(
            candidate,
            get_logger_only=get_logger_only,
            account_id=account_id or None,
        )
        if extension:
            return extension
    raise ServiceUnavailableError("Dataset connector extension runtime is unavailable")


def _extension_runtime_id(extension: dict[str, Any] | None) -> str:
    payload = _object(extension)
    compiled = _object(payload.get("compiled_manifest"))
    return (
        str(payload.get("extension_key") or "").strip()
        or str(payload.get("extension_id") or "").strip()
        or str(compiled.get("extension_id") or "").strip()
    )


def _project_id_for_dataset_action(dataset: dict[str, Any], connection: dict[str, Any]) -> str:
    project_ids = [str(item or "").strip() for item in dataset.get("project_ids") or [] if item]
    if len(project_ids) == 1:
        return project_ids[0]
    return str(connection.get("project_id") or "").strip()


def _process_connection_project_state_updates(
    invocation: dict[str, Any],
    *,
    extension: dict[str, Any],
    db: Any,
    connection: dict[str, Any],
    project_id: str,
) -> None:
    if invocation.get("status") != "succeeded":
        return
    try:
        from core.application.extensions.response_envelope import process_project_state_updates

        process_project_state_updates(
            invocation,
            extension=extension,
            extension_id=_extension_runtime_id(extension),
            db=db,
            account_id=str(connection.get("account_id") or DEFAULT_ACCOUNT_ID).strip()
            or DEFAULT_ACCOUNT_ID,
            project_id=str(project_id or "").strip(),
            connection_id=str(connection.get("connection_id") or "").strip() or None,
            actor_id=None,
        )
    except Exception:
        connection_id = str(connection.get("connection_id") or "").strip()
        mark_project_state_update_failed(invocation, connection_id=connection_id)


def _response_envelope(invocation: dict[str, Any]) -> dict:
    response = invocation.get("response") if isinstance(invocation, dict) else None
    if isinstance(response, dict):
        return response
    return {
        "ok": bool(isinstance(invocation, dict) and invocation.get("status") == "succeeded"),
        "result": {},
        "commands": [],
        "events": [],
        "reload": False,
        "errors": [],
    }


def _response_from_invocation(invocation: dict[str, Any]) -> dict:
    response = _response_envelope(invocation)
    if invocation.get("status") == "succeeded":
        return response
    return invocation_failure_response(invocation, include_envelope_fields=True)


def run_saved_query_action(
    db: Any,
    template: dict[str, Any],
    action_id: str,
    *,
    scope: ScopeContext | None,
    params: dict[str, Any],
    project_id: str | None = None,
    row_limit: int,
) -> dict[str, Any]:
    """Run ``action_id`` of the dataset's connector with a query that passed the contract."""
    from core.application.datasets.saved_query_binding import validate_saved_query_connector_binding
    from core.application.orchestration.dataset_query_step_runtime import _connector_action_input
    from core.application.registry.saved_query_contract import validate_saved_query_contract
    from core.infrastructure.extension_runtime.extension_runtime import run_extension_action

    dataset = db.get_dataset(str(template.get("dataset_id") or ""))
    if not dataset:
        raise ServiceNotFoundError("Dataset not found")
    validate_saved_query_contract(template, dataset=dataset)
    connection, project_id = resolve_saved_query_action_connection(
        db, dataset, scope=scope, project_id=project_id
    )
    if not connection:
        raise ServiceNotFoundError("Dataset data connection not found")
    validate_saved_query_connector_binding(template, dataset=dataset, db=db, connection=connection)
    extension = _connection_extension(db, connection)
    invocation = run_extension_action(
        extension,
        action_id=action_id,
        context={
            "workspace_id": str(connection.get("workspace_id") or ""),
            "connection_id": str(connection.get("connection_id") or ""),
            "dataset_id": str(dataset.get("dataset_id") or ""),
            **({"project_id": project_id} if project_id else {}),
        },
        input_payload=_connector_action_input(
            db=db,
            query_template_id=str(template.get("query_template_id") or ""),
            template=template,
            dataset=dataset,
            connection=connection,
            params=params,
            row_limit=row_limit,
            timeout_seconds=30,
        ),
        runtime_context={"source": "registry_saved_queries"},
        timeout_seconds=30,
    )
    if not isinstance(invocation, dict):
        return _response_envelope({})
    _process_connection_project_state_updates(
        invocation,
        extension=extension,
        db=db,
        connection=connection,
        project_id=project_id or _project_id_for_dataset_action(dataset, connection),
    )
    return _response_from_invocation(invocation)


__all__ = ["run_saved_query_action"]
