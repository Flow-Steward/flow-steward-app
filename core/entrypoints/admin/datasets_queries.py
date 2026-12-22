"""Routes of saved dataset queries. The rules live in ``SavedQueries``."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request

from core.application.datasets.saved_query_errors import SavedQueryContractError
from core.application.datasets.saved_query_service import SavedQueries
from core.application.management.errors import ServiceError
from core.entrypoints.admin.datasets_http_errors import dataset_mutation_errors
from core.entrypoints.admin.datasets_models import (
    DatasetQueryTemplateAction,
    DatasetQueryTemplateSave,
    UnsavedDatasetQueryAction,
)

_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"description": "Bad request"},
    404: {"description": "Not found"},
    409: {"description": "Conflict"},
    422: {"description": "Invalid saved-query definition"},
    503: {"description": "Service unavailable"},
}
_QUERY = "/query-templates/{query_template_id}"


@contextmanager
def _errors() -> Iterator[None]:
    try:
        with dataset_mutation_errors():
            try:
                yield
            except SavedQueryContractError as exc:
                raise HTTPException(status_code=422, detail=exc.as_detail()) from exc
    except ServiceError as exc:
        detail = exc.payload if "code" in exc.payload else exc.message
        raise HTTPException(status_code=exc.status_code, detail=detail) from exc


def register_dataset_query_routes(
    router: APIRouter,
    *,
    get_db: Callable[[], Any],
    request_scope: Callable[[Request], Any],
) -> None:
    def service(request: Request) -> SavedQueries:
        return SavedQueries(get_db(), request_scope(request))

    @router.get("/query-templates", responses=_RESPONSES)
    def list_dataset_query_templates(
        request: Request,
        dataset_id: Annotated[str | None, Query()] = None,
        project_id: Annotated[str | None, Query()] = None,
    ):
        with _errors():
            rows = service(request).find(
                dataset_id=str(dataset_id or "").strip(), project_id=str(project_id or "").strip()
            )
        return {"query_templates": rows, "count": len(rows)}

    @router.post("/query-templates", responses=_RESPONSES)
    def create_dataset_query_template(request: Request, body: DatasetQueryTemplateSave):
        with _errors():
            row = service(request).save(body.model_dump())
        return {
            "status": "created",
            "query_template": row,
            "query_template_id": row["query_template_id"],
        }

    def try_unsaved(request: Request, body: UnsavedDatasetQueryAction, action_id: str):
        with _errors():
            queries = service(request)
            return queries.run(
                queries.unsaved(body.model_dump(exclude={"project_id", "params", "row_limit"})),
                action_id,
                params=body.params,
                project_id=body.project_id,
                row_limit=body.row_limit,
            )

    @router.post("/query-templates/validate", responses=_RESPONSES)
    def validate_unsaved_dataset_query(request: Request, body: UnsavedDatasetQueryAction):
        return try_unsaved(request, body, "validate_query")

    @router.post("/query-templates/preview", responses=_RESPONSES)
    def preview_unsaved_dataset_query(request: Request, body: UnsavedDatasetQueryAction):
        return try_unsaved(request, body, "preview_query")

    @router.put(_QUERY, responses=_RESPONSES)
    def update_dataset_query_template(
        request: Request, query_template_id: str, body: DatasetQueryTemplateSave
    ):
        with _errors():
            row = service(request).save(body.model_dump(), query_template_id)
        return {"status": "updated", "query_template": row, "query_template_id": query_template_id}

    @router.patch(_QUERY + "/toggle", responses=_RESPONSES)
    def toggle_dataset_query_template(request: Request, query_template_id: str):
        with _errors():
            enabled = service(request).toggle(query_template_id)
        return {"status": "updated", "query_template_id": query_template_id, "enabled": enabled}

    @router.delete(_QUERY, responses=_RESPONSES)
    def delete_dataset_query_template(request: Request, query_template_id: str):
        with _errors():
            service(request).delete(query_template_id)
        return {"status": "deleted", "query_template_id": query_template_id}

    @router.get(_QUERY + "/versions", responses=_RESPONSES)
    def list_dataset_query_versions(request: Request, query_template_id: str):
        with _errors():
            rows = service(request).versions(query_template_id)
        return {"versions": rows, "count": len(rows)}

    @router.post(_QUERY + "/versions/{version}/approve", responses=_RESPONSES)
    def approve_dataset_query_version(request: Request, query_template_id: str, version: int):
        with _errors():
            row = service(request).approve(query_template_id, version)
        return {"status": "approved", "query_template_id": query_template_id, "version": row}

    def try_saved(
        request: Request, query_template_id: str, body: DatasetQueryTemplateAction, action_id: str
    ):
        with _errors():
            queries = service(request)
            return queries.run(
                queries.query(query_template_id, body.version),
                action_id,
                params=body.params,
                project_id=body.project_id,
                row_limit=body.row_limit,
            )

    @router.post(_QUERY + "/validate", responses=_RESPONSES)
    def validate_dataset_query_template(
        request: Request, query_template_id: str, body: DatasetQueryTemplateAction
    ):
        return try_saved(request, query_template_id, body, "validate_query")

    @router.post(_QUERY + "/preview", responses=_RESPONSES)
    def preview_dataset_query_template(
        request: Request, query_template_id: str, body: DatasetQueryTemplateAction
    ):
        return try_saved(request, query_template_id, body, "preview_query")

    @router.post(_QUERY + "/infer-output-schema", responses=_RESPONSES)
    def infer_dataset_query_template_output(
        request: Request, query_template_id: str, body: DatasetQueryTemplateAction
    ):
        return try_saved(request, query_template_id, body, "infer_output_schema")


__all__ = ["register_dataset_query_routes"]
